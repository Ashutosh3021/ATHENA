"""
In-chat onboarding for ATHENA.

This module owns the conversational setup flow so a user can configure
ATHENA from Telegram (or any interface that reaches the single runtime)
instead of a separate web UI:

    personality -> provider -> API key -> model -> confirm -> apply

Design notes
------------
* It is interface-agnostic: ``maybe_handle_onboarding`` is called from
  ``backend.api.handle_message``, so Telegram and REST behave identically.
* Sessions are keyed by ``(user_id, conversation_id)`` and kept in memory.
  They are intentionally not persisted: an interrupted setup simply restarts
  with ``/setup``.
* API keys are stored the moment they arrive (never held for later) and the
  source message is flagged for deletion (``delete_source``) so the Telegram
  adapter can remove it from chat history.
* Config / persona writes go through ``backend.api`` so all invariants
  (atomic config writes, router re-initialisation) stay in one place.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from backend import owner as owner_mod
from backend.exceptions import ConfigInvalidError
from backend.logger import get_errors_logger, register_secret
from backend.persona import PERSONA_DISPLAY_NAMES, PERSONA_PRESETS
from backend.providers import PROVIDER_REGISTRY
from backend.providers.models_catalog import get_model_catalog, is_valid_model_id

logger = get_errors_logger(__name__)


PROVIDER_ORDER: List[str] = [
    "openrouter",
    "openai",
    "anthropic",
    "gemini",
    "groq",
    "moonshot",
    "glm",
    "ollama",
]

PROVIDER_DISPLAY: Dict[str, str] = {
    "openrouter": "OpenRouter (many models)",
    "openai": "OpenAI (GPT)",
    "anthropic": "Anthropic (Claude)",
    "gemini": "Google Gemini",
    "groq": "Groq (fast inference)",
    "moonshot": "Moonshot / Kimi",
    "glm": "Z.AI / GLM",
    "ollama": "Ollama (local, no key)",
}

SETUP_TRIGGERS = {"/setup", "/start"}
CANCEL_TOKENS = {"/cancel", "cancel"}

_sessions: Dict[Tuple[str, str], Dict[str, object]] = {}


def _key(user_id: str, conversation_id: str) -> Tuple[str, str]:
    return (user_id or "default", conversation_id or "default")


def is_active(user_id: str, conversation_id: str) -> bool:
    return _key(user_id, conversation_id) in _sessions


def reset(user_id: str, conversation_id: str) -> None:
    _sessions.pop(_key(user_id, conversation_id), None)


def _provider_names() -> List[str]:
    return [n for n in PROVIDER_ORDER if n in PROVIDER_REGISTRY]


def _persona_names() -> List[str]:
    return list(PERSONA_PRESETS.keys())


def _persona_label(name: str) -> str:
    return PERSONA_DISPLAY_NAMES.get(name, name.replace("-", " ").title())


def _numbered(names: List[str], label) -> str:
    return "\n".join(f"{i}. {label(n)}" for i, n in enumerate(names, 1))


def _resolve_choice(text: str, names: List[str]) -> Optional[str]:
    t = (text or "").strip()
    if not t:
        return None
    if t.isdigit():
        idx = int(t)
        if 1 <= idx <= len(names):
            return names[idx - 1]
        return None
    low = t.lower()
    for n in names:
        if low == n.lower():
            return n
    for n in names:
        if low == _persona_label(n).lower():
            return n
    return None


def _is_configured() -> bool:
    try:
        from backend.api import get_providers_info

        info = get_providers_info()
        return any(p.get("configured") for p in info.get("providers", []))
    except Exception:
        return False


def _help_text() -> str:
    return (
        "ATHENA is ready.\n\n"
        "Send a message to chat, or use:\n"
        "  /setup     reconfigure provider, model, and personality\n"
        "  /persona   change personality\n"
        "  /provider  change provider\n"
        "  /model     change model\n"
        "  /auto      toggle automatic provider routing"
    )


def _not_owner_text() -> str:
    if owner_mod.get_setup_code():
        return (
            "Only the ATHENA owner can reconfigure it.\n\n"
            "If you are the owner, claim it first:\n"
            "  /claim <code>\n\n"
            "Everyone can still chat normally."
        )
    return (
        "ATHENA already has an owner, so shared settings are locked.\n\n"
        "Everyone can still chat normally. Ask the owner to reconfigure, or "
        "set ATHENA_ALLOW_ALL_SETUP=true on the server to allow all users."
    )


def _persona_prompt() -> str:
    names = _persona_names()
    return (
        "ATHENA SETUP (1/4) - Personality\n\n"
        "Choose the assistant's personality:\n\n"
        f"{_numbered(names, _persona_label)}\n\n"
        "Reply with a number or the name.\n"
        "Shapeshifter needs a JSON/JSONL chat log: choose it here, then send "
        "/shapeshift <path> (or attach the file with caption /shapeshift).\n"
        "Type /custom to write your own, or /cancel to abort."
    )


def _provider_prompt() -> str:
    names = _provider_names()
    configured = set()
    try:
        from backend.api import get_providers_info

        info = get_providers_info()
        configured = {p["name"] for p in info.get("providers", []) if p.get("configured")}
    except Exception:
        configured = set()

    lines = []
    for i, name in enumerate(names, 1):
        suffix = "  [configured]" if name in configured else ""
        lines.append(f"{i}. {PROVIDER_DISPLAY.get(name, name)}{suffix}")

    return (
        "ATHENA SETUP (2/4) - Provider\n\n"
        "Choose your AI provider:\n\n"
        f"{chr(10).join(lines)}\n\n"
        "Reply with a number or the name, or /cancel to abort."
    )


def _api_key_prompt(provider: str) -> str:
    env_key = f"PROVIDER_{provider.upper()}_API_KEY"
    return (
        "ATHENA SETUP (3/4) - API key\n\n"
        f"Send your {PROVIDER_DISPLAY.get(provider, provider)} API key.\n\n"
        "Security: I will delete your message from this chat as soon as the "
        "key is stored. Telegram still processes messages on its servers, so "
        f"use a key you can rotate. You can also set {env_key} on the server "
        "and reply /skip.\n\n"
        "/cancel to abort."
    )


def _model_prompt(provider: str) -> str:
    models = get_model_catalog(provider)
    if provider == "ollama" or not models:
        return (
            "ATHENA SETUP (4/4) - Model\n\n"
            "Send the exact Ollama model name you have pulled "
            "(run `ollama list` to see them). Example: llama3.2\n\n"
            "/cancel to abort."
        )
    return (
        "ATHENA SETUP (4/4) - Model\n\n"
        f"Choose a model for {PROVIDER_DISPLAY.get(provider, provider)}:\n\n"
        f"{_numbered(models, lambda m: m)}\n\n"
        "Reply with a number, or send any valid model ID (custom IDs are "
        "allowed), or /cancel to abort."
    )


def _summary(sess: Dict[str, object]) -> str:
    persona = str(sess.get("persona") or "default")
    if persona == "custom":
        preview = str(sess.get("custom_persona") or "").strip()
        persona_line = f"custom: {preview[:80]}{'...' if len(preview) > 80 else ''}"
    else:
        persona_line = _persona_label(persona)
    provider = str(sess.get("provider") or "")
    return (
        "Ready to apply:\n\n"
        f"Personality: {persona_line}\n"
        f"Provider:    {PROVIDER_DISPLAY.get(provider, provider)}\n"
        f"Model:       {sess.get('model')}\n"
        "API key:     stored\n\n"
        "Reply 'yes' to apply, or /cancel to abort."
    )


def _go_to_provider(user_id: str, conversation_id: str) -> Dict[str, object]:
    sess = _sessions[_key(user_id, conversation_id)]
    sess["state"] = "provider"
    return {"command": "setup", "ok": True, "state": "provider", "content": _provider_prompt()}


def _go_to_model(user_id: str, conversation_id: str) -> Dict[str, object]:
    sess = _sessions[_key(user_id, conversation_id)]
    provider = str(sess.get("provider") or "")
    sess["state"] = "model"
    return {
        "command": "setup",
        "ok": True,
        "state": "model",
        "content": _model_prompt(provider),
    }


async def start(user_id: str, conversation_id: str) -> Dict[str, object]:
    try:
        from backend.api import _skill_maker_sessions

        _skill_maker_sessions.pop(_key(user_id, conversation_id), None)
    except Exception:
        pass

    _sessions[_key(user_id, conversation_id)] = {
        "state": "persona",
        "persona": None,
        "custom_persona": None,
        "provider": None,
        "model": None,
    }
    logger.info(f"[SETUP] started | user_id={user_id} | conversation_id={conversation_id}")
    return {
        "command": "setup",
        "ok": True,
        "state": "persona",
        "content": _persona_prompt(),
    }


async def _apply(user_id: str, conversation_id: str) -> Dict[str, object]:
    sess = _sessions.get(_key(user_id, conversation_id))
    if sess is None:
        return {"command": "setup", "ok": False, "content": "No setup in progress."}

    provider = str(sess.get("provider") or "")
    model = str(sess.get("model") or "")
    persona = str(sess.get("persona") or "default")

    try:
        from backend.api import apply_provider_setup

        apply_provider_setup(provider, model)
    except Exception as exc:
        logger.warning(f"[SETUP] apply failed | provider={provider} | error={exc}")
        return {
            "command": "setup",
            "ok": False,
            "error": str(exc),
            "content": f"Setup failed: {exc}\n\nReply /setup to try again.",
        }

    try:
        from backend.persona import get_persona_manager

        mgr = get_persona_manager()
        if persona == "custom":
            mgr.set_custom(str(sess.get("custom_persona") or ""))
        else:
            mgr.set_active(persona)
    except Exception as exc:
        logger.warning(f"[SETUP] persona apply failed | persona={persona} | error={exc}")

    reset(user_id, conversation_id)
    logger.info(
        f"[SETUP] applied | user_id={user_id} | provider={provider} | "
        f"model={model} | persona={persona}"
    )

    content = (
        "Setup complete.\n\n"
        f"Provider:    {PROVIDER_DISPLAY.get(provider, provider)}\n"
        f"Model:       {model}\n"
        f"Personality: {_persona_label(persona) if persona != 'custom' else 'custom'}\n\n"
        "Send a message to start chatting, or /setup to reconfigure."
    )
    if persona == "shapeshifter":
        content = (
            "Setup complete.\n\n"
            f"Provider:    {PROVIDER_DISPLAY.get(provider, provider)}\n"
            f"Model:       {model}\n"
            "Personality: Shapeshifter (no profile loaded yet)\n\n"
            "Send a JSON/JSONL chat log to learn the voice:\n"
            "  /shapeshift <path-to-log>\n"
            "Or attach the file in Telegram with the caption /shapeshift.\n"
            "Until then, replies will stay in a neutral voice."
        )

    return {
        "command": "setup",
        "ok": True,
        "setup_complete": True,
        "provider": provider,
        "model": model,
        "persona": persona,
        "content": content,
    }


async def step(text: str, user_id: str, conversation_id: str) -> Dict[str, object]:
    key = _key(user_id, conversation_id)
    sess = _sessions.get(key)
    if sess is None:
        return {"command": "setup", "ok": False, "content": "No setup in progress."}

    t = (text or "").strip()
    state = str(sess.get("state") or "")

    if t.lower() in CANCEL_TOKENS:
        reset(user_id, conversation_id)
        return {"command": "setup", "ok": True, "cancelled": True, "content": "Setup cancelled."}

    if state == "persona":
        if t.lower() in ("/custom", "custom"):
            sess["state"] = "custom_persona"
            return {
                "command": "setup",
                "ok": True,
                "state": "custom_persona",
                "content": "Send the personality instructions you want ATHENA to follow.",
            }
        choice = _resolve_choice(t, _persona_names())
        if choice is None:
            return {
                "command": "setup",
                "ok": False,
                "state": "persona",
                "content": "I did not recognise that. Reply with a number or name.\n\n" + _persona_prompt(),
            }
        sess["persona"] = choice
        return _go_to_provider(user_id, conversation_id)

    if state == "custom_persona":
        if not t:
            return {
                "command": "setup",
                "ok": False,
                "state": "custom_persona",
                "content": "Personality text cannot be empty. Send it again, or /cancel.",
            }
        sess["persona"] = "custom"
        sess["custom_persona"] = t
        return _go_to_provider(user_id, conversation_id)

    if state == "provider":
        choice = _resolve_choice(t, _provider_names())
        if choice is None:
            return {
                "command": "setup",
                "ok": False,
                "state": "provider",
                "content": "I did not recognise that provider.\n\n" + _provider_prompt(),
            }
        sess["provider"] = choice

        if choice == "ollama":
            return _go_to_model(user_id, conversation_id)

        try:
            from backend.api import get_provider_secret_ref
            from backend.secrets import get_secret

            ref = get_provider_secret_ref(choice)
            if ref:
                try:
                    get_secret(ref)
                    return _go_to_model(user_id, conversation_id)
                except Exception:
                    pass
        except Exception:
            pass

        sess["state"] = "api_key"
        return {
            "command": "setup",
            "ok": True,
            "state": "api_key",
            "content": _api_key_prompt(choice),
        }

    if state == "api_key":
        if t.lower() == "/skip":
            try:
                from backend.api import get_provider_secret_ref
                from backend.secrets import get_secret

                ref = get_provider_secret_ref(str(sess.get("provider") or ""))
                if ref:
                    get_secret(ref)
                    return _go_to_model(user_id, conversation_id)
            except Exception:
                pass
            return {
                "command": "setup",
                "ok": False,
                "state": "api_key",
                "content": "No key is stored yet. Send the API key, or /cancel.",
            }

        if len(t) < 8 or any(ch.isspace() for ch in t):
            return {
                "command": "setup",
                "ok": False,
                "state": "api_key",
                "content": "That does not look like a valid API key. Send the key again, or /cancel.",
            }

        provider = str(sess.get("provider") or "")
        try:
            from backend.api import get_provider_secret_ref
            from backend.secrets import set_secret

            ref = get_provider_secret_ref(provider) or f"provider.{provider}.api_key"
            set_secret(ref, t)
            register_secret(t)
        except Exception as exc:
            logger.warning(f"[SETUP] failed to store key | provider={provider} | error={exc}")
            return {
                "command": "setup",
                "ok": False,
                "state": "api_key",
                "content": f"Could not store the key: {exc}\n\nTry again or /cancel.",
            }

        sess["key_stored"] = True
        sess["state"] = "model"
        return {
            "command": "setup",
            "ok": True,
            "state": "model",
            "delete_source": True,
            "content": "Key stored and message scheduled for deletion.\n\n" + _model_prompt(provider),
        }

    if state == "model":
        provider = str(sess.get("provider") or "")
        models = get_model_catalog(provider)
        if provider == "ollama" or not models:
            model = t
        else:
            choice = _resolve_choice(t, models)
            if choice:
                model = choice
            elif t.isdigit():
                model = ""  # out-of-range index, not a model id
            else:
                model = t if is_valid_model_id(t) else ""
        if not model:
            return {
                "command": "setup",
                "ok": False,
                "state": "model",
                "content": (
                    "That does not look like a valid model id.\n"
                    "Use letters, digits, and . _ : / @ + - "
                    "(up to 128 characters).\n\n"
                    + _model_prompt(provider)
                ),
            }
        sess["model"] = model
        sess["state"] = "confirm"
        return {
            "command": "setup",
            "ok": True,
            "state": "confirm",
            "content": _summary(sess),
        }

    if state == "confirm":
        if t.lower() in ("yes", "y", "apply", "confirm"):
            return await _apply(user_id, conversation_id)
        if t.lower() in ("no", "n"):
            reset(user_id, conversation_id)
            return {"command": "setup", "ok": True, "cancelled": True, "content": "Setup cancelled."}
        return {
            "command": "setup",
            "ok": False,
            "state": "confirm",
            "content": "Reply 'yes' to apply or /cancel to abort.",
        }

    reset(user_id, conversation_id)
    return {
        "command": "setup",
        "ok": False,
        "content": "Setup session was reset. Send /setup to start again.",
    }


async def maybe_handle_onboarding(
    text: str, user_id: str, conversation_id: str
) -> Optional[Dict[str, object]]:
    t = (text or "").strip()
    low = t.lower()
    key = _key(user_id, conversation_id)

    if low == "/claim" or low.startswith("/claim "):
        code = t[len("/claim"):].strip()
        ok, message = owner_mod.claim(user_id, code)
        return {"command": "claim", "ok": ok, "content": message}

    if low == "/setup":
        allowed, _ = owner_mod.ensure_setup_allowed(user_id)
        if not allowed:
            return {"command": "setup", "ok": False, "content": _not_owner_text()}
        return await start(user_id, conversation_id)

    if low == "/start":
        if _is_configured():
            return {"command": "setup", "ok": True, "content": _help_text()}
        allowed, _ = owner_mod.ensure_setup_allowed(user_id)
        if not allowed:
            return {"command": "setup", "ok": False, "content": _not_owner_text()}
        return await start(user_id, conversation_id)

    if key in _sessions:
        if t.startswith("/") and low not in ("/cancel", "/custom", "/skip"):
            reset(user_id, conversation_id)
            return None
        return await step(t, user_id, conversation_id)

    return None


__all__ = [
    "is_active",
    "reset",
    "start",
    "step",
    "maybe_handle_onboarding",
]
