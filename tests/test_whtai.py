"""Work from whtai: the client, the rules, the commands and the service.

The service runs against a fake whtai over the real HTTP client, with a worker
that runs at once, so each test reads as a sequence of events.
"""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta

import pytest

from core.persistence import credentials
from core.persistence.config import ConfigManager
from core.persistence.database import Database
from core.tools import intents
from core.utils.http import httpx_module
from core.whtai import rules
from core.whtai.client import WhtaiClient, WhtaiError, normalise_key, read_clock
from core.whtai.commands import Command, parse
from core.whtai.models import Job, parse_deadline
from core.whtai.service import CONNECTED, FAILED, NEEDS_MEMBER, NO_KEY, WorkService
from core.whtai.state import Clock

httpx = httpx_module()
KEY = "whtai_sk_" + "a1B2" * 6
# Midday local time, so "today" never straddles midnight wherever this runs.
NOON = datetime(2026, 12, 11, 12, 0).astimezone()


def task(job_id: int, title: str = "", **extra) -> dict:
    return {
        "id": job_id, "title": title or f"Task {job_id}", "status": "new",
        "assignee": {"id": 7, "name": "Asha"}, **extra,
    }


class FakeWhtai:
    """Enough of the API to connect, list, change and refuse."""

    def __init__(self) -> None:
        self.tasks: list[dict] = []
        self.scopes = ["jobs:read", "jobs:write", "time:read", "time:write"]
        self.team = [{"id": 7, "name": "Asha", "job_title": "Designer"}]
        self.clock = "out"
        self.calls: list[tuple[str, str, dict]] = []
        self.fail: dict[str, httpx.Response] = {}
        self.offline = False

    def __call__(self, request):
        path = request.url.path.removeprefix("/api/v1/")
        body = json.loads(request.content) if request.content else {}
        self.calls.append((request.method, path, body))
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        if self.offline:
            raise httpx.ConnectError("no route", request=request)
        if path in self.fail:
            return self.fail[path]
        if path == "me":
            return httpx.Response(200, json={
                "key": {"id": 1, "name": "k", "scopes": self.scopes},
                "acting_as": {"id": 99, "name": "Asha"},
            })
        if path == "team":
            return httpx.Response(200, json={"data": self.team})
        if path == "jobs":
            status = request.url.params["status"]
            return httpx.Response(200, json={
                "data": [t for t in self.tasks if t["status"] == status], "has_more": False,
            })
        if path == "time/status":
            return httpx.Response(200, json={"status": f"clocked_{self.clock}"})
        if path.startswith("time/"):
            self.clock = {"time/clock-out": "out"}.get(path, "in")
            return httpx.Response(200, json={})
        parts = path.split("/")
        found = next((t for t in self.tasks if t["id"] == int(parts[1])), None)
        if found is None:
            return httpx.Response(404, json={"detail": "Not found"})
        if request.method == "PATCH":
            found.update(body)
        return httpx.Response(200, json=found)

    def changes(self) -> list[str]:
        return [f"{method} {path}" for method, path, _ in self.calls if method != "GET"]


class Immediately:
    """A worker that does not wait."""

    def submit(self, work, on_done, on_error) -> None:
        try:
            result = work()
        except Exception as exc:
            on_error(exc)
        else:
            on_done(result)

    def stop(self) -> None:
        pass


@pytest.fixture()
def api():
    return FakeWhtai()


@pytest.fixture()
def keychain(monkeypatch):
    stored = {"key": KEY}
    monkeypatch.setattr(credentials, "get_whtai_key", lambda: stored.get("key"))
    monkeypatch.setattr(
        credentials, "set_whtai_key", lambda key: stored.update(key=key) or True
    )
    monkeypatch.setattr(
        credentials, "delete_whtai_key", lambda: stored.pop("key", None) is not None
    )
    return stored


@pytest.fixture()
def config(tmp_path):
    return ConfigManager(tmp_path / "config.json")


@pytest.fixture()
def database(tmp_path):
    db = Database(tmp_path / "glitch.db")
    yield db
    db.close()


class Desk:
    """The service plus a clock to wind and a record of what came out."""

    def __init__(self, api, config, database) -> None:
        self.api = api
        self.time = NOON
        self.gate = "open"
        self.work = WorkService(
            config, database, worker=Immediately(), now=lambda: self.time,
            rng=random.Random(0),
            client_factory=lambda key: WhtaiClient(
                key, transport=httpx.MockTransport(api)
            ),
        )
        self.work.gate = lambda: self.gate
        self.alerts: list[rules.Alert] = []
        self.replies: list[tuple[str, str]] = []
        self.work.alert_raised.connect(self.alerts.append)
        self.work.replied.connect(lambda line, face: self.replies.append((line, face)))

    def wait(self, minutes: float) -> None:
        self.time += timedelta(minutes=minutes)
        self.work.tick()

    def ask(self, text: str) -> bool:
        command = parse(
            text, on_break=self.work.state.clock.state == "break",
            nagging=bool(self.work.state.pending),
            estimating=self.work.estimating is not None,
        )
        return command is not None and self.work.handle(command)


