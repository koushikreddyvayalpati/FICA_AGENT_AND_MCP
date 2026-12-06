import pytest
from sap_fica_mcp.clients.models import model_config


def test_profiles_are_bounded_and_switch_without_stale_model(monkeypatch):
    monkeypatch.setenv("MCP_MODEL", "custom-openai")
    monkeypatch.setenv("MCP_MODEL_PROVIDER", "openai")
    monkeypatch.delenv("MCP_MODEL_MAX_TOKENS", raising=False)
    name, options = model_config("anthropic")
    assert name == "claude-haiku-5-5"
    assert options == {"model_provider": "anthropic", "max_tokens": 512, "max_retries": 0}
    name, options = model_config("openai")
    assert name == "gpt-6-luna"
    assert options["reasoning_effort"] == "none"
    assert "temperature" not in options
    assert model_config()[0] == "custom-openai"


@pytest.mark.parametrize("limit", ["0", "127", "2049", "invalid"])
def test_bad_token_budget_fails_before_provider_call(monkeypatch, limit):
    monkeypatch.setenv("MCP_MODEL_MAX_TOKENS", limit)
    with pytest.raises(ValueError):
        model_config("openai")
