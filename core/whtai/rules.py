"""Deciding what matters, as plain functions with no clock and no network."""
from __future__ import annotations

import difflib
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from core.whtai.models import URGENCY_RANK, Deadline, Job

# A deadline with a time is mentioned this long beforehand.
DEADLINE_LEAD = timedelta(hours=1)
# Day-long deadlines and overdue work wait for a civilised hour.
DAY_STARTS_AT = 9

# How Glitch takes being ignored. Each reminder about the same tasks moves one
# step on, and the last step repeats until they are picked up.
NAG_ANIMATIONS = ("annoyed", "angry", "begging", "angry")
NAG_FEELINGS: tuple[dict[str, float], ...] = (
    {"annoyance": 0.06},
    {"annoyance": 0.12, "happiness": -0.04},
    {"annoyance": 0.04, "happiness": -0.06},
    {"annoyance": 0.16, "happiness": -0.05},
)


@dataclass(frozen=True)
class Alert:
    """Something Glitch should bring up, and the buttons that answer it."""

    kind: str
    headline: str
    title: str
    detail: str = ""
    animation: str = "curious"
    feeling: dict[str, float] | None = None
    # (button label, command name), the first being the suggested one.
    actions: tuple[tuple[str, str], ...] = ()
    job_id: int | None = None


# ----------------------------------------------------------------- ordering
def _due_at(job: Job) -> float:
    return job.deadline.at.timestamp() if job.deadline else float("inf")


def up_next(jobs: list[Job], now: datetime, *, excluding: int | None = None) -> list[Job]:
    """Best first: unblocked, overdue, urgent, due soonest, started, oldest."""
    return sorted(
        (job for job in jobs if job.active and job.id != excluding),
        key=lambda job: (
            job.blocked,
            not is_overdue(job, now),
            URGENCY_RANK.get(job.urgency or "medium", 1),
            _due_at(job),
            job.status != "in_progress",
            job.id,
        ),
    )


# ---------------------------------------------------------------- deadlines
def is_overdue(job: Job, now: datetime) -> bool:
    return job.deadline is not None and job.deadline.at < now


def deadline_key(job: Job) -> str:
    """Changes when the deadline does, so a moved one is mentioned again."""
    return f"{job.id}@{int(_due_at(job))}" if job.deadline else f"{job.id}@"


def due_soon(jobs: list[Job], reminded: set[str], now: datetime) -> list[Job]:
    """Tasks whose deadline is close and has not been brought up yet."""
    local = now.astimezone()

    def close(job: Job) -> bool:
        if job.deadline is None or job.blocked or deadline_key(job) in reminded:
            return False
        if job.deadline.whole_day:
            return job.deadline.day == local.date() and local.hour >= DAY_STARTS_AT
        return now <= job.deadline.at <= now + DEADLINE_LEAD

    return sorted((job for job in jobs if job.active and close(job)), key=_due_at)


def overdue(jobs: list[Job], now: datetime) -> list[Job]:
    return sorted(
        (j for j in jobs if j.active and not j.blocked and is_overdue(j, now)), key=_due_at
    )