@pytest.fixture()
def desk(qt_gui_app, api, keychain, config, database):
    return Desk(api, config, database)


# --------------------------------------------------------------------- keys
def test_only_whtai_keys_are_accepted():
    assert normalise_key(f"  Bearer {KEY}\n") == KEY
    for bad in ("", "sk-123", "whtai_sk_short", KEY + " extra", KEY + "é"):
        assert normalise_key(bad) is None


# ------------------------------------------------------------------- client
def client_for(handler) -> WhtaiClient:
    return WhtaiClient(KEY, transport=httpx.MockTransport(handler))


def test_reads_are_retried_but_changes_never_are(monkeypatch):
    calls = []

    def broken(request):
        calls.append(request.method)
        return httpx.Response(503)

    client = client_for(broken)
    monkeypatch.setattr(client._stopped, "wait", lambda delay: False)
    with pytest.raises(WhtaiError) as failure:
        client.me()
    assert failure.value.transient and calls == ["GET"] * 3
    calls.clear()
    with pytest.raises(WhtaiError):
        client.clock_in(7)
    assert calls == ["POST"]


def test_being_rate_limited_stops_further_requests():
    calls = []

    def limited(request):
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "40"})

    client = client_for(limited)
    for _ in range(2):
        with pytest.raises(WhtaiError) as failure:
            client.me()
        assert failure.value.kind == "rate_limited"
    assert len(calls) == 1


def test_the_key_never_follows_a_redirect():
    hosts = []

    def redirect(request):
        hosts.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://evil.example/"})

    with pytest.raises(WhtaiError):
        client_for(redirect).me()
    assert set(hosts) == {"app.whtai.io"}


def test_pages_are_followed():
    def pages(request):
        if "before_id" in request.url.params:
            return httpx.Response(200, json={"data": [task(1)], "has_more": False})
        return httpx.Response(
            200, json={"data": [task(2)], "has_more": True, "next_before_id": 2}
        )

    assert [job.id for job in client_for(pages).jobs(7, "new")] == [2, 1]


def test_one_unreadable_task_does_not_hide_the_rest():
    rows = [{"title": "no id"}, "nonsense", task(3, status="someday", urgency="huge")]
    client = client_for(lambda request: httpx.Response(200, json={"data": rows}))
    assert [job.id for job in client.jobs(7, "new")] == [3]


@pytest.mark.parametrize("body", [b"", b"<html>", b"[]", b'{"data": 3}'])
def test_a_garbled_answer_is_an_error_not_a_crash(body):
    client = client_for(lambda request: httpx.Response(200, content=body))
    with pytest.raises(WhtaiError):
        client.me()
    with pytest.raises(WhtaiError):
        client.team()


@pytest.mark.parametrize(
    "payload, state",
    [
        ({"clocked_in": True, "clocked_in_at": "2026-12-11T04:00:00Z"}, "working"),
        ({"clocked_in": True, "on_break": True}, "break"),
        ({"data": {"status": "clocked_out"}}, "off"),
        ({"status": "not_clocked_in"}, "off"),
        ({"status": "on_break"}, "break"),
    ],
)
def test_clock_replies(payload, state):
    assert read_clock(payload).state == state


def test_an_unfamiliar_clock_reply_is_not_guessed_at():
    assert read_clock({"hello": 1}) is None


# -------------------------------------------------------------------- rules
def job(job_id: int, due: datetime | None = None, **extra) -> Job:
    return Job.from_json(task(job_id, deadline=due.isoformat() if due else None, **extra))


def test_a_task_due_today_is_not_overdue_this_morning():
    for value in ("2026-12-11", "2026-12-11T00:00:00", "2026-12-11T00:00:00+05:30"):
        deadline = parse_deadline(value)
        assert deadline.whole_day and deadline.day == NOON.date()
        assert rules.deadline_label(deadline, NOON) == "Due today"


def test_the_best_task_comes_first():
    jobs = [
        job(1), job(2, urgency="high"), job(3, NOON - timedelta(hours=1)),
        job(4, urgency="high", blocked=True), job(5, NOON + timedelta(hours=5)),
    ]
    assert [j.id for j in rules.up_next(jobs, NOON)] == [3, 2, 5, 1, 4]


