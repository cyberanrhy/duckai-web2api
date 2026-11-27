"""Model catalog and name mapping between OpenAI-style ids and Duck.ai ids."""

from __future__ import annotations

# Snapshot of https://duck.ai/duckchat/v1/models (protocol v4).
# Refreshed live at runtime; this is only a fallback for /v1/models.
STATIC_MODELS = [
    {"id": "gpt-6-luna", "name": "GPT-6 Luna", "provider": "openai"},
    {"id": "gpt-5.6-terra", "name": "GPT-5.6 Terra", "provider": "openai"},
    {"id": "gpt-5.6-sol", "name": "GPT-5.6 Sol", "provider": "openai"},
    {"id": "gpt-5.4-mini", "name": "GPT-5.4 mini", "provider": "openai"},
    {"id": "claude-opus-5-5", "name": "Claude Opus 5.5", "provider": "anthropic"},
    {"id": "claude-sonnet-5-5", "name": "Claude Sonnet 5.5", "provider": "anthropic"},
    {"id": "claude-haiku-5-5", "name": "Claude Haiku 5.5", "provider": "anthropic"},
    {"id": "mistral-small-2603", "name": "Mistral Small 4", "provider": "mistral"},
    {"id": "tinfoil/gpt-oss-120b", "name": "gpt-oss 120B", "provider": "tinfoil"},
    {"id": "tinfoil/gemma4-31b", "name": "Gemma 4 31B", "provider": "tinfoil"},
]

# OpenAI-compatible aliases people actually paste into their clients.
ALIASES = {
    "gpt-4o-mini": "gpt-5.4-mini",
    "gpt-4o": "gpt-5.6-terra",
    "gpt-4.1": "gpt-5.6-sol",
    "gpt-4.1-mini": "gpt-5.4-mini",
    "gpt-4": "gpt-5.6-sol",
    "gpt-3.5-turbo": "gpt-5.4-mini",
    "o1": "gpt-5.6-sol",
    "o3": "gpt-5.6-sol",
    "o3-mini": "gpt-5.4-mini",
    "o4-mini": "gpt-5.4-mini",
    "chatgpt": "gpt-6-luna",
    "claude-3-5-sonnet": "claude-sonnet-5-5",
    "claude-3-5-haiku": "claude-haiku-5-5",
    "claude-3-opus": "claude-opus-5-5",
    "claude-sonnet": "claude-sonnet-5-5",
    "claude-haiku": "claude-haiku-5-5",
    "claude-opus": "claude-opus-5-5",
    "mistral": "mistral-small-2603",
    "llama": "tinfoil/gpt-oss-120b",
    "gpt-oss": "tinfoil/gpt-oss-120b",
    "gemma": "tinfoil/gemma4-31b",
}

# Models that duck.ai does not expose for anonymous users in every region.
UNSUPPORTED_HINTS = {
    "o3-pro": "gpt-5.6-sol",
}


def resolve(model: str | None, known: set[str] | None = None, default: str = "gpt-6-luna") -> str:
    """Map an OpenAI-style model name onto a Duck.ai model id."""
    if not model:
        return default
    name = model.strip()
    if known and name in known:
        return name
    lowered = name.lower()
    if lowered in ALIASES:
        return ALIASES[lowered]
    if known:
        for candidate in known:
            if candidate.lower() == lowered:
                return candidate
            if candidate.lower().endswith("/" + lowered):
                return candidate
    if lowered in UNSUPPORTED_HINTS:
        return UNSUPPORTED_HINTS[lowered]
    return default
