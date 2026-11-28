"""
Verification for the in-chat onboarding flow (personality → provider → key → model).

Runs the full state machine against an in-memory secret store so no real keys
or config writes are involved.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import load_config
from backend.db import init_db
from backend.exceptions import SecretNotFoundError


async def main():
    import backend.api as api
    import backend.secrets as sec
    import backend.onboarding as ob
    import backend.persona as persona_mod

    store = {}

    def fake_get(ref):
        if ref and ref in store:
            return store[ref]
        raise SecretNotFoundError(ref or "missing")

    def fake_set(ref, value):
        store[ref] = value

    sec.get_secret = fake_get
    sec.set_secret = fake_set
    api.get_secret = fake_get
    api.set_secret = fake_set
    api._persist_state = lambda: None
    persona_mod.save_persona_config = lambda *a, **k: None

    await init_db()
    config = load_config()
    api.initialize_memory(config)
    api.initialize_router(config)

    r = await ob.start("u", "c")
    assert r["state"] == "persona" and "Personality" in r["content"], r

    r = await ob.maybe_handle_onboarding("2", "u", "c")
    assert r["state"] == "provider", r

    r = await ob.maybe_handle_onboarding("openai", "u", "c")
    assert r["state"] == "api_key", r

    r = await ob.maybe_handle_onboarding("sk-test-1234567890", "u", "c")
    assert r["state"] == "model" and r.get("delete_source") is True, r
    assert store.get("provider.openai.api_key") == "sk-test-1234567890", store

    r = await ob.maybe_handle_onboarding("1", "u", "c")
    assert r["state"] == "confirm", r

    r = await ob.maybe_handle_onboarding("yes", "u", "c")
    assert r["ok"] is True and r["provider"] == "openai", r
    assert api.get_providers_info()["current_provider"] == "openai"
    assert persona_mod.get_persona_manager().get_active_name() == "developer"
    assert not ob.is_active("u", "c")
    print("OK  persona -> provider -> key -> model -> apply")

    r = await ob.start("u2", "c2")
    r = await ob.maybe_handle_onboarding("/custom", "u2", "c2")
    assert r["state"] == "custom_persona", r
    r = await ob.maybe_handle_onboarding("Be terse and precise.", "u2", "c2")
    assert r["state"] == "provider", r
    r = await ob.maybe_handle_onboarding("ollama", "u2", "c2")
    assert r["state"] == "model", r
    r = await ob.maybe_handle_onboarding("llama3.2", "u2", "c2")
    assert r["state"] == "confirm", r
    r = await ob.maybe_handle_onboarding("yes", "u2", "c2")
    assert r["ok"] is True and r["provider"] == "ollama", r
    assert "Be terse and precise." in persona_mod.get_active_persona_text()
    print("OK  custom persona + keyless Ollama")

    await ob.start("u3", "c3")
    r = await ob.maybe_handle_onboarding("/cancel", "u3", "c3")
    assert r.get("cancelled") is True and not ob.is_active("u3", "c3"), r
    print("OK  /cancel aborts the flow")

    # Owner gate: an existing owner + required setup code blocks strangers.
    import backend.owner as owner_mod

    original = (
        owner_mod.get_owner_id,
        owner_mod.get_setup_code,
        owner_mod.setup_allowed,
        owner_mod.save_owner_id,
        owner_mod.claim,
    )
    try:
        owner_mod.get_owner_id = lambda: "999"
        owner_mod.get_setup_code = lambda: "letmein"
        owner_mod.setup_allowed = lambda uid: uid == "999"
        owner_mod.save_owner_id = lambda uid: None
        owner_mod.claim = (
            lambda uid, code="": (True, "ok")
            if code == "letmein"
            else (False, "bad")
        )

        r = await ob.maybe_handle_onboarding("/setup", "u4", "c4")
        assert r["ok"] is False and "owner" in r["content"].lower(), r
        r = await ob.maybe_handle_onboarding("/claim wrong", "u4", "c4")
        assert r["ok"] is False, r
        r = await ob.maybe_handle_onboarding("/claim letmein", "u4", "c4")
        assert r["ok"] is True, r
        print("OK  owner gate + /claim")

        # Trust-on-first-use: no owner and no code -> /setup claims the caller.
        claimed = {}
        owner_mod.get_owner_id = lambda: None
        owner_mod.get_setup_code = lambda: None
        owner_mod.setup_allowed = lambda uid: False
        owner_mod.save_owner_id = lambda uid: claimed.setdefault("id", uid)
        r = await ob.maybe_handle_onboarding("/setup", "u5", "c5")
        assert r["ok"] is True and r["state"] == "persona", r
        assert claimed.get("id") == "u5", claimed
        ob.reset("u5", "c5")
        print("OK  trust-on-first-use ownership")
    finally:
        (
            owner_mod.get_owner_id,
            owner_mod.get_setup_code,
            owner_mod.setup_allowed,
            owner_mod.save_owner_id,
            owner_mod.claim,
        ) = original

    print("\nALL ONBOARDING CHECKS PASSED")


if __name__ == "__main__":
    asyncio.run(main())