def test_glitch_gets_crosser_each_time_it_is_ignored():
    faces = [rules.nag_alert([job(1)], n, NOON, random.Random(0)).animation for n in range(6)]
    assert faces == ["annoyed", "angry", "begging", "angry", "angry", "angry"]


def test_every_face_and_button_exists(registry):
    many, rng = [job(1), job(2, urgency="high")], random.Random(0)
    due = [job(3, NOON + timedelta(minutes=30)), job(4, NOON)]
    alerts = [
        rules.new_task_alert(many, NOON, rng), rules.new_task_alert(many[:1], NOON, rng),
        rules.new_task_alert(many[1:], NOON, rng),
        *(rules.nag_alert(many, n, NOON, rng) for n in range(5)),
        rules.due_soon_alert(due, NOON, 3), rules.overdue_alert(due, NOON, None),
    ]
    for alert in alerts:
        assert registry.has(alert.animation)
        assert alert.headline and alert.title
        assert all(hasattr(WorkService, f"do_{name}") for _, name in alert.actions)


def test_finding_a_task_by_what_was_heard():
    jobs = [job(1, title="Design the logo"), job(2, title="Logo animation"),
            job(3, title="Call Ravi", reference="T-9")]
    found = lambda text: [j.id for j in rules.find_jobs(jobs, text, NOON)]  # noqa: E731
    assert found("design the logo.") == [1]
    assert found("logo") == [1, 2]
    assert found("ravi call") == [3]
    assert found("T-9") == found("#3") == [3]
    assert found("Cal Ravi") == [3]        # misheard
    assert found("pay the rent") == []


# ----------------------------------------------------------------- commands
@pytest.mark.parametrize(
    "message, name, text",
    [
        ("What are my tasks?", "list", ""),
        ("Hey Glitch, show me my tasks please.", "list", ""),
        ("what’s next", "next", ""),
        ("Start the next task.", "start", ""),
        ("start task design the logo", "start", "design the logo"),
        ("I'm working on the logo", "start", "the logo"),
        ("pause my task", "pause", ""),
        ("I'm done with this task.", "done", ""),
        ("mark call Ravi as done", "done", "call ravi"),
        ("Clock in.", "clock_in", ""),
        ("clock me out", "clock_out", ""),
        ("I'm taking a break", "start_break", ""),
        ("lunch break", "start_break", ""),
        ("back to work", "end_break", ""),
        ("refresh my tasks", "refresh", ""),
        ("how long have I worked today?", "status", ""),
    ],
)
def test_work_instructions(message, name, text):
    command = parse(message)
    assert command is not None and (command.name, command.text) == (name, text)
    assert hasattr(WorkService, f"do_{name}")


@pytest.mark.parametrize(
    "message",
    ["", "hello", "got it", "I'm back", "30 minutes", "open spotify", "start notepad",
     "remind me to clock in in 20 minutes", "be quiet for an hour", "I need a new job",
     "what's the next big thing", "don't break anything", "estimate the universe"],
)
def test_everything_else_is_left_alone(message):
    assert parse(message) is None


def test_some_words_only_mean_work_when_there_is_something_to_answer():
    assert parse("got it", nagging=True).name == "ack"
    assert parse("I'm back!", on_break=True).name == "end_break"
    assert parse("about 30 minutes", estimating=True) == Command("estimate", minutes=30)


def test_local_commands_still_reach_the_local_tools():
    assert intents.parse("start notepad").name == "open_app"


# --------------------------------------------------------------- connecting
def test_connecting_finds_the_member_by_name(desk):
    desk.work.start()
    assert desk.work.connection == CONNECTED and desk.work.member.id == 7


def test_without_a_key_nothing_is_requested(desk, keychain, api):
    keychain.clear()
    desk.work.start()
    assert desk.work.connection == NO_KEY and api.calls == []
    assert not desk.ask("what are my tasks")


def test_two_people_with_one_name_have_to_choose(desk, api, config):
    api.team = [{"id": 7, "name": "Asha"}, {"id": 8, "name": "Asha"}]
    desk.work.start()
    assert desk.work.connection == NEEDS_MEMBER
    config.set("whtai_member_id", 8)
    assert desk.work.connection == CONNECTED and desk.work.member.id == 8


def test_a_bad_key_is_not_kept(desk, keychain, api):
    keychain.clear()
    api.fail["me"] = httpx.Response(401, json={"detail": {"code": "x", "message": "Nope."}})
    results = []
    desk.work.key_checked.connect(lambda ok, why: results.append((ok, why)))
    desk.work.save_key(KEY)
    desk.work.save_key("rubbish")
    assert [ok for ok, _ in results] == [False, False]
    assert results[0][1] == "Nope." and keychain == {}


