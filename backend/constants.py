"""
Constants for ATHENA backend.
"""

import os
from pathlib import Path
from typing import Optional

# Version
VERSION: int = 2


def env(name: str, default: Optional[str] = None) -> Optional[str]:
    """
    Read an ``ATHENA_<name>`` environment variable.

    Falls back to the legacy ``PRIMUS_<name>`` name so deployments created
    before the ATHENA rename keep working without changes.
    """
    for key in (f"ATHENA_{name}", f"PRIMUS_{name}"):
        value = os.getenv(key)
        if value is not None and value != "":
            return value
    return default

# Paths
# DATA_DIR can be overridden via environment variable so deployments on
# ephemeral filesystems (Render free tier, Vercel, containers without
# persistent disk) can redirect all data to a persistent location.
_DATA_DIR = os.getenv("DATA_DIR")
if _DATA_DIR:
    BASE_DIR: Path = Path(_DATA_DIR)
else:
    BASE_DIR: Path = Path(__file__).parent.parent

BACKEND_DIR: Path = BASE_DIR / "backend"
CONFIG_PATH: Path = BASE_DIR / "config.json"
ENV_PATH: Path = BASE_DIR / ".env"
SECRETS_PATH: Path = BASE_DIR / ".secrets.env"   # persistent secrets store (never commit)
LOG_DIR: Path = BASE_DIR / "logs"
UPLOAD_DIR: Path = BASE_DIR / "uploads"          # inbound attachments (Telegram, API)

# Log streams
LOG_STREAMS = [
    "ai_requests",
    "tool_calls",
    "errors",
    "jobs",
    "notifications",
    "metrics",
    "health",
    "diagnostics",
    "recovery",
]

# Default log file size (10MB)
DEFAULT_LOG_MAX_BYTES = 10 * 1024 * 1024

# Default log backup count (5)
DEFAULT_LOG_BACKUP_COUNT = 5
