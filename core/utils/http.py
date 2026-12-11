"""Choosing the HTTP library every part of Glitch shares."""
from __future__ import annotations


def httpx_module():
    """Return the HTTP library the installed openai SDK is built on.

    Recent openai releases moved from `httpx` to pydantic's `httpx2` fork. The
    client we hand to AsyncOpenAI has to come from the same one, so prefer
    httpx2 where it exists and fall back to httpx otherwise. Both names appear
    literally here so a frozen build bundles whichever is installed.
    """
    try:
        import httpx2

        return httpx2
    except ImportError:
        import httpx

        return httpx