def test_an_outage_heals_itself_but_a_revoked_key_does_not(desk, api, monkeypatch):
    monkeypatch.setattr("core.whtai.client.READ_RETRIES", 0)
    api.offline = True
    desk.work.start()
    assert desk.work.connection == FAILED
    api.offline = False
    desk.wait(1)
    assert desk.work.connection == CONNECTED

    api.fail["jobs"] = httpx.Response(401, json={"detail": "Revoked"})
    desk.wait(3)
    assert desk.work.connection == FAILED
    before = len(api.calls)
    desk.wait(3)
    assert len(api.calls) == before


def test_disconnecting_forgets_everything(desk, keychain, api):
    api.tasks = [task(1)]
    desk.work.start()
    desk.work.remove_key()
    assert keychain == {} and desk.work.jobs == [] and desk.work.connection == NO_KEY


# ------------------------------------------------------------------- alerts
def test_existing_tasks_are_not_announced_but_new_ones_are(desk, api):
    api.tasks = [task(1)]
    desk.work.start()
    assert desk.alerts == []
    api.tasks.append(task(2, "Fix the header"))
    desk.wait(2)
    assert [a.kind for a in desk.alerts] == ["new_task"]
    assert desk.alerts[0].title == "Fix the header" and desk.alerts[0].animation == "excited"
    desk.wait(2)
    assert len(desk.alerts) == 1


def test_the_first_task_ever_is_announced(desk, api):
    desk.work.start()
    api.tasks = [task(1)]
    desk.wait(2)
    assert [a.kind for a in desk.alerts] == ["new_task"]


def new_task(desk, api) -> None:
    desk.work.start()
    api.tasks.append(task(5, "Ship it"))
    desk.wait(2)
    desk.alerts.clear()


def test_ignored_tasks_bring_an_angrier_glitch(desk, api):
    new_task(desk, api)
    for _ in range(4):
        desk.wait(10)
    assert [a.animation for a in desk.alerts] == ["annoyed", "angry", "begging", "angry"]


def test_got_it_ends_the_nagging(desk, api):
    new_task(desk, api)
    assert desk.ask("got it")
    desk.wait(30)
    assert desk.alerts == []


def test_starting_the_task_ends_the_nagging(desk, api):
    new_task(desk, api)
    desk.work.perform("start", 5)
    desk.wait(30)
    assert desk.alerts == []


def test_a_restart_remembers_what_was_said(desk, api, config, database):
    new_task(desk, api)
    desk.wait(10)
    again = Desk(api, config, database)
    again.time = desk.time + timedelta(minutes=10)
    again.work.start()
    assert [a.animation for a in again.alerts] == ["angry"]


def test_nothing_is_said_at_a_bad_moment_and_nothing_is_lost(desk, api):
    desk.work.start()
    api.tasks = [task(1)]
    for gate in ("busy", "away", "quiet"):
        desk.gate = gate
        desk.wait(2)
    assert desk.alerts == []
    desk.gate = "open"
    desk.wait(2)
    assert [a.kind for a in desk.alerts] == ["new_task"]


def test_a_deadline_is_mentioned_once_even_when_quiet(desk, api):
    api.tasks = [task(1, deadline=(NOON + timedelta(minutes=90)).isoformat())]
    desk.gate = "quiet"
    desk.work.start()
    assert desk.alerts == []
    desk.wait(40)
    desk.wait(5)
    assert [(a.kind, a.animation) for a in desk.alerts] == [("deadline", "scared")]


def test_overdue_work_is_raised_once_a_day_together(desk, api):
    late = (NOON - timedelta(days=2)).isoformat()
    api.tasks = [task(1, deadline=late), task(2, deadline=late)]
    desk.work.start()
    desk.wait(5)
    assert [(a.kind, a.animation) for a in desk.alerts] == [("overdue", "angry")]
    assert "2 tasks" in desk.alerts[0].headline
    desk.wait(24 * 60)
    assert len(desk.alerts) == 2


def test_turning_notifications_off(desk, api, config):
    config.set("whtai_notify_new", False)
    config.set("whtai_notify_deadlines", False)
    desk.work.start()
    api.tasks = [task(1, deadline=(NOON - timedelta(days=1)).isoformat())]
    desk.wait(2)
    desk.wait(30)
    assert desk.alerts == []


