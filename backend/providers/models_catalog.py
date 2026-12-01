"""
Model catalog for every supported ATHENA provider.

Used for:
  * suggesting a user-selected model (the catalog is a curated starting
    point, not a hard allow-list — any valid model ID is accepted so users
    can target new or provider-specific models)
  * populating the per-provider model selector in /setup
  * providing sensible defaults per provider
  * rule-based auto routing (see backend/router/auto_router.py)

A model ID is accepted when it is non-empty and matches
``[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}`` — e.g. ``gpt-4o``,
``anthropic/claude-sonnet-4-5``, ``meta-llama/llama-3.3-70b-instruct:free``,
or ``qwen2.5:7b``.  Bad IDs surface as provider errors at request time.
"""

import re
from typing import Dict, List

_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,127}$")

# Known model IDs per provider.  These are real, currently-served model IDs.
MODEL_CATALOG: Dict[str, List[str]] = {
    "openrouter": [
        "anthropic/claude-sonnet-4-5",
        "anthropic/claude-opus-4-5",
        "openai/gpt-4o",
        "openai/gpt-4o-mini",
        "google/gemini-2.5-flash",
        "google/gemini-2.5-pro",
        "deepseek/deepseek-r1",
        "moonshotai/kimi-k2",
        "meta-llama/llama-3.3-70b-instruct",
        "qwen/qwen-2.5-72b-instruct",
    ],
    "openai": [
        "gpt-4o",
        "gpt-4o-mini",
        "o3",
        "o4-mini",
        "gpt-4.1",
        "gpt-4.1-mini",
    ],
    "gemini": [
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-2.0-flash",
        "gemini-1.5-pro",
    ],
    "anthropic": [
        "claude-opus-4-5",
        "claude-sonnet-4-5",
        "claude-3-5-sonnet",
        "claude-3-5-haiku",
    ],
    "moonshot": [
        "kimi-k2",
        "moonshot-v1-8k",
        "moonshot-v1-32k",
    ],
    "glm": [
        "glm-4",
        "glm-4-flash",
        "glm-4-plus",
    ],
    "groq": [
        "llama-3.3-70b-versatile",
        "gemma2-9b-it",
        "llama-3.1-8b-instant",
        "moonshotai/kimi-k2-instruct",
    ],
    # Ollama runs locally — the set of available models is whatever the user
    # has pulled.  We therefore cannot enumerate them; is_model_available()
    # treats Ollama as "any model allowed" (the user is responsible for having
    # it installed locally).  The list is empty so the UI shows a free-text box.
    "ollama": [],
}

# Sensible default model per provider (used when a provider has no stored
# default_model yet, and as the first auto-routing candidate).
DEFAULT_MODEL_BY_PROVIDER: Dict[str, str] = {
    "openrouter": "anthropic/claude-sonnet-4-5",
    "openai": "gpt-4o",
    "gemini": "gemini-2.5-flash",
    "anthropic": "claude-sonnet-4-5",
    "moonshot": "kimi-k2",
    "glm": "glm-4",
    "groq": "llama-3.3-70b-versatile",
    "ollama": "llama3.2",
}


def get_model_catalog(provider: str) -> List[str]:
    """Return the suggested model list for a provider (empty for Ollama)."""
    return list(MODEL_CATALOG.get(provider, []))


def get_default_model(provider: str) -> str:
    """Return the sensible default model for a provider."""
    return DEFAULT_MODEL_BY_PROVIDER.get(provider, "")


def is_valid_model_id(model: str) -> bool:
    """True when `model` looks like a usable provider model identifier."""
    return bool(_MODEL_ID_RE.match((model or "").strip()))


def is_known_model(provider: str, model: str) -> bool:
    """True when `model` appears in the curated catalog for `provider`."""
    return (model or "").strip() in MODEL_CATALOG.get(provider, [])


def is_model_available(provider: str, model: str) -> bool:
    """
    Return True if `model` may be used with `provider`.

    The catalog is a set of suggestions, not a hard allow-list: any
    syntactically valid model ID is accepted so a user can select a model the
    catalog does not know about yet.  Provider-side validation still happens
    on the first request, and failures are reported clearly.
    """
    model = (model or "").strip()
    if not model:
        return False
    return is_valid_model_id(model)
