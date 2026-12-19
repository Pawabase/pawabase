"""The providers an environment can connect, and what is known about each.

``style`` is how the gateway talks to it: ``openai`` providers (and anything that copies OpenAI's API) get the request passed through with
the model name swapped; ``anthropic`` is translated to and from Anthropic's Messages API. The model lists are suggestions for the
picker, not limits: a model is whatever name the provider accepts.
"""

from __future__ import annotations

from typing import Any

#: ``id -> description``. ``logo`` is the file Studio shows (see ``web/src/studio/components/provider-logos``).
PROVIDERS: dict[str, dict[str, Any]] = {
    "openai": {
        "label": "OpenAI",
        "style": "openai",
        "base_url": "https://api.openai.com/v1",
        "needs_base_url": False,
        "kinds": ["chat", "embedding"],
        "key_hint": "sk-…",
        "docs": "https://platform.openai.com/api-keys",
        "models": [
            {"upstream": "gpt-4o-mini", "kind": "chat"},
            {"upstream": "gpt-4o", "kind": "chat"},
            {"upstream": "gpt-4.1", "kind": "chat"},
            {"upstream": "text-embedding-3-small", "kind": "embedding", "dimensions": 1536},
            {"upstream": "text-embedding-3-large", "kind": "embedding", "dimensions": 3072},
        ],
    },
    "anthropic": {
        "label": "Anthropic",
        "style": "anthropic",
        "base_url": "https://api.anthropic.com",
        "needs_base_url": False,
        "kinds": ["chat"],
        "key_hint": "sk-ant-…",
        "docs": "https://console.anthropic.com/settings/keys",
        "models": [
            {"upstream": "claude-haiku-5-5", "kind": "chat"},
            {"upstream": "claude-sonnet-5-5", "kind": "chat"},
            {"upstream": "claude-opus-5-5", "kind": "chat"},
        ],
    },
    "gemini": {
        "label": "Google Gemini",
        "style": "openai",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "needs_base_url": False,
        "kinds": ["chat", "embedding"],
        "key_hint": "AIza…",
        "docs": "https://aistudio.google.com/apikey",
        "models": [
            {"upstream": "gemini-2.5-flash", "kind": "chat"},
            {"upstream": "gemini-2.5-pro", "kind": "chat"},
            {"upstream": "gemini-embedding-001", "kind": "embedding", "dimensions": 3072},
        ],
    },
    "mistral": {
        "label": "Mistral",
        "style": "openai",
        "base_url": "https://api.mistral.ai/v1",
        "needs_base_url": False,
        "kinds": ["chat", "embedding"],
        "key_hint": "",
        "docs": "https://console.mistral.ai/api-keys",
        "models": [
            {"upstream": "mistral-small-latest", "kind": "chat"},
            {"upstream": "mistral-large-latest", "kind": "chat"},
            {"upstream": "mistral-embed", "kind": "embedding", "dimensions": 1024},
        ],
    },
    "groq": {
        "label": "Groq",
        "style": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "needs_base_url": False,
        "kinds": ["chat"],
        "key_hint": "gsk_…",
        "docs": "https://console.groq.com/keys",
        "models": [
            {"upstream": "llama-3.3-70b-versatile", "kind": "chat"},
            {"upstream": "llama-3.1-8b-instant", "kind": "chat"},
        ],
    },
    "xai": {
        "label": "xAI",
        "style": "openai",
        "base_url": "https://api.x.ai/v1",
        "needs_base_url": False,
        "kinds": ["chat"],
        "key_hint": "xai-…",
        "docs": "https://console.x.ai",
        "models": [
            {"upstream": "grok-4.7", "kind": "chat"},
            {"upstream": "grok-4-1-fast-non-reasoning", "kind": "chat"},
        ],
        "about": "Grok models. An agent needs one to search X.",
    },
    "openai_compatible": {
        "label": "OpenAI-compatible",
        "style": "openai",
        "base_url": "",
        "needs_base_url": True,
        "kinds": ["chat", "embedding"],
        "key_hint": "Optional for a local server",
        "docs": "",
        "models": [],
        "short": "Ollama, vLLM, OpenRouter, Together…",
        "about": "Any server that speaks the OpenAI API: Ollama, vLLM, LM Studio, OpenRouter, Together, DeepSeek.",
    },
}

KINDS = ("chat", "embedding")


def provider_kinds() -> list[str]:
    return list(PROVIDERS)


def describe() -> list[dict[str, Any]]:
    """The catalog as the Studio picker shows it."""
    return [{"id": key, **value} for key, value in PROVIDERS.items()]


def base_url(kind: str, given: str = "") -> str:
    """Where to reach a provider: the address it was given, or its kind's own."""
    return (given or PROVIDERS[kind]["base_url"]).rstrip("/")
