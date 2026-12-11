"""What has to survive a restart: the clock, the timer and what was said.

Without it, Glitch would announce every open task as new each morning and
forget it had already been told "got it".
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from typing import Any

from core.persistence.database import Database
from core.utils.logger import get_logger

log = get_logger("whtai")

STATE_NAME = "whtai"
# Enough to cover every open deadline without growing for ever.
MAX_REMEMBERED = 200


@dataclass
class Clock:
    """The time clock as last known. Times are epoch seconds.

    whtai only reports the clock to a key with the `time:read` scope; without
    it, this is the record.
    """

    state: str = "off"  # "off" | "working" | "break"
    clocked_in_at: float | None = None
    segment_start: float | None = None
    break_started_at: float | None = None
    last_break_ended_at: float | None = None
    worked_before: float = 0.0
    day: str = ""
    resume_job: int | None = None  # picked up again when the break ends

    def worked(self, now: float) -> float:
        running = now - (self.segment_start or now) if self.state == "working" else 0.0
        return self.worked_before + max(0.0, running)

    def clock_in(self, now: float, day: str) -> None:
        if self.day != day:
            self.worked_before = 0.0
        self.day = day
        self.state = "working"
        self.clocked_in_at = self.segment_start = now
        self.break_started_at = self.last_break_ended_at = None
        self.resume_job = None

    def start_break(self, now: float, resume: int | None = None) -> None:
        self.worked_before = self.worked(now)
        self.state = "break"
        self.clocked_in_at = self.clocked_in_at or now
        self.segment_start = None
        self.break_started_at = now
        self.resume_job = resume

    def end_break(self, now: float) -> None:
        self.state = "working"
        self.segment_start = self.last_break_ended_at = now
        self.break_started_at = None
        self.resume_job = None

    def clock_out(self, now: float) -> None:
        self.worked_before = self.worked(now)
        self.state = "off"
        self.segment_start = self.break_started_at = self.resume_job = None


@dataclass
class Timer:
    job_id: int
    title: str
    started_at: float


@dataclass
class WorkState:
    # None until the first sync, so an existing list is not all "new".
    known: list[int] | None = None
    fresh: list[int] = field(default_factory=list)     # new, not announced yet
    pending: list[int] = field(default_factory=list)   # announced, not picked up
    nags: int = 0
    last_task_alert: float = 0.0
    deadlines: list[str] = field(default_factory=list)
    overdue_day: str = ""
    said: list[str] = field(default_factory=list)      # once-per-stretch remarks
    last_task_stop: float = 0.0
    clock: Clock = field(default_factory=Clock)
    timer: Timer | None = None

    def forget_tasks(self) -> None:
        """Start the task list over, for a different person or key."""
        fresh = WorkState()
        for name in ("known", "fresh", "pending", "nags", "last_task_alert",
                     "deadlines", "overdue_day"):
            setattr(self, name, getattr(fresh, name))

    def remember_deadlines(self, keys: list[str]) -> None:
        self.deadlines = (self.deadlines + keys)[-MAX_REMEMBERED:]

    def say_once(self, key: str) -> bool:
        if key in self.said:
            return False
        self.said.append(key)
        return True

    def unsay(self, *keys: str) -> None:
        self.said = [key for key in self.said if key not in keys]


def _build(cls: type, data: dict[str, Any]) -> Any:
    names = {f.name for f in fields(cls)}
    return cls(**{key: value for key, value in data.items() if key in names})


def load_state(database: Database | None) -> WorkState:
    if database is None or not database.available:
        return WorkState()
    raw = database.load_state(STATE_NAME)
    if not raw:
        return WorkState()
    try:
        data = json.loads(raw)
        state = _build(WorkState, data)
        state.clock = _build(Clock, data.get("clock") or {})
        state.timer = _build(Timer, data["timer"]) if data.get("timer") else None
        return state
    except (ValueError, TypeError, KeyError, AttributeError):
        log.warning("Stored work state was unreadable; starting fresh")
        return WorkState()


def save_state(database: Database | None, state: WorkState) -> None:
    if database is not None and database.available:
        database.save_state(STATE_NAME, json.dumps(asdict(state)))
