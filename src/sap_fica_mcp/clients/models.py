"""Small configurable model profiles for bounded MCP planning calls."""

import os
from typing import Any

TEST_MODELS = {"openai": "gpt-6-luna", "anthropic": "claude-haiku-5-5"}


def model_config(provider_override: str | None = None) -> tuple[str, dict[str, Any]]:
    provider = provider_override or os.getenv("MCP_MODEL_PROVIDER", "openai")
    # An explicit provider switch selects its matching profile, not another provider's model.
    model = (None if provider_override else os.getenv("MCP_MODEL")) or TEST_MODELS.get(provider)
    if not model:
        raise ValueError("Set MCP_MODEL for this provider")
    limit = int(os.getenv("MCP_MODEL_MAX_TOKENS", "512"))
    if not 128 <= limit <= 2048:
        raise ValueError("Testing output limit must be between 128 and 2048 tokens")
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
