#!/usr/bin/env python3
"""
One-time token bootstrap for ATHENA.

Validates a Telegram bot token with ``getMe``, stores it in the secrets file
(``.secrets.env``), and enables the Telegram platform in ``config.json``.
After this, run the server and configure provider/model/personality from chat
with ``/setup``.

Usage:
    python scripts/bootstrap.py
    python scripts/bootstrap.py --token 123:ABC --owner-id 123456789
    python scripts/bootstrap.py --no-verify
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.constants import CONFIG_PATH
from backend.secrets import set_secret


def verify_token(token: str) -> dict:
    import httpx

    response = httpx.get(
        f"https://api.telegram.org/bot{token}/getMe", timeout=20.0
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description", "Telegram rejected the token"))
    return payload["result"]


def enable_telegram(owner_id: str | None) -> None:
    data: dict = {}
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            data = {}

    telegram = data.setdefault("messaging", {}).setdefault("telegram", {})
    telegram["enabled"] = True
    telegram["secret_ref"] = "messaging.telegram.bot_token"

    if owner_id:
        data.setdefault("owner", {})["telegram_user_id"] = str(owner_id)

    tmp = CONFIG_PATH.parent / (CONFIG_PATH.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CONFIG_PATH)


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap the ATHENA Telegram bot token.")
    parser.add_argument("--token", help="Bot token (prompted securely if omitted)")
    parser.add_argument("--owner-id", help="Telegram user ID to pre-bind as owner")
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="Skip the Telegram getMe validation call",
    )
    args = parser.parse_args()

    token = (args.token or getpass.getpass("Telegram bot token: ")).strip()
    if not token:
        print("No token provided.", file=sys.stderr)
        return 1

    if not args.no_verify:
        try:
            bot = verify_token(token)
        except Exception as exc:
            print(f"Token verification failed: {exc}", file=sys.stderr)
            return 1
        username = bot.get("username", "?")
        print(f"Verified bot: @{username} ({bot.get('first_name', '')})")

    set_secret("messaging.telegram.bot_token", token)
    enable_telegram(args.owner_id)

    print("Token stored in .secrets.env and Telegram enabled in config.json.")
    if args.owner_id:
        print(f"Owner pre-bound to Telegram user {args.owner_id}.")
    print("Start/restart the server, then send /start (or /setup) in Telegram.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
