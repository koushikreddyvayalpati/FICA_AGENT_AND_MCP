"""Small configurable model profiles for bounded MCP planning calls."""

import os
from typing import Any

TEST_MODELS = {"openai": "gpt-6-luna", "anthropic": "claude-haiku-5-5"}


def model_config(
    provider_override: str | None = None, *, model_override: str | None = None
) -> tuple[str, dict[str, Any]]:
    configured_provider = os.getenv("MCP_MODEL_PROVIDER", "openai")
    provider = provider_override or configured_provider
    configured_model = os.getenv("MCP_MODEL") if provider_override is None else None
    if provider not in TEST_MODELS:
        raise ValueError("Model provider must be openai or anthropic")
    model = model_override or configured_model or TEST_MODELS.get(provider)
    if not model:
        raise ValueError("Set MCP_MODEL for this provider")
    limit = int(os.getenv("MCP_MODEL_MAX_TOKENS", "512"))
    if not 128 <= limit <= 2048:
        raise ValueError("Planner output limit must be between 128 and 2048 tokens")
    kwargs: dict[str, Any] = {
        "model_provider": provider,
        "max_tokens": limit,
        "max_retries": 0,
    }
    if provider == "openai":
        kwargs.update(use_responses_api=True)
        if model == TEST_MODELS["openai"]:
            kwargs.update(reasoning_effort="none")
    return model, kwargs
