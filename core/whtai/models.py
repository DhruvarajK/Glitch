"""What the whtai API sends, reduced to what Glitch uses.

Parsing is forgiving on purpose: a field or status added on the server later
must not make the whole list disappear.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Any

ACTIVE_STATUSES = ("new", "in_progress")
URGENCY_RANK = {"high": 0, "medium": 1, "low": 2}


@dataclass(frozen=True)
class Deadline:
    """When a task is due: a moment, or just a calendar day."""

    at: datetime            # aware; for a whole day, the end of it
    whole_day: bool = False

    @property
    def day(self) -> date:
        return self.at.astimezone().date()


def parse_moment(value: Any) -> datetime | None:
    """An ISO timestamp as an aware datetime. One with no zone is UTC."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def parse_deadline(value: Any) -> Deadline | None:
    """Deadlines are set as a calendar day, so midnight means "that day".

    Reading midnight literally would call a task overdue on the very morning
    it is due.
    """
    moment = parse_moment(value)
    if moment is None:
        return None
    if moment.time() == time(0, 0):
        end = datetime.combine(moment.date(), time(23, 59, 59)).astimezone()
        return Deadline(end, whole_day=True)
    return Deadline(moment)


def _name(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("name")
    return clean(value) or None


def clean(value: Any, limit: int = 300) -> str:
    """Server text on one line, so a pasted paragraph cannot fill the screen."""
    text = " ".join(str(value).split()) if value is not None else ""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


@dataclass(frozen=True)
class Job:
    """One task."""

    id: int
    title: str
    status: str = "new"
    reference: str | None = None
    urgency: str | None = None
    deadline: Deadline | None = None
    blocked: bool = False
    project: str | None = None
    customer: str | None = None
    assignee_id: int | None = None
    created_by: str | None = None

    @property
    def context(self) -> str | None:
        return self.project or self.customer or self.reference

    @property
    def active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Job":
        assignee = data.get("assignee")
        urgency = data.get("urgency")
        return cls(
            id=int(data["id"]),
            title=clean(data.get("title")) or f"Task {data['id']}",
            status=str(data.get("status") or "new"),
            reference=clean(data.get("reference")) or None,
            urgency=urgency if urgency in URGENCY_RANK else None,
            deadline=parse_deadline(data.get("deadline")),
            blocked=bool(data.get("blocked")),
            project=_name(data.get("project")),
            customer=clean(data.get("customer_name")) or None,
            assignee_id=assignee.get("id") if isinstance(assignee, dict) else None,
            created_by=_name(data.get("created_by")),
        )


@dataclass(frozen=True)
class Member:
    id: int
    name: str
    title: str | None = None


@dataclass(frozen=True)
class Identity:
    """Who the key acts as, and what it is allowed to do."""

    name: str
    scopes: frozenset[str] = frozenset()

    def can(self, scope: str) -> bool:
        return scope in self.scopes


@dataclass(frozen=True)
class ClockReading:
    state: str  # "off" | "working" | "break"
    since: datetime | None = None
