"""
Verification for env-var token bootstrap.

A platform with `enabled: false` must auto-enable when its token is present in
the environment, and stay disabled when it is absent. No network calls are made.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import load_config
import backend.api as api


def main():
    os.environ["MESSAGING_TELEGRAM_BOT_TOKEN"] = "123456:FAKE_TOKEN_FOR_TEST"
    cfg = load_config()
    cfg.messaging.telegram["enabled"] = False
    api.initialize_messaging(cfg)
    assert "telegram" in api._messaging_platforms, api._messaging_platforms
    assert api._registry.is_running("telegram"), api._registry.snapshot()
    print("OK  auto-enable from env token")

    os.environ.pop("MESSAGING_TELEGRAM_BOT_TOKEN", None)
    cfg2 = load_config()
    cfg2.messaging.telegram["enabled"] = False
    api.initialize_messaging(cfg2)
    assert "telegram" not in api._messaging_platforms
    print("OK  stays disabled without token")

    print("\nALL TOKEN BOOTSTRAP CHECKS PASSED")


if __name__ == "__main__":
    main()
