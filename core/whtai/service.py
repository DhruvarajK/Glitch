"""The working day: keeps tasks in sync, notices what needs saying, acts.

Network calls run one at a time on a worker thread, and each result is applied
back on the GUI thread, so nothing here needs a lock. Glitch's looks stay out
of it: the service raises an Alert or a reply, and the presenter performs it.
"""
from __future__ import annotations

import queue
import random
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from core.persistence import credentials
from core.persistence.config import ConfigManager
from core.persistence.database import Database
from core.utils.logger import get_logger
from core.whtai import rules
from core.whtai.client import WhtaiClient, WhtaiError, normalise_key
from core.whtai.commands import Command
from core.whtai.models import ClockReading, Identity, Job, Member
from core.whtai.rules import Alert
from core.whtai.state import Timer, load_state, save_state

log = get_logger("whtai")

TICK_MS = 60_000
# New tasks should reach the user quickly without hammering the API.
SYNC_SECONDS = 120.0
# How soon to try again when there was something to say at a bad moment.
RETRY_MS = 5_000

NO_KEY, CONNECTING, CONNECTED, NEEDS_MEMBER, FAILED = (
    "no_key", "connecting", "connected", "needs_member", "failed",
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Worker(QObject):
    """Runs jobs in order on one daemon thread and hands results back to Qt."""

    _done = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._stopped = False
        self._done.connect(lambda deliver: deliver())
        threading.Thread(target=self._run, name="glitch-whtai", daemon=True).start()

    def submit(
        self,
        work: Callable[[], Any],
        on_done: Callable[[Any], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        self._jobs.put((work, on_done, on_error))

    def stop(self) -> None:
        self._stopped = True
        self._jobs.put(None)

    def _run(self) -> None:
        while (job := self._jobs.get()) is not None:
            if self._stopped:
                return
            work, on_done, on_error = job
            try:
                result = work()
                deliver = lambda call=on_done, value=result: call(value)  # noqa: E731
            except Exception as exc:
                deliver = lambda call=on_error, value=exc: call(value)  # noqa: E731
            if self._stopped:
                return
            try:
                self._done.emit(deliver)
            except RuntimeError:  # Qt is already gone
                return


@dataclass
class _Sync:
    jobs: list[Job]
    clock: ClockReading | None
    timer_gone: int | None


@dataclass
class _Started:
    """How far starting a task got, since each step can fail on its own."""

    job: Job
    clock: str | None = None       # "in" or "resumed"
    stopped: bool = False
    started: bool = False
    error: WhtaiError | None = None


@dataclass
class _Ended:
    """A change that stops the running timer first. The stop may succeed
    alone, and then must not be forgotten."""

    stopped: bool = False
    error: WhtaiError | None = None


def _settle(call: Callable[..., None], *args: Any) -> None:
    """Make a change, counting "it already is" as done."""
    try:
        call(*args)
    except WhtaiError as exc:
        if not exc.already_there:
            raise


class WorkService(QObject):
    changed = Signal()               # anything the tray or settings show
    replied = Signal(str, str)       # line, animation: the answer to a request
    alert_raised = Signal(object)    # Alert: something nobody asked about
    key_checked = Signal(bool, str)  # whether a new key was accepted, and why

    def __init__(
        self,
        config: ConfigManager,
        database: Database | None = None,
        *,
        client_factory: Callable[[str], WhtaiClient] = WhtaiClient,
        worker: Any = None,
        now: Callable[[], datetime] = utc_now,
        rng: random.Random | None = None,
    ) -> None:
        super().__init__()
        self.config = config
        self.db = database
        self.now = now
        self.rng = rng or random.Random()
        self._new_client = client_factory
        self._worker = worker or Worker()
        # Says whether this is a good moment: "open", "busy", "away" or "quiet".
        self.gate: Callable[[], str] = lambda: "open"

        self.state = load_state(database)
        self.connection = NO_KEY
        self.error = ""
        self.identity: Identity | None = None
        self.team: list[Member] = []
        self.member: Member | None = None
        self.jobs: list[Job] = []
        self.estimating: Job | None = None
        self.busy = False

        self._client: WhtaiClient | None = None
        self._syncing = False
        self._may_reconnect = False
        self._last_sync: datetime | None = None
        # Results from a key or person that has since been replaced are dropped.
        self._generation = 0

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)
        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.setInterval(RETRY_MS)
        self._retry.timeout.connect(self.check)
        config.on_change(self._on_config_changed)

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._timer.start(TICK_MS)
        self.connect_stored()

    def stop(self) -> None:
        self._timer.stop()
        self._retry.stop()
        self._generation += 1
        if self._client is not None:
            self._client.stop()
        self._worker.stop()
        self._save()

    @property
    def connected(self) -> bool:
        return self.connection == CONNECTED

    @property
    def can_clock(self) -> bool:
        return self.identity is not None and self.identity.can("time:write")

    @property
    def can_edit(self) -> bool:
        return self.identity is not None and self.identity.can("jobs:write")

    def _submit(
        self,
        work: Callable[[], Any],
        on_done: Callable[[Any], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        generation = self._generation

        def current(call: Callable[[Any], None]) -> Callable[[Any], None]:
            return lambda value: call(value) if generation == self._generation else None

        self._worker.submit(work, current(on_done), current(on_error))

    def _save(self) -> None:
        save_state(self.db, self.state)

    def _touch(self) -> None:
        """Record a change and let whoever displays it know."""
        self._save()
        self.changed.emit()

    def _set_connection(self, connection: str, error: str = "") -> None:
        self.connection, self.error = connection, error
        self.changed.emit()

    # ----------------------------------------------------------- connecting
    def connect_stored(self) -> None:
        """Connect with the saved key, if there is one.

        Reading it can wait on a system password prompt, so that happens on
        the worker as well.
        """
        self._set_connection(CONNECTING)

        def work():
            key = normalise_key(credentials.get_whtai_key() or "")
            return self._open(key) if key else None

        self._submit(work, self._on_connected, self._on_connect_failed)

    def save_key(self, raw: str) -> None:
        """Check a key with whtai, and keep it only if it works."""
        key = normalise_key(raw)
        if key is None:
            self.key_checked.emit(
                False, 'That doesn\'t look like a whtai key. They start with "whtai_sk_".'
            )
            return

        def work():
            opened = self._open(key)
            if not credentials.set_whtai_key(key):
                opened[0].close()
                raise WhtaiError(
                    "unexpected", "Could not save the key to the credential store."
                )
            return opened

        def done(opened) -> None:
            self._generation += 1  # anything still running used the old key
            self._syncing = self.busy = False
            self.state.forget_tasks()
            self.jobs = []
            self._on_connected(opened)
            self.key_checked.emit(True, f"Connected as {self.identity.name}.")

        self._submit(work, done, lambda exc: self.key_checked.emit(False, self._explain(exc)))

    def remove_key(self) -> None:
        self._generation += 1
        self._syncing = self.busy = False
        self._worker.submit(
            credentials.delete_whtai_key, lambda _: None, lambda exc: log.error("%s", exc)
        )
        self._drop_client()
        self.identity = self.member = self.estimating = None
        self.team, self.jobs = [], []
        self.state = type(self.state)()
        self._save()
        self._set_connection(NO_KEY)

    def _open(self, key: str):
        client = self._new_client(key)
        try:
            return client, client.me(), client.team()
        except BaseException:
            client.close()
            raise

    def _drop_client(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            client.stop()
            self._worker.submit(client.close, lambda _: None, lambda exc: None)

    def _on_connected(self, opened) -> None:
        if opened is None:
            self._set_connection(NO_KEY)
            return
        self._drop_client()
        self._client, self.identity, self.team = opened
        self._settle_member()

    def _on_connect_failed(self, exc: Exception) -> None:
        log.warning("whtai connection failed: %s", exc)
        self._may_reconnect = isinstance(exc, WhtaiError) and exc.transient
        self._set_connection(FAILED, self._explain(exc))

    def _settle_member(self) -> None:
        self.member = self._find_member()
        if self.member is None:
            self._set_connection(
                NEEDS_MEMBER, "Choose who you are in Settings, under Work."
            )
            return
        self._set_connection(CONNECTED)
        self.sync()

    def _find_member(self) -> Member | None:
        chosen = int(self.config.get("whtai_member_id", 0))
        for member in self.team:
            if member.id == chosen:
                return member
        # The key names the person it acts for; only the team list has the id.
        name = self.identity.name.lower() if self.identity else ""
        matches = [member for member in self.team if member.name.lower() == name]
        return matches[0] if len(matches) == 1 else None

    def _on_config_changed(self, key: str, value: object) -> None:
        if key == "whtai_member_id" and self.identity is not None:
            self._generation += 1
            self._syncing = self.busy = False
            self.state.forget_tasks()
            self.jobs = []
            self._settle_member()

    @staticmethod
    def _explain(exc: Exception) -> str:
        if isinstance(exc, WhtaiError):
            return exc.message
        log.error("Unexpected whtai failure", exc_info=exc)
        return "Something went wrong talking to whtai."

    # -------------------------------------------------------------- syncing
    def tick(self) -> None:
        if self.connection == FAILED:
            # Only trouble that can pass on its own is worth another try.
            if self._may_reconnect:
                self.connect_stored()
            return
        if not self.connected:
            return
        since = (self.now() - self._last_sync).total_seconds() if self._last_sync else None
        if since is None or since < 0 or since >= SYNC_SECONDS - 5:
            self.sync()
        else:
            self.check()

    def sync(self, *, announce_result: bool = False) -> None:
        client, member = self._client, self.member
        if client is None or member is None or self._syncing:
            return
        self._syncing = True
        reads_clock = self.identity is not None and self.identity.can("time:read")
        timer = self.state.timer.job_id if self.state.timer else None

        def work() -> _Sync:
            # "New" first: a task picked up between the two requests is then
            # seen twice rather than not at all, and the later answer wins.
            found: dict[int, Job] = {}
            for status in ("new", "in_progress"):
                found.update({job.id: job for job in client.jobs(member.id, status)})
            clock = None
            if reads_clock:
                try:
                    clock = client.clock(member.id)
                except WhtaiError as exc:
                    log.info("Clock not readable: %s", exc)
            gone = None
            if timer is not None and timer not in found:
                gone = timer if self._finished_elsewhere(client, timer, member.id) else None
            return _Sync(list(found.values()), clock, gone)

        def done(result: _Sync) -> None:
            self._syncing = False
            self._apply_sync(result)
            if announce_result:
                self.do_list(Command("list"))

        def failed(exc: Exception) -> None:
            self._syncing = False
            if self._key_rejected(exc):
                return
            if announce_result:
                self._fail(exc)
            else:
                log.info("whtai sync failed: %s", exc)

        self._submit(work, done, failed)

    @staticmethod
    def _finished_elsewhere(client: WhtaiClient, job_id: int, member: int) -> bool:
        try:
            job = client.job(job_id)
        except WhtaiError as exc:
            return exc.status == 404
        return job.assignee_id != member or not (job.active or job.status == "testing")

    def _apply_sync(self, result: _Sync) -> None:
        state = self.state
        self.jobs = result.jobs
        self._last_sync = self.now()
        ids = [job.id for job in result.jobs]
        unstarted = {job.id for job in result.jobs if job.status == "new"}

        if state.known is not None:
            known = set(state.known)
            state.fresh += [i for i in ids if i not in known and i not in state.fresh]
        state.known = ids
        state.fresh = [i for i in state.fresh if i in ids]
        state.pending = [i for i in state.pending if i in unstarted]
        if not state.pending:
            state.nags = 0

        if state.timer and state.timer.job_id == result.timer_gone:
            self._stop_timer_locally()
        if result.clock is not None:
            self._adopt_clock(result.clock)
        self._touch()
        self.check()

    def _adopt_clock(self, reading: ClockReading) -> None:
        """Follow a change made elsewhere, such as from WhatsApp."""
        clock, now = self.state.clock, self.now().timestamp()
        if reading.state == clock.state:
            return
        since = min(reading.since.timestamp(), now) if reading.since else now
        if reading.state == "off":
            clock.clock_out(now)
            self._stop_timer_locally()
        elif reading.state == "break":
            clock.start_break(since)
        elif clock.state == "break":
            clock.end_break(now)
        else:
            clock.clock_in(since, self._today())
            self.state.said.clear()

    def _today(self) -> str:
        return self.now().astimezone().date().isoformat()

    def _stop_timer_locally(self) -> None:
        if self.state.timer is not None:
            self.state.timer = None
            self.state.last_task_stop = self.now().timestamp()

    # ------------------------------------------------------------- speaking
    def check(self) -> None:
        """Bring up the most important thing, if this is a good moment."""
        if not self.connected:
            return
        gate = self.gate()
        # Asked for silence: only a deadline is worth breaking it for.
        found = self._next_alert(only_deadlines=gate == "quiet")
        if found is None or gate == "away":
            return
        if gate == "busy":
            self._retry.start()
            return
        alert, commit = found
        commit()
        self._save()
        self.alert_raised.emit(alert)

    def _next_alert(
        self, *, only_deadlines: bool = False
    ) -> tuple[Alert, Callable[[], None]] | None:
        now, state = self.now(), self.state
        if not only_deadlines:
            found = self._new_tasks(now)
            if found:
                return found

        if self.config.get("whtai_notify_deadlines"):
            running = state.timer.job_id if state.timer else None
            soon = rules.due_soon(self.jobs, set(state.deadlines), now)
            if soon:
                keys = [rules.deadline_key(job) for job in soon]
                return (
                    rules.due_soon_alert(soon, now, running),
                    lambda: state.remember_deadlines(keys),
                )
            late = rules.overdue(self.jobs, now)
            today = self._today()
            if (
                late
                and state.overdue_day != today
                and now.astimezone().hour >= rules.DAY_STARTS_AT
            ):
                return (
                    rules.overdue_alert(late, now, running),
                    lambda: setattr(state, "overdue_day", today),
                )
        if only_deadlines:
            return None
        return self._waiting_tasks(now) or self._workday(now)

    def _new_tasks(self, now: datetime):
        state = self.state
        fresh = [job for job in self.jobs if job.id in state.fresh]
        if not fresh:
            return None

        def commit() -> None:
            state.fresh = []
            state.pending += [
                job.id for job in fresh
                if job.status == "new" and job.id not in state.pending
            ]
            state.nags = 0
            state.last_task_alert = now.timestamp()

        if not self.config.get("whtai_notify_new"):
            state.fresh = []
            return None
        return rules.new_task_alert(fresh, now, self.rng), commit

    def _waiting_tasks(self, now: datetime):
        """Tasks announced earlier that nobody has picked up."""
        state = self.state
        every = int(self.config.get("whtai_reminder_minutes")) * 60
        waiting = [job for job in self.jobs if job.id in state.pending]
        if (
            not waiting
            or every <= 0
            or not self.config.get("whtai_notify_new")
            or state.clock.state == "break"
            or now.timestamp() - state.last_task_alert < every - 5
        ):
            return None

        def commit() -> None:
            state.nags += 1
            state.last_task_alert = now.timestamp()

        return rules.nag_alert(waiting, state.nags, now, self.rng), commit

    def _workday(self, now: datetime):
        """Breaks, long breaks, long days and an idle clock."""
        state, clock, at = self.state, self.state.clock, now.timestamp()

        def minutes(key: str) -> float:
            return int(self.config.get(key)) * 60.0

        def once(key: str, alert: Alert):
            if key in state.said:
                return None
            return alert, lambda: state.say_once(key)

        if clock.state == "break":
            away = at - (clock.break_started_at or at)
            if 0 < minutes("whtai_long_break_minutes") <= away:
                return once("long_break", Alert(
                    "long_break", f"On break for {rules.duration(away)}...",
                    "Ready to get back to it?", "", "suspicious", {"curiosity": 0.05},
                    (("End break", "end_break"), ("Not yet", "later")),
                ))
            return None
        if clock.state != "working":
            return None

        day = at - (clock.clocked_in_at or at)
        since_break = at - (clock.last_break_ended_at or clock.clocked_in_at or at)
        if 0 < minutes("whtai_clock_out_minutes") <= day and "clock_out" not in state.said:
            return once("clock_out", Alert(
                "clock_out", f"You've been on for {rules.duration(day)}.",
                "Time to clock out?", "", "yawn", {"sleepiness": 0.08},
                (("Clock out", "clock_out"), ("Not yet", "later")),
            ))
        if 0 < minutes("whtai_break_minutes") <= since_break and "break" not in state.said:
            return once("break", Alert(
                "break", "Please take a break.",
                f"{rules.duration(since_break)} without one.", "", "begging",
                {"affection": 0.04},
                (("Take a break", "start_break"), ("Not yet", "later")),
            ))
        if state.timer is None:
            idle = at - max(clock.segment_start or at, state.last_task_stop)
            ahead = self.up_next()
            if 0 < minutes("whtai_idle_minutes") <= idle and ahead:
                return once("idle", Alert(
                    "idle", "You're on the clock with no task running.",
                    ahead[0].title, rules.describe(ahead[0], now), "deadpan",
                    {"curiosity": 0.04}, rules.START_ACTIONS, ahead[0].id,
                ))
        return None

    # ------------------------------------------------------------ answering
    def up_next(self) -> list[Job]:
        running = self.state.timer.job_id if self.state.timer else None
        return rules.up_next(self.jobs, self.now(), excluding=running)

    def handle(self, command: Command) -> bool:
        """Carry out an instruction. False when it turns out not to be one."""
        if not self.connected:
            return False
        if command.tentative and not rules.find_jobs(self.jobs, command.text, self.now()):
            return False
        getattr(self, f"do_{command.name}")(command)
        return True

    def perform(self, name: str, job_id: int | None = None) -> None:
        """A button or menu item. `job_id` pins the task it was about."""
        if not self.connected:
            return
        if job_id is not None and all(job.id != job_id for job in self.jobs):
            self._say("That one isn't on your list any more.", "confused")
            return
        self.handle(Command(name, text=str(job_id) if job_id is not None else ""))

    def _say(self, line: str, animation: str = "happy") -> None:
        self.replied.emit(line, animation)

    def _key_rejected(self, exc: Exception) -> bool:
        """Stop using a key whtai no longer accepts."""
        if not (isinstance(exc, WhtaiError) and exc.kind == "auth"):
            return False
        self._may_reconnect = False
        self._drop_client()
        self._set_connection(FAILED, exc.message)
        return True

    def _fail(self, exc: Exception) -> None:
        self._key_rejected(exc)
        self._say(self._explain(exc), "confused")

    def _act(self, work: Callable[[], Any], done: Callable[[Any], None]) -> None:
        """Run one change at a time, so a double click cannot do it twice."""
        if self.busy:
            self._say("Hang on, I'm still on the last one.", "annoyed")
            return
        self.busy = True
        self.changed.emit()

        def finished(result: Any) -> None:
            self.busy = False
            done(result)
            self._touch()

        def failed(exc: Exception) -> None:
            self.busy = False
            self._fail(exc)
            self.changed.emit()

        self._submit(work, finished, failed)

    def _end(
        self, running: int | None, change: Callable[[], Any], apply: Callable[[], None]
    ) -> None:
        """Stop the running timer, if given, then make a change."""
        client, member = self._client, self.member

        def work() -> _Ended:
            result = _Ended()
            try:
                if running is not None:
                    _settle(client.stop_timer, running, member.id)
                    result.stopped = True
                change()
            except WhtaiError as exc:
                result.error = exc
            return result

        def done(result: _Ended) -> None:
            if result.stopped:
                self._stop_timer_locally()
                self.state.unsay("idle")
            if result.error is not None:
                self._fail(result.error)
            else:
                apply()

        self._act(work, done)

    def _allowed(self, allowed: bool, scope: str) -> bool:
        if not allowed:
            self._say(f"This whtai key can't do that. It needs the {scope} scope.", "confused")
        return allowed

    # ---------------------------------------------------------- task actions
    def do_later(self, command: Command) -> None:
        """Put it off. The next reminder comes after the usual interval."""

    def do_ack(self, command: Command) -> None:
        self.state.pending, self.state.nags = [], 0
        self._touch()
        self._say("Okay, okay. I'll stop nagging.", "smug")

    def do_refresh(self, command: Command) -> None:
        self.sync(announce_result=True)

    def do_list(self, command: Command) -> None:
        now, ahead = self.now(), self.up_next()
        lines = []
        if self.state.timer:
            lines.append(f"On it: {self.state.timer.title}")
        for job in ahead[:5]:
            label = rules.deadline_label(job.deadline, now)
            lines.append(f"• {job.title}" + (f" ({label})" if label else ""))
        if len(ahead) > 5:
            lines.append(f"...and {len(ahead) - 5} more.")
        if not lines:
            self._say("Nothing on your list. Suspicious. Enjoy it.", "love")
            return
        late = bool(rules.overdue(self.jobs, now))
        self._say("\n".join(lines), "annoyed" if late else "curious")

    def do_next(self, command: Command) -> None:
        ahead = self.up_next()
        if not ahead:
            self._say("Nothing else is waiting for you.", "love")
            return
        detail = rules.describe(ahead[0], self.now())
        self._say(f"{ahead[0].title}" + (f"\n{detail}" if detail else ""), "curious")

    def do_status(self, command: Command) -> None:
        clock, now = self.state.clock, self.now().timestamp()
        worked = rules.duration(clock.worked(now))
        if clock.state == "working":
            task = f" on {self.state.timer.title}" if self.state.timer else ""
            self._say(f"You're clocked in{task}. {worked} so far today.", "think")
        elif clock.state == "break":
            away = rules.duration(now - (clock.break_started_at or now))
            self._say(f"On break for {away}. {worked} worked today.", "think")
        else:
            self._say(
                f"You're clocked out. {worked} worked today."
                if clock.day == self._today() else "You're not clocked in.", "think",
            )

    def _pick(self, text: str) -> Job | None:
        """The one task meant, having said so when there is not exactly one."""
        found = rules.find_jobs(self.jobs, text, self.now())
        if not found:
            self._say(f'I can\'t find "{text}" on your list.', "confused")
        elif len(found) > 1:
            names = "\n".join(f"• {job.title}" for job in found[:4])
            self._say(f"Which one?\n{names}", "confused")
        else:
            return found[0]
        return None

    def do_start(self, command: Command) -> None:
        if command.text:
            job = self._pick(command.text)
        else:
            ahead = self.up_next()
            job = ahead[0] if ahead else None
            if job is None:
                self._say("There's nothing on your list to start.", "confused")
        if job is not None:
            self._start(job)

    def _start(self, job: Job) -> None:
        client, member, state = self._client, self.member, self.state
        if client is None or member is None:
            return
        timer = state.timer
        if timer and timer.job_id == job.id:
            self._say("You're already on that one.", "smug")
            return
        was = state.clock.state
        if was == "off" and self.can_clock and not self.config.get("whtai_auto_clock_in"):
            self._say("Clock in first, then I'll start it.", "confused")
            return
        can_clock, can_edit = self.can_clock, self.can_edit

        def work() -> _Started:
            result = _Started(job)
            try:
                if was == "break":
                    _settle(client.end_break, member.id)
                    result.clock = "resumed"
                elif was == "off" and can_clock:
                    _settle(client.clock_in, member.id)
                    result.clock = "in"
                if timer is not None:
                    _settle(client.stop_timer, timer.job_id, member.id)
                    result.stopped = True
                _settle(client.start_timer, job.id, member.id)
                result.started = True
            except WhtaiError as exc:
                result.error = exc
                return result
            if job.status == "new" and can_edit:
                try:
                    result.job = client.set_status(job.id, "in_progress")
                except WhtaiError as exc:
                    log.info("Task %s not marked in progress: %s", job.id, exc)
            return result

        self._act(work, self._on_started)

    def _on_started(self, result: _Started) -> None:
        state, now = self.state, self.now().timestamp()
        # Whatever did happen is recorded, even when a later step failed.
        if result.clock == "in":
            state.clock.clock_in(now, self._today())
            state.said.clear()
        elif result.clock == "resumed":
            state.clock.end_break(now)
            state.unsay("break", "long_break", "idle")
        if result.stopped:
            self._stop_timer_locally()

        if result.error is not None:
            if result.error.needs_estimate and self.can_edit:
                self.estimating = result.job
                self._say(
                    f"whtai wants an estimate for {result.job.title} first. "
                    "How long will it take? Say something like 30 minutes.", "confused",
                )
            else:
                self._fail(result.error)
            return

        self.estimating = None
        state.timer = Timer(result.job.id, result.job.title, now)
        state.pending = [i for i in state.pending if i != result.job.id]
        state.fresh = [i for i in state.fresh if i != result.job.id]
        if not state.pending:
            state.nags = 0
        state.unsay("idle")
        self._replace(result.job)
        prefix = "Clocked you in. " if result.clock == "in" else ""
        self._say(f"{prefix}You're on {result.job.title}. Go!", "excited")

    def _replace(self, job: Job) -> None:
        self.jobs = [job if old.id == job.id else old for old in self.jobs]

    def do_estimate(self, command: Command) -> None:
        job, client = self.estimating, self._client
        if job is None or client is None:
            self._say("Estimate for what? Start a task first.", "confused")
            return
        if not self._allowed(self.can_edit, "jobs:write"):
            return
        minutes = max(1, round(command.minutes))

        def work() -> Job | None:
            try:
                return client.set_estimate(job.id, minutes)
            except WhtaiError as exc:
                if exc.status == 422:
                    return None  # this whtai does not take estimates here
                raise

        def done(updated: Job | None) -> None:
            self.estimating = None
            if updated is None:
                self._say(
                    "whtai won't take an estimate from me. Add it on the task's "
                    "page, then tell me to start it.", "sad",
                )
                return
            self._replace(updated)
            self._start(updated)

        self._act(work, done)

    def do_pause(self, command: Command) -> None:
        timer, client, member = self.state.timer, self._client, self.member
        if timer is None or client is None or member is None:
            self._say("No task is running.", "confused")
            return

        def done(_: Any) -> None:
            self._stop_timer_locally()
            self.state.unsay("idle")
            self._say(f"Paused {timer.title}.", "deadpan")

        self._act(lambda: _settle(client.stop_timer, timer.job_id, member.id), done)

    def do_done(self, command: Command) -> None:
        client, member, timer = self._client, self.member, self.state.timer
        if client is None or member is None:
            return
        if not self._allowed(self.can_edit, "jobs:write"):
            return
        if command.text:
            job = self._pick(command.text)
            if job is None:
                return
        elif timer is not None:
            job = next(
                (j for j in self.jobs if j.id == timer.job_id), Job(timer.job_id, timer.title)
            )
        else:
            self._say("Done with which one? No task is running.", "confused")
            return
        running = timer is not None and timer.job_id == job.id

        def done() -> None:
            self.jobs = [j for j in self.jobs if j.id != job.id]
            self.state.known = [i for i in self.state.known or [] if i != job.id]
            self.state.pending = [i for i in self.state.pending if i != job.id]
            ahead = self.up_next()
            if ahead:
                self._say(f"Done: {job.title}! Next up: {ahead[0].title}.", "happy")
            else:
                self._say(f"Done: {job.title}! That was the last one. Dance break!", "excited")

        self._end(
            timer.job_id if running else None,
            lambda: client.set_status(job.id, "completed"), done,
        )

    # --------------------------------------------------------- clock actions
    def _clock(self, call: str, apply: Callable[[], None], *, stop_timer: bool = False) -> None:
        client, member, timer = self._client, self.member, self.state.timer
        if client is None or member is None:
            return
        if not self._allowed(self.can_clock, "time:write"):
            return

        self._end(
            timer.job_id if stop_timer and timer is not None else None,
            lambda: _settle(getattr(client, call), member.id), apply,
        )

    def do_clock_in(self, command: Command) -> None:
        if self.state.clock.state != "off":
            self._say("You're already clocked in.", "smug")
            return

        def apply() -> None:
            self.state.clock.clock_in(self.now().timestamp(), self._today())
            self.state.said.clear()
            ahead = self.up_next()
            first = f" First up: {ahead[0].title}." if ahead else ""
            self._say(f"Clocked in.{first}", "happy")

        self._clock("clock_in", apply)

    def do_clock_out(self, command: Command) -> None:
        if self.state.clock.state == "off" and self.identity.can("time:read"):
            self._say("You're already clocked out.", "smug")
            return

        def apply() -> None:
            clock, now = self.state.clock, self.now().timestamp()
            clock.clock_out(now)
            self._say(
                f"Clocked out. {rules.duration(clock.worked(now))} today. Go rest.", "yawn"
            )

        self._clock("clock_out", apply, stop_timer=True)

    def do_start_break(self, command: Command) -> None:
        if self.state.clock.state == "break":
            self._say("You're already on break.", "smug")
            return
        resume = self.state.timer.job_id if self.state.timer else None

        def apply() -> None:
            self.state.clock.start_break(self.now().timestamp(), resume)
            self.state.unsay("long_break")
            self._say("Break time. Tell me when you're back.", "love")

        self._clock("start_break", apply, stop_timer=True)

    def do_end_break(self, command: Command) -> None:
        if self.state.clock.state != "break":
            self._say("You're not on a break.", "confused")
            return
        resume = self.state.clock.resume_job
        job = next((job for job in self.jobs if job.id == resume), None)
        if job is not None:
            self._start(job)  # ends the break on the way
            return

        def apply() -> None:
            self.state.clock.end_break(self.now().timestamp())
            self.state.unsay("break", "long_break", "idle")
            self._say("Welcome back.", "happy")

        self._clock("end_break", apply)
