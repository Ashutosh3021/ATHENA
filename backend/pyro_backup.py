"""
Encrypted remote backup of ATHENA secrets and config to a Pyronites project DB.

Design
------
* The Pyronites API key (``PYRONITES_KEY``) and the project id only ever live in
  environment variables. Every table call is scoped to that project id, so the
  client can never touch another project's data.
* Secret values are **encrypted** with ``ENCRYPTION_KEY`` (Fernet) so they can
  be restored after a redeploy. A keyed HMAC fingerprint is stored alongside the
  ciphertext purely for integrity checks — never for recovery.
* ``ENCRYPTION_KEY``, ``PYRONITES_KEY`` and ``BACKUP_TOKEN`` are explicitly
  excluded from what gets pushed. The root of trust never leaves the host.
* Losing ``ENCRYPTION_KEY`` makes the remote rows unrecoverable by design. Keep
  it in the Render dashboard (it survives redeploys) and back it up offline.

This module is synchronous (the Pyronites client is HTTP/httpx based). Async
callers should run it via ``asyncio.to_thread``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.constants import CONFIG_PATH, ENV_PATH, SECRETS_PATH
from backend.logger import get_errors_logger

logger = get_errors_logger(__name__)

# Local/dev convenience: populate PYRONITES_* + ENCRYPTION_KEY from .env when
# they are not already in the process environment (Render dashboard wins).
try:
    from dotenv import load_dotenv

    if ENV_PATH.exists():
        load_dotenv(dotenv_path=ENV_PATH, override=False)
except Exception:
    pass

SECRETS_TABLE = "athena_secrets"
CONFIG_TABLE = "athena_config"
BACKUP_VERSION = 1
_PAGE_SIZE = 200  # Pyronites rejects limit > 200

# Never pushed to the remote store, even though they live in the environment.
_NEVER_BACKUP = {
    "ENCRYPTION_KEY",
    "ATHENA_ENCRYPTION_KEY",
    "PYRONITES_URL",
    "PYRONITES_KEY",
    "PYRONITES_API_KEY",
    "PYRONITES_PROJECT_ID",
    "BACKUP_TOKEN",
}

_SECRET_COLUMNS: List[Dict[str, str]] = [
    {"name": "id", "type": "TEXT"},
    {"name": "secret_key", "type": "TEXT"},
    {"name": "secret_ref", "type": "TEXT"},
    {"name": "ciphertext", "type": "TEXT"},
    {"name": "fingerprint", "type": "TEXT"},
    {"name": "version", "type": "INTEGER"},
    {"name": "updated_epoch", "type": "REAL"},
]

_CONFIG_COLUMNS: List[Dict[str, str]] = [
    {"name": "id", "type": "TEXT"},
    {"name": "config_key", "type": "TEXT"},
    {"name": "ciphertext", "type": "TEXT"},
    {"name": "fingerprint", "type": "TEXT"},
    {"name": "version", "type": "INTEGER"},
    {"name": "updated_epoch", "type": "REAL"},
]

_client: Any = None
_client_lock = threading.Lock()
_tables_ready = False
_last_error: Optional[str] = None


class PyroBackupUnavailable(RuntimeError):
    """Raised when remote backup is not configured or cannot be reached."""


# ── Configuration ────────────────────────────────────────────────────────────

def _setting(name: str) -> Optional[str]:
    value = os.getenv(name)
    return value if value else None


def encryption_configured() -> bool:
    return bool(_setting("ENCRYPTION_KEY") or _setting("ATHENA_ENCRYPTION_KEY"))


def is_configured() -> bool:
    return bool(
        _setting("PYRONITES_URL")
        and _setting("PYRONITES_KEY")
        and _setting("PYRONITES_PROJECT_ID")
        and encryption_configured()
    )


def autosync_enabled() -> bool:
    return (_setting("PYRO_AUTOSYNC") or "false").lower() in {"1", "true", "yes", "on"}


def _require_configured() -> None:
    if not is_configured():
        missing = [
            name
            for name in ("PYRONITES_URL", "PYRONITES_KEY", "PYRONITES_PROJECT_ID")
            if not _setting(name)
        ]
        if not encryption_configured():
            missing.append("ENCRYPTION_KEY")
        raise PyroBackupUnavailable(
            "Remote backup is not configured; missing: " + ", ".join(missing)
        )


# ── Crypto ───────────────────────────────────────────────────────────────────

def _master_secret() -> str:
    value = _setting("ENCRYPTION_KEY") or _setting("ATHENA_ENCRYPTION_KEY")
    if not value:
        raise PyroBackupUnavailable("ENCRYPTION_KEY is not set")
    return value


def _fernet():
    from cryptography.fernet import Fernet

    raw = _master_secret()
    try:
        return Fernet(raw.encode("utf-8"))
    except Exception:
        # Accept an arbitrary passphrase: derive a stable 32-byte key from it.
        digest = hashlib.sha256(raw.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))


def _fingerprint_key() -> bytes:
    return hashlib.sha256(
        b"athena-fingerprint:" + _master_secret().encode("utf-8")
    ).digest()


def fingerprint(plaintext: str) -> str:
    return hmac.new(
        _fingerprint_key(), plaintext.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def encrypt_value(plaintext: str) -> Tuple[str, str]:
    token = _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")
    return token, fingerprint(plaintext)


def decrypt_value(token: str, expected_fingerprint: Optional[str]) -> str:
    plaintext = _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    if expected_fingerprint:
        actual = fingerprint(plaintext)
        if not hmac.compare_digest(actual, expected_fingerprint):
            raise ValueError("fingerprint mismatch (data corrupted or wrong key)")
    return plaintext


# ── Client / tables ──────────────────────────────────────────────────────────

def get_client():
    global _client
    with _client_lock:
        if _client is None:
            from pyronites import create_client

            _client = create_client(
                url=_setting("PYRONITES_URL"),
                key=_setting("PYRONITES_KEY"),
                project_id=_setting("PYRONITES_PROJECT_ID"),
                timeout=20.0,
            )
        return _client


def _table_names(client) -> set:
    try:
        rows = client.tables()
    except Exception:
        return set()
    names = set()
    for row in rows or []:
        if isinstance(row, str):
            names.add(row)
        elif isinstance(row, dict):
            name = row.get("name") or row.get("table") or row.get("table_name")
            if name:
                names.add(str(name))
    return names


def ensure_tables(force: bool = False) -> bool:
    """Create the backup tables if they are missing. Requires an admin-scoped key."""
    global _tables_ready, _last_error
    if _tables_ready and not force:
        return True

    client = get_client()
    existing = _table_names(client)
    plan = []
    if SECRETS_TABLE not in existing:
        plan.append((SECRETS_TABLE, _SECRET_COLUMNS))
    if CONFIG_TABLE not in existing:
        plan.append((CONFIG_TABLE, _CONFIG_COLUMNS))

    for table, columns in plan:
        try:
            client.create_table(table, columns, primary_key="id")
            logger.info(f"Created remote backup table {table}")
        except Exception as exc:  # ApiError on existing table / missing scope
            message = str(exc).lower()
            if "exist" in message:
                continue
            _last_error = str(exc)
            if "403" in message or "scope" in message or "forbidden" in message:
                raise PyroBackupUnavailable(
                    "Pyronites key cannot create tables. Generate a key with the "
                    "'admin' scope for this project (dashboard → API keys) and "
                    "update PYRONITES_KEY."
                ) from exc
            raise

    _tables_ready = True
    return True


# ── Upsert helpers ───────────────────────────────────────────────────────────

def _fetch_rows(client, table: str, eq_column: Optional[str] = None, eq_value: Any = None) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    offset = 0
    while True:
        query = client.table(table).select()
        if eq_column is not None:
            query = query.eq(eq_column, eq_value)
        page = query.limit(_PAGE_SIZE).offset(offset).execute() or []
        rows.extend(page)
        if len(page) < _PAGE_SIZE:
            break
        offset += _PAGE_SIZE
    return rows


def _upsert(client, table: str, key_column: str, key_value: str, data: Dict[str, Any]) -> bool:
    rows = client.table(table).select().eq(key_column, key_value).limit(1).execute()
    if rows:
        row_id = rows[0].get("id")
        if row_id is not None:
            client.table(table).update(data).eq("id", row_id)
            return False
    client.table(table).insert({key_column: key_value, **data})
    return True


def push_secret(secret_key: str, value: str, secret_ref: Optional[str] = None) -> bool:
    """Encrypt and store one secret. Returns True if a new row was created."""
    _require_configured()
    ensure_tables()
    client = get_client()
    ciphertext, fp = encrypt_value(value)
    data = {
        "secret_ref": secret_ref or "",
        "ciphertext": ciphertext,
        "fingerprint": fp,
        "version": BACKUP_VERSION,
        "updated_epoch": time.time(),
    }
    created = _upsert(client, SECRETS_TABLE, "secret_key", secret_key, data)
    logger.info(f"Remote backup {'created' if created else 'updated'}: {secret_key}")
    return created


def _collect_secrets() -> Dict[str, str]:
    from dotenv import dotenv_values

    collected: Dict[str, str] = {}
    if SECRETS_PATH.exists():
        try:
            for key, value in dotenv_values(SECRETS_PATH).items():
                if key and value:
                    collected[key] = value
        except Exception as exc:
            logger.warning(f"Could not read local secrets store: {exc}")

    for key, value in os.environ.items():
        if not value or key in collected or key in _NEVER_BACKUP:
            continue
        if key.startswith(("PROVIDER_", "MESSAGING_")):
            collected[key] = value

    return {k: v for k, v in collected.items() if k not in _NEVER_BACKUP and v}


def push_config() -> bool:
    _require_configured()
    ensure_tables()
    if not CONFIG_PATH.exists():
        return False
    payload = CONFIG_PATH.read_text(encoding="utf-8")
    ciphertext, fp = encrypt_value(payload)
    data = {
        "ciphertext": ciphertext,
        "fingerprint": fp,
        "version": BACKUP_VERSION,
        "updated_epoch": time.time(),
    }
    _upsert(get_client(), CONFIG_TABLE, "config_key", "config.json", data)
    logger.info("Remote backup updated: config.json")
    return True


def push_all() -> Dict[str, Any]:
    """Encrypt and push every local secret plus config.json."""
    global _last_error
    result: Dict[str, Any] = {
        "configured": is_configured(),
        "pushed_secrets": 0,
        "pushed_config": False,
        "errors": [],
    }
    if not is_configured():
        result["skipped"] = "not_configured"
        return result

    try:
        ensure_tables()
    except Exception as exc:
        _last_error = str(exc)
        result["errors"].append(str(exc))
        return result

    for key, value in _collect_secrets().items():
        try:
            push_secret(key, value)
            result["pushed_secrets"] += 1
        except Exception as exc:
            _last_error = str(exc)
            result["errors"].append(f"{key}: {exc}")

    try:
        result["pushed_config"] = push_config()
    except Exception as exc:
        _last_error = str(exc)
        result["errors"].append(f"config.json: {exc}")

    return result


# ── Restore ──────────────────────────────────────────────────────────────────

def _local_secret_entries() -> Dict[str, str]:
    from dotenv import dotenv_values

    if not SECRETS_PATH.exists():
        return {}
    try:
        return {k: v for k, v in dotenv_values(SECRETS_PATH).items() if k and v is not None}
    except Exception:
        return {}


def _repo_seed_config() -> bool:
    """True when the data-dir config is an unmodified copy of the repo seed."""
    seed = Path(__file__).resolve().parent.parent / "config.json"
    if not CONFIG_PATH.exists() or not seed.exists():
        return False
    try:
        if CONFIG_PATH.resolve() == seed.resolve():
            return False
    except OSError:
        return False
    try:
        return CONFIG_PATH.read_bytes() == seed.read_bytes()
    except OSError:
        return False


def needs_restore() -> bool:
    return not _local_secret_entries() or not CONFIG_PATH.exists() or _repo_seed_config()


def _write_secrets(entries: Dict[str, str]) -> None:
    lines = [f"{k}={v}\n" for k, v in entries.items()]
    SECRETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SECRETS_PATH.with_suffix(".env.tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.writelines(lines)
    tmp.replace(SECRETS_PATH)


def _reload_local_secrets() -> None:
    try:
        from backend.secrets import reload_secrets

        reload_secrets()
    except Exception as exc:
        logger.warning(f"Could not reload secrets after restore: {exc}")


def restore(force: bool = False) -> Dict[str, Any]:
    """Fetch remote rows and apply them locally."""
    global _last_error
    _require_configured()
    client = get_client()
    result: Dict[str, Any] = {
        "restored_secrets": [],
        "restored_config": False,
        "errors": [],
    }

    remote_tables = _table_names(client)

    local_entries = _local_secret_entries()
    changed = False
    if SECRETS_TABLE in remote_tables:
        try:
            rows = _fetch_rows(client, SECRETS_TABLE)
        except Exception as exc:
            rows = []
            _last_error = str(exc)
            result["errors"].append(f"read secrets: {exc}")
        for row in rows or []:
            key = row.get("secret_key")
            token = row.get("ciphertext")
            fp = row.get("fingerprint")
            if not key or not token:
                continue
            if not force and key in local_entries:
                continue
            try:
                local_entries[key] = decrypt_value(token, fp)
                result["restored_secrets"].append(key)
                changed = True
            except Exception as exc:
                _last_error = str(exc)
                result["errors"].append(f"{key}: {exc}")

    if changed:
        _write_secrets(local_entries)
        _reload_local_secrets()

    remote_config = None
    if CONFIG_TABLE in remote_tables:
        try:
            rows = _fetch_rows(client, CONFIG_TABLE, "config_key", "config.json")
            remote_config = rows[0] if rows else None
        except Exception as exc:
            _last_error = str(exc)
            result["errors"].append(f"read config: {exc}")

    if remote_config and (force or not CONFIG_PATH.exists() or _repo_seed_config()):
        try:
            payload = decrypt_value(
                remote_config.get("ciphertext"), remote_config.get("fingerprint")
            )
            json.loads(payload)  # validate before writing
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = CONFIG_PATH.with_suffix(".json.tmp")
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(CONFIG_PATH)
            result["restored_config"] = True
        except Exception as exc:
            _last_error = str(exc)
            result["errors"].append(f"config: {exc}")

    return result


def restore_if_missing() -> Dict[str, Any]:
    """Startup hook: restore only when local state is absent or still the seed."""
    if not is_configured():
        return {"skipped": "not_configured"}
    if not needs_restore():
        return {"skipped": "local_state_present"}
    try:
        return restore(force=False)
    except Exception as exc:
        global _last_error
        _last_error = str(exc)
        logger.warning(f"Remote restore failed: {exc}")
        return {"skipped": "error", "error": str(exc)}


# ── Autosync + status ────────────────────────────────────────────────────────

def schedule_push(secret_key: str, value: str, secret_ref: Optional[str] = None) -> None:
    """Best-effort write-through after set_secret(), when PYRO_AUTOSYNC is on."""
    if not autosync_enabled() or not is_configured():
        return

    def _worker() -> None:
        try:
            push_secret(secret_key, value, secret_ref)
        except Exception as exc:
            logger.warning(f"Remote autosync failed for {secret_key}: {exc}")

    threading.Thread(target=_worker, daemon=True).start()


def probe() -> Dict[str, Any]:
    """Insert a fake row, read it back, delete it. Never stores a real secret."""
    _require_configured()
    ensure_tables()
    client = get_client()
    marker = f"__probe_{int(time.time() * 1000)}"
    inserted = client.table(SECRETS_TABLE).insert(
        {
            "secret_key": marker,
            "secret_ref": "probe",
            "ciphertext": "probe-not-a-secret",
            "fingerprint": "0" * 64,
            "version": BACKUP_VERSION,
            "updated_epoch": time.time(),
        }
    )
    row_id = inserted.get("id") if isinstance(inserted, dict) else None
    rows = client.table(SECRETS_TABLE).select().eq("secret_key", marker).limit(1).execute()
    read_back = bool(rows)
    if row_id is None and rows:
        row_id = rows[0].get("id")
    if row_id is not None:
        client.table(SECRETS_TABLE).delete().eq("id", row_id)
    remaining = client.table(SECRETS_TABLE).select().eq("secret_key", marker).limit(1).execute()
    return {
        "inserted": row_id is not None,
        "read_back": read_back,
        "deleted": not bool(remaining),
    }


def status(with_counts: bool = False) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "configured": is_configured(),
        "encryption_configured": encryption_configured(),
        "autosync": autosync_enabled(),
        "url": _setting("PYRONITES_URL"),
        "project_id": _setting("PYRONITES_PROJECT_ID"),
        "tables_ready": _tables_ready,
        "last_error": _last_error,
    }
    if not with_counts or not is_configured():
        return info
    try:
        client = get_client()
        names = _table_names(client)
        info["tables"] = sorted(names)
        info["tables_ready"] = SECRETS_TABLE in names and CONFIG_TABLE in names
        for table in (SECRETS_TABLE, CONFIG_TABLE):
            if table in names:
                info[f"{table}_rows"] = len(_fetch_rows(client, table))
    except Exception as exc:
        info["error"] = str(exc)
    return info
