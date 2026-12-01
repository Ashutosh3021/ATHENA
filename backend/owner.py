"""
Ownership and setup gating for ATHENA.

ATHENA is multi-user: anyone who can reach the bot can chat. Reconfiguring the
shared provider/model/personality is restricted to an "owner" so concurrent
users cannot overwrite each other's setup.

Owner resolution order:
  1. ``ATHENA_OWNER_ID`` environment variable
  2. ``config.json`` -> ``{"owner": {"telegram_user_id": "..."}}``
  3. Trust-on-first-use: when neither an owner nor ``ATHENA_SETUP_CODE`` is
     configured, the first user to run ``/setup`` becomes the owner.

Set ``ATHENA_SETUP_CODE`` to require ``/claim <code>`` before ownership is
granted. Set ``ATHENA_ALLOW_ALL_SETUP=true`` to let every user reconfigure.
The legacy ``PRIMUS_*`` names are still read as a fallback.
"""

from __future__ import annotations

import json
from typing import Optional, Tuple

from backend.constants import CONFIG_PATH, env
from backend.logger import get_errors_logger

logger = get_errors_logger(__name__)


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def _read_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning(f"[OWNER] could not read config: {exc}")
        return {}


def get_owner_id() -> Optional[str]:
    value = env("OWNER_ID")
    if value and value.strip():
        return value.strip()
    owner = _read_config().get("owner") or {}
    owner_id = owner.get("telegram_user_id")
    return str(owner_id) if owner_id else None


def get_setup_code() -> Optional[str]:
    code = env("SETUP_CODE")
    return code.strip() if code and code.strip() else None


def allow_all_setup() -> bool:
    return _truthy(env("ALLOW_ALL_SETUP"))


def is_owner(user_id: str) -> bool:
    owner = get_owner_id()
    return bool(owner) and str(user_id) == owner


def setup_allowed(user_id: str) -> bool:
    return allow_all_setup() or is_owner(user_id)


def save_owner_id(user_id: str) -> None:
    data = _read_config()
    data["owner"] = {"telegram_user_id": str(user_id)}
    tmp = CONFIG_PATH.parent / (CONFIG_PATH.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CONFIG_PATH)
    logger.info(f"[OWNER] owner set | user_id={user_id}")


def claim(user_id: str, code: str = "") -> Tuple[bool, str]:
    owner = get_owner_id()
    if owner:
        if str(user_id) == owner:
            return True, "You are already the ATHENA owner."
        return False, "ATHENA already has an owner."
    expected = get_setup_code()
    if expected and (code or "").strip() != expected:
        return False, "Invalid setup code."
    save_owner_id(user_id)
    return True, "Ownership claimed. You can now run /setup."


def ensure_setup_allowed(user_id: str) -> Tuple[bool, Optional[str]]:
    """Return ``(allowed, reason)``.

    ``reason`` is ``None`` when allowed, otherwise ``"claim"`` (an owner must
    be claimed first) or ``"owner"`` (someone else owns ATHENA).
    """
    if setup_allowed(user_id):
        return True, None
    if get_owner_id() is None and get_setup_code() is None:
        save_owner_id(user_id)
        return True, None
    if get_owner_id() is None:
        return False, "claim"
    return False, "owner"


__all__ = [
    "allow_all_setup",
    "claim",
    "ensure_setup_allowed",
    "get_owner_id",
    "get_setup_code",
    "is_owner",
    "save_owner_id",
    "setup_allowed",
]
