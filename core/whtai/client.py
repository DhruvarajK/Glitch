"""A small blocking client for the whtai developer API.

Every call blocks, so it only ever runs on the service's worker thread. Reads
are retried on network trouble; changes are sent exactly once, so a clock-in is
never recorded twice.
"""
from __future__ import annotations

import random
import re
import threading
import time
from typing import Any

from core.utils.constants import APP_NAME, APP_VERSION
from core.utils.http import httpx_module
from core.utils.logger import get_logger
from core.whtai.models import ClockReading, Identity, Job, Member, clean, parse_moment

log = get_logger("whtai")

BASE_URL = "https://app.whtai.io/api/v1/"
TASKS_PAGE = "https://app.whtai.io/jobs"
TIMEOUT = 15.0
READ_RETRIES = 2
PAGE_SIZE = 100
MAX_PAGES = 3

_KEY = re.compile(r"whtai_sk_[A-Za-z0-9_-]{11,191}")


def normalise_key(raw: str) -> str | None:
    """The key in what was pasted, or None when it is not a whtai key."""
    key = (raw or "").strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return key if _KEY.fullmatch(key) else None


class WhtaiError(Exception):
    """Any failure, carrying a line that can be shown to the user."""

    def __init__(
        self, kind: str, message: str, *, code: str | None = None, status: int = 0
    ) -> None:
        super().__init__(message)
        self.kind = kind  # offline | rate_limited | auth | scope | server | unexpected
        self.message = message
        self.code = code
        self.status = status

    @property
    def transient(self) -> bool:
        """Worth trying again later without the user doing anything."""
        return self.kind in ("offline", "rate_limited") or self.status >= 500

    def _mentions(self, *phrases: str) -> bool:
        text = f"{self.code or ''} {self.message}".lower().replace("_", " ")
        return any(phrase in text for phrase in phrases)

    @property
    def already_there(self) -> bool:
        """The clock or timer was changed elsewhere and is where we wanted it."""
        return (
            self.kind == "server"
            and 400 <= self.status < 500
            and self.code not in ("invalid_team_member", "validation_error")
            and self._mentions(
                "already", "not clocked", "no open", "not on break",
                "no active", "not running", "no running",
            )
        )

    @property
    def needs_estimate(self) -> bool:
        return self.kind == "server" and self._mentions("estimate")


