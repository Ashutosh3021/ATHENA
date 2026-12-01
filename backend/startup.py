"""
Application startup sequence for ATHENA backend.

Core modules (database, memory, tools, jobs, desktop) must succeed or the
process exits with an error — they have no optional secrets.

Optional modules (router, messaging) catch SecretNotFoundError inside their
own initialize_* functions (see backend/api/__init__.py) and enter
WAITING_FOR_CONFIG state.  Startup therefore always completes successfully
even when no secrets have been stored yet (first-time user).
"""

import asyncio
import os
import shutil
from pathlib import Path

from backend.config import Config, load_config
from backend.api import (
    initialize_router,
    initialize_memory,
    initialize_tools,
    initialize_messaging,
    initialize_jobs,
    initialize_desktop,
    initialize_proactive,
    start_messaging,
    stop_messaging,
    start_jobs,
    stop_jobs,
    start_desktop,
    stop_desktop,
    start_proactive,
    stop_proactive,
)
from backend.db import init_db, DB_PATH
from backend.logger import get_errors_logger
from backend.diagnostics import get_diagnostics_manager
from backend.metrics import get_metrics_registry
from backend.health import get_health_checker
from backend.recovery import get_recovery_manager
from backend.exceptions import ConfigNotFoundError
from backend.constants import BASE_DIR, CONFIG_PATH, SECRETS_PATH, LOG_DIR

# Register optional job types at import time (safe — no I/O, just registry writes)
try:
    import importlib
    importlib.import_module("backend.git-learning")  # registers git_learning job
except Exception:
    pass  # git-learning is optional; don't break startup if it fails to import

logger = get_errors_logger(__name__)
_running = False


def _bootstrap_data_dir() -> None:
    """
    Ensure the persistent data directory exists and seed it with the repo's
    starter config on first boot.

    When ``DATA_DIR`` points at a mounted volume (e.g. /var/data on Render) the
    directory starts empty. Copying the repo's ``config.json`` gives the app a
    valid baseline; secrets and the database are created separately.
    """
    repo_root = Path(__file__).resolve().parent.parent
    try:
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning(f"Could not create data/log directories: {exc}")

    if CONFIG_PATH.exists():
        return
    seed = repo_root / "config.json"
    if CONFIG_PATH.resolve() != seed.resolve() and seed.exists():
        try:
            shutil.copy2(seed, CONFIG_PATH)
            logger.info(f"Seeded persistent data dir with starter config -> {CONFIG_PATH}")
        except OSError as exc:
            logger.warning(f"Could not seed config into data dir: {exc}")


async def startup_async() -> Config:
    """
    Full async startup sequence.

    Raises only for genuinely fatal errors (missing config file, corrupt DB,
    etc.).  Missing optional secrets do NOT raise — the affected module enters
    WAITING_FOR_CONFIG and startup continues.
    """
    global _running

    logger.info("Starting ATHENA backend…")

    diag = get_diagnostics_manager()
    diag.start_diagnostics()

    # ── Persistence bootstrap ────────────────────────────────────────────────
    _bootstrap_data_dir()

    # ── Remote backup restore (Pyronites) ────────────────────────────────────
    # On a fresh/ephemeral data dir, pull encrypted secrets + config back from
    # the project database before any subsystem reads them. Never fatal.
    try:
        from backend import pyro_backup

        if pyro_backup.is_configured():
            result = await asyncio.to_thread(pyro_backup.restore_if_missing)
            logger.info(f"Remote backup restore: {result}")
    except Exception as exc:
        logger.warning(f"Remote backup restore skipped: {exc}")

    # ── Config ────────────────────────────────────────────────────────────────
    # A missing config.json on a first-time deploy is non-fatal: we proceed
    # with no config so /setup or POST /api/config/apply can configure it.
    logger.info("Loading configuration…")
    config: Config | None = None
    try:
        config = load_config()
        diag.mark_config_loaded()
        logger.info(f"Configuration loaded | version={config.version}")
    except ConfigNotFoundError:
        logger.info(
            "config.json not found — server starting unconfigured. "
            "Run /setup from Telegram or POST /api/config/apply."
        )
    except Exception as exc:
        logger.error(f"Failed to load configuration: {exc}", exc_info=True)
        raise

    # ── Database ──────────────────────────────────────────────────────────────
    logger.info("Initialising database…")
    await init_db()
    diag.mark_db_initialized()

    # ── Persistence diagnostics ──────────────────────────────────────────────
    data_dir = os.getenv("DATA_DIR", str(BASE_DIR))
    logger.info(
        f"Persistence paths | data_dir={data_dir} | "
        f"config={CONFIG_PATH} | secrets={SECRETS_PATH} | db={DB_PATH}"
    )
    if not CONFIG_PATH.exists():
        logger.warning("config.json not found — first-time deploy or data missing")
    if not SECRETS_PATH.exists():
        logger.warning(".secrets.env not found — secrets set via /setup will not survive restart")
    if not DB_PATH.exists():
        logger.warning("athena.db not found — memory and skills will be empty")

    # ── Memory ────────────────────────────────────────────────────────────────
    logger.info("Initialising memory system…")
    initialize_memory(config)
    diag.mark_memory_initialized()

    # ── Tools ─────────────────────────────────────────────────────────────────
    if config is not None:
        logger.info("Initialising tool system…")
        initialize_tools(config)
        diag.mark_tools_initialized()

    # ── Jobs ──────────────────────────────────────────────────────────────────
    if config is not None:
        logger.info("Initialising job system…")
        initialize_jobs(config)
        diag.mark_jobs_initialized()

    # ── AI Router ─────────────────────────────────────────────────────────────
    # initialize_router catches SecretNotFoundError internally and sets
    # WAITING_FOR_CONFIG — it never raises for a missing secret.
    if config is not None:
        logger.info("Initialising AI router…")
        initialize_router(config)
        diag.mark_router_initialized()

    # ── Messaging ─────────────────────────────────────────────────────────────
    # Same contract: each platform silently degrades to WAITING_FOR_CONFIG
    # when its secret is absent.
    if config is not None:
        logger.info("Initialising messaging…")
        initialize_messaging(config)
        diag.mark_messaging_initialized()

    # ── Desktop ───────────────────────────────────────────────────────────────
    if config is not None:
        logger.info("Initialising desktop agent…")
        initialize_desktop(config)
        diag.mark_desktop_initialized()

    # ── Proactive engine (reminders + greetings) ──────────────────────────────
    if config is not None:
        logger.info("Initialising proactive engine…")
        initialize_proactive(config)

    _running = True
    logger.info("ATHENA backend startup complete.")
    return config


async def run_forever(config: Config) -> None:
    """Run forever after startup, handling signals."""
    global _running
    await start_messaging()
    await start_jobs()
    await start_desktop()
    await start_proactive()
    while _running:
        await asyncio.sleep(1)


def startup() -> Config:
    """Synchronous wrapper around startup_async."""
    return asyncio.run(startup_async())


async def shutdown_async() -> None:
    """Async shutdown sequence."""
    global _running
    logger.info("Shutting down ATHENA backend…")
    _running = False
    await stop_proactive()
    await stop_desktop()
    await stop_messaging()
    await stop_jobs()
    logger.info("ATHENA backend shutdown complete.")


def shutdown() -> None:
    """Synchronous wrapper around shutdown_async."""
    asyncio.run(shutdown_async())
