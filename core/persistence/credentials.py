"""API key storage backed by Windows Credential Manager or the macOS Keychain.

Keys never touch config.json, the database or the log file. If the platform
keyring is unavailable, an environment variable is accepted as a development
fallback and nothing is persisted.
"""
from __future__ import annotations

import os

from core.utils.constants import (
    KEYRING_SERVICE,
    KEYRING_USERNAME,
    KEYRING_WHTAI_USERNAME,
)
from core.utils.logger import get_logger

log = get_logger("credentials")

ENV_VAR = "OPENAI_API_KEY"
WHTAI_ENV_VAR = "WHTAI_API_KEY"


def _load(username: str, env_var: str) -> str | None:
    try:
        import keyring

        key = keyring.get_password(KEYRING_SERVICE, username)
        if key:
            return key.strip()
    except Exception:  # a locked or missing keyring must not stop startup
        log.warning("Credential store unavailable; falling back to the environment")

    env_key = os.environ.get(env_var)
    return env_key.strip() if env_key else None


def _save(username: str, key: str) -> bool:
    key = (key or "").strip()
    if not key:
        return _delete(username)
    try:
        import keyring

        keyring.set_password(KEYRING_SERVICE, username, key)
        log.info("%s saved to the credential store", username)
        return True
    except Exception:
        log.exception("Could not save %s", username)
        return False


def _delete(username: str) -> bool:
    try:
        import keyring

        keyring.delete_password(KEYRING_SERVICE, username)
        log.info("%s removed from the credential store", username)
        return True
    except Exception:
        # Deleting a key that was never stored is not an error worth surfacing.
        return False


# ------------------------------------------------------------------- OpenAI
def get_api_key() -> str | None:
    """Return the stored key, falling back to the environment."""
    return _load(KEYRING_USERNAME, ENV_VAR)


def set_api_key(key: str) -> bool:
    """Store the key securely. Returns False when it could not be saved."""
    return _save(KEYRING_USERNAME, key)


def delete_api_key() -> bool:
    return _delete(KEYRING_USERNAME)


def has_api_key() -> bool:
    return bool(get_api_key())


def masked_api_key() -> str:
    """A display form that never reveals the key."""
    key = get_api_key()
    if not key:
        return ""
    return f"{key[:3]}...{key[-4:]}" if len(key) > 12 else "*" * len(key)


# -------------------------------------------------------------------- whtai
def get_whtai_key() -> str | None:
    return _load(KEYRING_WHTAI_USERNAME, WHTAI_ENV_VAR)


def set_whtai_key(key: str) -> bool:
    return _save(KEYRING_WHTAI_USERNAME, key)


def delete_whtai_key() -> bool:
    return _delete(KEYRING_WHTAI_USERNAME)
