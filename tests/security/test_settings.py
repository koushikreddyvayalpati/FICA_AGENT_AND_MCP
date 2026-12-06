import pytest
from pydantic import ValidationError
from sap_fica_mcp.settings import Settings


@pytest.mark.parametrize(
    "values",
    [
        {"sap_live_enabled": True},
        {"sap_base_url": "http://sap.example"},
        {"sap_base_url": "https://user:pass@sap.example"},
        {"sap_base_url": "https://sap.example/admin"},
        {"allowed_hosts": ["*"]},
        {"allowed_origins": ["https://*.example"]},
        {"oauth_audience": "https://user:pass@fica.example/mcp"},
        {"profile": "production", "oauth_audience": "http://fica.example/mcp"},
    ],
)
def test_insecure_settings_rejected(values):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)