# ------------------------------------------------------------------ actions
def test_starting_a_task_clocks_in_and_marks_it_in_progress(desk, api):
    api.tasks = [task(1, "Logo")]
    desk.work.start()
    assert desk.ask("start the next task")
    assert api.changes() == ["POST time/clock-in", "POST jobs/1/timer/start", "PATCH jobs/1"]
    assert desk.work.state.timer.job_id == 1 and api.tasks[0]["status"] == "in_progress"
    assert desk.work.state.clock.state == "working" and desk.replies[-1][1] == "excited"


def test_a_start_that_fails_halfway_keeps_what_did_happen(desk, api):
    api.tasks = [task(1)]
    api.fail["jobs/1/timer/start"] = httpx.Response(500, json={"detail": "Broken"})
    desk.work.start()
    desk.ask("start the next task")
    assert desk.work.state.clock.state == "working" and desk.work.state.timer is None
    assert desk.replies[-1] == ("Broken", "confused")


def test_already_clocked_in_elsewhere_counts_as_done(desk, api):
    desk.work.start()
    api.fail["time/clock-in"] = httpx.Response(
        409, json={"detail": {"code": "already_clocked_in", "message": "Already clocked in"}}
    )
    desk.ask("clock in")
    assert desk.work.state.clock.state == "working"


def test_a_missing_estimate_is_asked_for_then_the_task_starts(desk, api):
    api.tasks = [task(1, "Logo")]
    desk.work.start()
    api.fail["jobs/1/timer/start"] = httpx.Response(
        400, json={"detail": {"code": "estimate_required", "message": "Needs an estimate"}}
    )
    desk.ask("start the next task")
    assert desk.work.estimating.id == 1 and desk.work.state.timer is None
    api.fail.clear()
    assert desk.ask("30 minutes")
    assert api.tasks[0]["estimate_minutes"] == 30 and desk.work.state.timer.job_id == 1


def test_finishing_the_last_task(desk, api):
    api.tasks = [task(1, "Logo")]
    desk.work.start()
    desk.ask("start the next task")
    desk.ask("I'm done with this task")
    assert api.tasks[0]["status"] == "completed"
    assert desk.work.state.timer is None and desk.replies[-1][1] == "excited"


def test_a_task_finished_elsewhere_stops_the_timer(desk, api):
    api.tasks = [task(1)]
    desk.work.start()
    desk.ask("start the next task")
    api.tasks[0]["status"] = "completed"
    desk.wait(2)
    assert desk.work.state.timer is None


def test_a_break_pauses_the_task_and_picks_it_up_again(desk, api):
    api.tasks = [task(1)]
    desk.work.start()
    desk.ask("start the next task")
    desk.ask("take a break")
    assert desk.work.state.clock.state == "break" and desk.work.state.timer is None
    desk.ask("I'm back")
    assert desk.work.state.clock.state == "working" and desk.work.state.timer.job_id == 1


def test_an_ambiguous_name_changes_nothing(desk, api):
    api.tasks = [task(1, "Logo design"), task(2, "Logo animation")]
    desk.work.start()
    desk.ask("complete task logo")
    assert api.changes() == [] and "Which one?" in desk.replies[-1][0]


def test_a_loose_phrase_that_names_no_task_is_conversation(desk):
    desk.work.start()
    assert not desk.ask("I'm working on my patience")
    assert desk.replies == []


def test_a_read_only_key_says_so(desk, api):
    api.scopes = ["jobs:read"]
    api.tasks = [task(1, "Logo")]
    desk.work.start()
    desk.ask("mark logo as done")
    desk.ask("clock in")
    assert api.changes() == []
    assert "jobs:write" in desk.replies[0][0] and "time:write" in desk.replies[1][0]


def test_a_second_click_waits_for_the_first(desk, api):
    desk.work.start()
    desk.work.busy = True
    desk.ask("clock in")
    assert api.changes() == []


def test_the_clock_follows_a_change_made_elsewhere(desk, api):
    desk.work.start()
    api.clock = "in"
    desk.wait(2)
    assert desk.work.state.clock.state == "working"


# -------------------------------------------------------------------- state
def test_hours_worked_leave_out_the_break():
    clock = Clock()
    clock.clock_in(1000, "d")
    clock.start_break(4600)
    assert clock.worked(9999) == 3600
    clock.end_break(6400)
    clock.clock_out(8200)
    assert clock.worked(99999) == 5400


def test_unreadable_saved_state_starts_fresh(qt_gui_app, config, database):
    database.save_state("whtai", "{not json")
    assert WorkService(config, database, worker=Immediately()).state.known is None


def test_titles_are_kept_to_one_short_line():
    title = Job.from_json(task(1, "a\n\nb " + "x" * 900)).title
    assert "\n" not in title and len(title) <= 300
