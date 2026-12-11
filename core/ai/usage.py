"""The daily cost ceilings, shared by everything that makes a request."""
from __future__ import annotations

from core.persistence.config import ConfigManager
from core.persistence.database import Database


def budget_state(config: ConfigManager, database: Database | None) -> dict[str, int]:
    """Today's spend against the configured ceilings. Zero means no limit."""
    spent = (
        database.usage_today()
        if database is not None and database.available
        else {"requests": 0, "input_tokens": 0, "output_tokens": 0}
    )
    return {
        "requests": spent["requests"],
        "tokens": spent["input_tokens"] + spent["output_tokens"],
        "request_limit": int(config.get("daily_request_limit", 0) or 0),
        "token_limit": int(config.get("daily_token_limit", 0) or 0),
    }


def over_budget(config: ConfigManager, database: Database | None) -> bool:
    """True once today's spend has reached either ceiling."""
    state = budget_state(config, database)
    return bool(
        (state["request_limit"] and state["requests"] >= state["request_limit"])
        or (state["token_limit"] and state["tokens"] >= state["token_limit"])
    )