class WhtaiClient:
    """One key's view of whtai."""

    def __init__(
        self, key: str, *, base_url: str = BASE_URL, transport: Any = None
    ) -> None:
        self._httpx = httpx_module()
        self._stopped = threading.Event()
        self._limited_until = 0.0
        self._http = self._httpx.Client(
            base_url=base_url,
            timeout=TIMEOUT,
            transport=transport,
            # A redirect is never expected, and must not carry the key away.
            follow_redirects=False,
            headers={
                "Authorization": f"Bearer {key}",
                "Accept": "application/json",
                "User-Agent": f"{APP_NAME}/{APP_VERSION}",
            },
        )

    def stop(self) -> None:
        """Give up on retries. Safe to call from another thread."""
        self._stopped.set()

    def close(self) -> None:
        self.stop()
        self._http.close()

    # -------------------------------------------------------------- reading
    def me(self) -> Identity:
        data = self._get("me")
        try:
            return Identity(
                name=clean(data["acting_as"]["name"]),
                scopes=frozenset(str(s) for s in data["key"].get("scopes") or ()),
            )
        except (KeyError, TypeError, AttributeError) as exc:
            raise self._garbled() from exc

    def team(self) -> list[Member]:
        members = []
        for entry in self._rows(self._get("team")):
            try:
                members.append(
                    Member(
                        int(entry["id"]),
                        clean(entry["name"]),
                        clean(entry.get("job_title")) or None,
                    )
                )
            except (KeyError, TypeError, ValueError):
                log.debug("Skipped an unreadable team member")
        return members

    def jobs(self, assignee: int, status: str) -> list[Job]:
        """Every task one person has in a status, following pages."""
        found: list[Job] = []
        before: int | None = None
        for _ in range(MAX_PAGES):
            params = {"assignee_id": assignee, "status": status, "limit": PAGE_SIZE}
            if before is not None:
                params["before_id"] = before
            page = self._get("jobs", params)
            for entry in self._rows(page):
                try:
                    found.append(Job.from_json(entry))
                except (KeyError, TypeError, ValueError):
                    log.debug("Skipped an unreadable task")
            before = page.get("next_before_id")
            if not page.get("has_more") or before is None:
                break
        return found

    def job(self, job_id: int) -> Job:
        return self._job(self._get(f"jobs/{job_id}"))

    def clock(self, member: int) -> ClockReading | None:
        return read_clock(self._get("time/status", {"team_member_id": member}))

    # ------------------------------------------------------------- changing
    def set_status(self, job_id: int, status: str) -> Job:
        return self._job(self._send("PATCH", f"jobs/{job_id}", {"status": status}))

    def set_estimate(self, job_id: int, minutes: int) -> Job:
        return self._job(
            self._send("PATCH", f"jobs/{job_id}", {"estimate_minutes": int(minutes)})
        )

    def start_timer(self, job_id: int, member: int) -> None:
        self._send("POST", f"jobs/{job_id}/timer/start", {"team_member_id": member})

    def stop_timer(self, job_id: int, member: int) -> None:
        self._send("POST", f"jobs/{job_id}/timer/stop", {"team_member_id": member})

    def clock_in(self, member: int) -> None:
        self._send("POST", "time/clock-in", {"team_member_id": member})

    def clock_out(self, member: int) -> None:
        self._send("POST", "time/clock-out", {"team_member_id": member})

    def start_break(self, member: int) -> None:
        self._send("POST", "time/break/start", {"team_member_id": member})

    def end_break(self, member: int) -> None:
        self._send("POST", "time/break/end", {"team_member_id": member})

    # ------------------------------------------------------------- plumbing
    @staticmethod
    def _garbled() -> WhtaiError:
        return WhtaiError("unexpected", "whtai sent something I didn't understand.")

    def _job(self, data: dict[str, Any]) -> Job:
        try:
            return Job.from_json(data)
        except (KeyError, TypeError, ValueError) as exc:
            raise self._garbled() from exc

    def _rows(self, page: dict[str, Any]) -> list[dict[str, Any]]:
        rows = page.get("data")
        if not isinstance(rows, list):
            raise self._garbled()
        return [row for row in rows if isinstance(row, dict)]

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        attempt = 0
        while True:
            try:
                return self._request("GET", path, params=params)
            except WhtaiError as exc:
                if (
                    not exc.transient
                    or exc.kind == "rate_limited"
                    or attempt >= READ_RETRIES
                ):
                    raise
                # 0.6 s, then 1.8 s, with a little jitter.
                delay = 0.6 * 3**attempt * random.uniform(0.8, 1.2)
                if self._stopped.wait(delay):
                    raise
                attempt += 1

    def _send(self, method: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._request(method, path, json=body)

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        wait = self._limited_until - time.monotonic()
        if wait > 0:
            raise self._rate_limited(wait)
        try:
            response = self._http.request(method, path, **kwargs)
        except self._httpx.HTTPError as exc:
            log.info("whtai unreachable: %s", type(exc).__name__)
            raise WhtaiError(
                "offline", "I can't reach whtai. Check your internet connection."
            ) from exc

        try:
            payload = response.json() if response.content else {}
        except ValueError:
            payload = None

        if 200 <= response.status_code < 300:
            if not isinstance(payload, dict):
                raise self._garbled()
            return payload
        raise self._failure(response, payload)

    def _rate_limited(self, wait: float) -> WhtaiError:
        return WhtaiError(
            "rate_limited",
            f"whtai asked me to slow down. Try again in {max(1, round(wait))}s.",
            status=429,
        )

    def _failure(self, response: Any, payload: Any) -> WhtaiError:
        status = response.status_code
        code, message = error_detail(payload)
        if status == 401:
            return WhtaiError(
                "auth",
                message or "whtai didn't accept this key. It may have been revoked.",
                code=code, status=status,
            )
        if status == 403 and code == "insufficient_scope":
            return WhtaiError(
                "scope", message or "This key isn't allowed to do that.",
                code=code, status=status,
            )
        if status == 429:
            try:
                wait = float(response.headers.get("Retry-After", 30))
            except ValueError:
                wait = 30.0
            wait = min(max(wait, 1.0), 3600.0)
            self._limited_until = time.monotonic() + wait
            return self._rate_limited(wait)
        return WhtaiError(
            "server", message or f"whtai returned an error ({status}).",
            code=code, status=status,
        )


def error_detail(payload: Any) -> tuple[str | None, str | None]:
    """The code and message in an error body, in any of the shapes whtai uses."""
    if not isinstance(payload, dict):
        return None, None
    detail = payload.get("detail", payload)
    if isinstance(detail, str):
        return None, clean(detail)
    if isinstance(detail, list):
        first = detail[0] if detail and isinstance(detail[0], dict) else {}
        return "validation_error", clean(first.get("msg")) or None
    if isinstance(detail, dict):
        code = detail.get("code")
        return (str(code) if code else None), clean(detail.get("message")) or None
    return None, None


def read_clock(payload: dict[str, Any]) -> ClockReading | None:
    """Where the user is on the clock, or None when the reply is unfamiliar.

    The reply is not described in the API reference, so this reads the common
    shapes and gives up on anything else rather than guessing.
    """
    root = payload.get("data") if isinstance(payload.get("data"), dict) else payload

    def since(*names: str):
        return next((m for n in names if (m := parse_moment(root.get(n)))), None)

    started = ("clocked_in_at", "clock_in_at", "since", "started_at")
    if root.get("on_break") is True:
        return ClockReading("break", since("break_started_at", "since"))
    if isinstance(root.get("clocked_in"), bool):
        return (
            ClockReading("working", since(*started))
            if root["clocked_in"]
            else ClockReading("off")
        )
    status = str(root.get("status") or root.get("state") or "").lower()
    if "break" in status:
        return ClockReading("break", since("break_started_at", "since"))
    if "out" in status or "not" in status or status == "off":
        return ClockReading("off")
    if status in ("in", "on") or "clocked" in status or "working" in status:
        return ClockReading("working", since(*started))
    return None