# ------------------------------------------------------------------ wording
def duration(seconds: float) -> str:
    minutes = int(max(0.0, seconds) // 60)
    if minutes < 60:
        return f"{minutes}m"
    hours, rest = divmod(minutes, 60)
    if hours >= 48:
        return f"{hours // 24}d"
    if hours >= 24:
        return f"1d {hours - 24}h" if hours > 24 else "1d"
    return f"{hours}h {rest}m" if rest else f"{hours}h"


def deadline_label(deadline: Deadline | None, now: datetime) -> str | None:
    if deadline is None:
        return None
    left = (deadline.at - now).total_seconds()
    if left < 0:
        return f"Overdue {duration(-left)}" if left <= -60 else "Due now"
    days = (deadline.day - now.astimezone().date()).days
    if days == 0:
        if deadline.whole_day:
            return "Due today"
        if left < 3600:
            return f"Due in {duration(left)}" if left >= 60 else "Due now"
        return f"Due {deadline.at.astimezone():%H:%M}"
    if days == 1:
        return "Due tomorrow"
    return f"Due {deadline.day.day} {deadline.day:%b}"


def describe(job: Job, now: datetime, *, unless: str = "") -> str:
    """The small print. `unless` is something the headline already says."""
    due = deadline_label(job.deadline, now)
    parts = (
        "High priority" if job.urgency == "high" else None,
        due if due != unless else None,
        job.context,
        f"from {job.created_by}" if job.created_by else None,
    )
    return " · ".join(part for part in parts if part)


def _more(jobs: list[Job]) -> str:
    return f"+{len(jobs) - 1} more" if len(jobs) > 1 else ""


def _detail(jobs: list[Job], best: Job, now: datetime, unless: str = "") -> str:
    parts = (describe(best, now, unless=unless), _more(jobs))
    return " · ".join(part for part in parts if part)


# ------------------------------------------------------------------- alerts
NEW_TASK_ACTIONS = (("Start", "start"), ("Got it", "ack"), ("Later", "later"))
START_ACTIONS = (("Start", "start"), ("Dismiss", "later"))

_NEW_ONE = ("New task just landed!", "Ooh, a new task for you!", "Fresh task, hot off whtai!")
_NAG_ONE = (
    ("Still waiting for you.", "Psst. You haven't picked this up."),
    ("Hello?! This task is STILL here.", "I've told you twice now. Twice!"),
    ("Please. Just start it. I'm begging.", "Pretty please? For me?"),
    ("That's it, I'm furious. START IT.", "Are you ignoring me or the task?!"),
)
_NAG_MANY = (
    "{n} new tasks are waiting for you.",
    "{n} tasks and zero started. Really?",
    "{n} tasks. Please. Pick one. Any one.",
    "{n} tasks! I am SO mad right now.",
)


def new_task_alert(fresh: list[Job], now: datetime, rng: random.Random) -> Alert:
    best = up_next(fresh, now)[0]
    if len(fresh) > 1:
        headline, animation = f"{len(fresh)} new tasks just landed!", "mindblown"
    elif best.urgency == "high":
        headline, animation = "Urgent new task!", "amazed"
    else:
        headline, animation = rng.choice(_NEW_ONE), "excited"
    return Alert(
        "new_task", headline, best.title, _detail(fresh, best, now), animation,
        {"energy": 0.08, "curiosity": 0.06}, NEW_TASK_ACTIONS, best.id,
    )


def nag_alert(waiting: list[Job], nags: int, now: datetime, rng: random.Random) -> Alert:
    """`nags` is how many reminders about these tasks have already been given."""
    step = min(nags, len(NAG_ANIMATIONS) - 1)
    best = up_next(waiting, now)[0]
    headline = (
        rng.choice(_NAG_ONE[step])
        if len(waiting) == 1
        else _NAG_MANY[step].format(n=len(waiting))
    )
    return Alert(
        "reminder", headline, best.title, _detail(waiting, best, now),
        NAG_ANIMATIONS[step], NAG_FEELINGS[step], NEW_TASK_ACTIONS, best.id,
    )


def due_soon_alert(jobs: list[Job], now: datetime, running: int | None) -> Alert:
    best = jobs[0]
    headline = deadline_label(best.deadline, now) or "Due soon"
    if len(jobs) > 1:
        headline = f"{len(jobs)} deadlines coming up!"
    return Alert(
        "deadline", headline, best.title, _detail(jobs, best, now, headline), "scared",
        {"energy": 0.06},
        (("On it", "later"),) if best.id == running else START_ACTIONS, best.id,
    )


def overdue_alert(jobs: list[Job], now: datetime, running: int | None) -> Alert:
    # Whatever is most worth doing, not simply the one left to rot longest.
    best = up_next(jobs, now)[0]
    many = len(jobs) > 1
    return Alert(
        "overdue",
        f"{len(jobs)} tasks are overdue!" if many else "This one is overdue!",
        best.title, _detail(jobs, best, now),
        "angry", {"annoyance": 0.12, "happiness": -0.05},
        (("On it", "later"),) if best.id == running else START_ACTIONS, best.id,
    )


# ------------------------------------------------------------------ finding
def find_jobs(jobs: list[Job], query: str, now: datetime) -> list[Job]:
    """Tasks the user might mean, most specific kind of match first.

    Dictation gets names slightly wrong, so a near miss on the title is tried
    once nothing matches properly.
    """
    wanted = " ".join(query.lower().split()).strip(" .!?\"'")
    if not wanted:
        return []
    ordered = up_next(jobs, now)

    number = wanted.removeprefix("#")
    exact = [
        job for job in ordered
        if str(job.id) == number
        or (job.reference or "").lower() == wanted
        or job.title.lower() == wanted
    ]
    if exact:
        return exact
    partial = [job for job in ordered if wanted in job.title.lower()]
    if partial:
        return partial
    words = wanted.split()
    scattered = [job for job in ordered if all(w in job.title.lower() for w in words)]
    if scattered:
        return scattered

    scores = {
        job.id: difflib.SequenceMatcher(None, wanted, job.title.lower()).ratio()
        for job in ordered
    }
    near = [job for job in ordered if scores[job.id] >= 0.72]
    return sorted(near, key=lambda job: -scores[job.id])[:1]
