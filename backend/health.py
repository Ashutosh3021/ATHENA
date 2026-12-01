
"""
Health checks and monitoring for ATHENA backend.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List
from datetime import datetime

from backend.logger import get_errors_logger

logger = get_errors_logger(__name__)


class HealthStatus(Enum):
    """Health status enum."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


@dataclass
class HealthCheckResult:
    """Result of a health check."""
    name: str
    status: HealthStatus
    message: str
    details: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=lambda: datetime.now().timestamp())


@dataclass
class HealthCheck:
    """Represents a health check."""
    name: str
    check_func: Callable[[], HealthCheckResult]
    critical: bool = False


class HealthChecker:
    """Manager for health checks."""

    def __init__(self):
        self._checks = []

    def register_check(self, name, check_func, critical=False):
        """
        Register a health check.

        Args:
            name: Name of the health check
            check_func: Function that returns HealthCheckResult
            critical: Whether this check is critical to overall health
        """
        self._checks.append(HealthCheck(
            name=name,
            check_func=check_func,
            critical=critical
        ))

    def run_all_checks(self):
        """
        Run all registered health checks.

        Returns:
            Dictionary with overall health status and individual check results
        """
        results = []
        overall_status = HealthStatus.HEALTHY

        for check in self._checks:
            try:
                result = check.check_func()
                results.append(result)

                if result.status == HealthStatus.UNHEALTHY:
                    if check.critical:
                        overall_status = HealthStatus.UNHEALTHY
                    elif overall_status == HealthStatus.HEALTHY:
                        overall_status = HealthStatus.DEGRADED
                elif result.status == HealthStatus.DEGRADED:
                    if overall_status == HealthStatus.HEALTHY:
                        overall_status = HealthStatus.DEGRADED

            except Exception as e:
                logger.error(f"Health check {check.name} failed: {e}", exc_info=True)
                result = HealthCheckResult(
                    name=check.name,
                    status=HealthStatus.UNHEALTHY,
                    message=f"Check failed: {str(e)}"
                )
                results.append(result)
                if check.critical:
                    overall_status = HealthStatus.UNHEALTHY

        return {
            "status": overall_status.value,
            "timestamp": datetime.now().isoformat(),
            "checks": [
                {
                    "name": r.name,
                    "status": r.status.value,
                    "message": r.message,
                    "details": r.details,
                    "timestamp": datetime.fromtimestamp(r.timestamp).isoformat()
                }
                for r in results
            ]
        }


# Global health checker
_health_checker = HealthChecker()


def get_health_checker():
    """Get the global health checker."""
    return _health_checker


def database_health_check():
    """Health check for the database."""
    from backend.db import DB_PATH
    from backend.constants import BASE_DIR
    
    details = {"backend": "sqlite", "base_dir": str(BASE_DIR)}
    
    if not DB_PATH.exists():
        return HealthCheckResult(
            name="database",
            status=HealthStatus.UNHEALTHY,
            message="Database file does not exist",
            details=details,
        )
    
    try:
        import aiosqlite
        import asyncio
        
        async def _check():
            async with aiosqlite.connect(DB_PATH) as conn:
                await conn.execute("SELECT 1")
        
        asyncio.run(_check())
        details["path"] = str(DB_PATH)
        details["size_bytes"] = DB_PATH.stat().st_size
        return HealthCheckResult(
            name="database",
            status=HealthStatus.HEALTHY,
            message="Database is accessible",
            details=details,
        )
    except Exception as e:
        return HealthCheckResult(
            name="database",
            status=HealthStatus.UNHEALTHY,
            message=f"Database check failed: {e}",
            details=details,
        )


def config_health_check():
    """Health check for config.json persistence."""
    from backend.constants import CONFIG_PATH, BASE_DIR
    
    details = {"base_dir": str(BASE_DIR)}
    
    if not CONFIG_PATH.exists():
        return HealthCheckResult(
            name="config",
            status=HealthStatus.DEGRADED,
            message="config.json not found (first-time deploy or data loss)",
            details=details,
        )
    
    try:
        import json
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        details["path"] = str(CONFIG_PATH)
        details["version"] = data.get("version")
        details["providers_count"] = len(data.get("providers", {}))
        return HealthCheckResult(
            name="config",
            status=HealthStatus.HEALTHY,
            message="config.json is present and valid",
            details=details,
        )
    except Exception as e:
        return HealthCheckResult(
            name="config",
            status=HealthStatus.UNHEALTHY,
            message=f"config.json is corrupt: {e}",
            details=details,
        )


def secrets_health_check():
    """Health check for secrets store."""
    from backend.constants import SECRETS_PATH, BASE_DIR
    from backend.secrets import list_stored_secrets
    
    details = {"base_dir": str(BASE_DIR)}
    
    if not SECRETS_PATH.exists():
        return HealthCheckResult(
            name="secrets",
            status=HealthStatus.DEGRADED,
            message=".secrets.env not found (secrets will not survive restart)",
            details=details,
        )
    
    try:
        secrets = list_stored_secrets()
        details["path"] = str(SECRETS_PATH)
        details["stored_count"] = len(secrets)
        details["keys"] = secrets
        return HealthCheckResult(
            name="secrets",
            status=HealthStatus.HEALTHY,
            message=".secrets.env is present and readable",
            details=details,
        )
    except Exception as e:
        return HealthCheckResult(
            name="secrets",
            status=HealthStatus.UNHEALTHY,
            message=f".secrets.env read failed: {e}",
            details=details,
        )


def persistence_health_check():
    """Health check for data directory writability."""
    from backend.constants import BASE_DIR
    
    details = {"base_dir": str(BASE_DIR)}
    
    try:
        test_file = BASE_DIR / ".persistence_test"
        test_file.write_text("persistence_check", encoding="utf-8")
        test_file.unlink()
        details["writable"] = True
        return HealthCheckResult(
            name="persistence",
            status=HealthStatus.HEALTHY,
            message="Data directory is writable",
            details=details,
        )
    except Exception as e:
        details["writable"] = False
        details["error"] = str(e)
        return HealthCheckResult(
            name="persistence",
            status=HealthStatus.UNHEALTHY,
            message=f"Data directory not writable: {e}",
            details=details,
        )


# Register default health checks
get_health_checker().register_check("database", database_health_check, critical=True)
get_health_checker().register_check("config", config_health_check, critical=False)
get_health_checker().register_check("secrets", secrets_health_check, critical=False)
get_health_checker().register_check("persistence", persistence_health_check, critical=False)

