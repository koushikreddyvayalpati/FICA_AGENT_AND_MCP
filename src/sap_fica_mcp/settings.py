from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="forbid")
    profile: Literal["mock", "local", "production"] = "mock"
    sap_live_enabled: bool = False
    sap_business_partner_enabled: bool = False
    sap_base_url: str = "https://sap.example.invalid"
    sap_read_service_roots: dict[str, str] = Field(default_factory=dict)
    sap_client: str = Field(default="100", pattern=r"^\d{3}$")
    sap_client_cert_path: str | None = None
    sap_client_key_path: str | None = None
    sap_ca_bundle_path: str | None = None
    oauth_issuer: str = "https://identity.example.invalid"
    oauth_audience: str = "http://localhost:8000/mcp"
    oauth_jwks_url: str = "https://identity.example.invalid/jwks"
    entitlement_file: str | None = None
    allowed_hosts: list[str] = ["localhost", "127.0.0.1"]
    allowed_origins: list[str] = ["http://localhost:8000"]
    sap_concurrency: int = Field(default=4, ge=1, le=32)
    max_response_bytes: int = Field(default=2_000_000, ge=1024, le=10_000_000)
    max_collection_bytes: int = Field(default=8_000_000, ge=1024, le=50_000_000)
    agent_concurrency: int = Field(default=12, ge=1, le=64)
    agent_user_concurrency: int = Field(default=2, ge=1, le=8)
    max_pages: int = Field(default=20, ge=1, le=100)
    max_items: int = Field(default=10000, ge=1, le=100000)
    sap_collection_timeout: float = Field(default=45, gt=0, le=120)
    user_reads_per_minute: int = Field(default=30, ge=1, le=10000)
    request_timeout: float = Field(default=20, gt=0, le=120)
    requests_per_minute: int = Field(default=120, ge=1, le=10000)

    @model_validator(mode="after")
    def secure(self) -> "Settings":
        import re

        from sap_fica_mcp.sap.read_specs import FILES

        for service, root in self.sap_read_service_roots.items():
            if service not in FILES or not re.fullmatch(
                r"/sap/opu/odata4/[a-z0-9_]+/[a-z0-9_]+/srvd_a2x/[a-z0-9_]+/[a-z0-9_]+/[0-9]{4}/",
                root,
            ):
                raise ValueError("Published read service roots must be same-host OData V4 paths")
        if not self.allowed_hosts or any(
            any(c in host for c in "*/@ ") for host in self.allowed_hosts
        ):
            raise ValueError("Explicit hostnames required")
        audience = urlsplit(self.oauth_audience)
        if (
            not audience.hostname
            or audience.username
            or audience.password
            or audience.query
            or audience.fragment
            or audience.scheme not in ("http", "https")
        ):
            raise ValueError("Invalid resource audience")
        for origin in self.allowed_origins:
            parsed = urlsplit(origin)
            if (
                not parsed.hostname
                or "*" in origin
                or parsed.username
                or parsed.query
                or parsed.fragment
                or parsed.path not in ("", "/")
                or parsed.scheme not in ("http", "https")
                or (self.profile == "production" and parsed.scheme != "https")
            ):
                raise ValueError("Explicit secure origins required")
        for url in [self.sap_base_url, self.oauth_issuer, self.oauth_jwks_url]:
            p = urlsplit(url)
            if (
                p.scheme != "https"
                or not p.hostname
                or p.username
                or p.password
                or p.query
                or p.fragment
            ):
                raise ValueError("Trusted endpoints must be HTTPS URLs without credentials/query")
        if urlsplit(self.sap_base_url).path not in ("", "/"):
            raise ValueError("SAP base URL must be an origin")
        if self.profile == "production" and not self.oauth_audience.startswith("https://"):
            raise ValueError("Production resource audience must use HTTPS")
        if self.profile == "local" and (
            audience.scheme != "http"
            or audience.hostname not in ("localhost", "127.0.0.1")
            or audience.port != 8000
            or audience.path != "/mcp"
            or any(host not in ("localhost", "127.0.0.1") for host in self.allowed_hosts)
            or any(
                urlsplit(origin).hostname not in ("localhost", "127.0.0.1")
                for origin in self.allowed_origins
            )
        ):
            raise ValueError("Local live mode requires a loopback MCP endpoint and origins")
        if (
            self.sap_live_enabled
            and self.profile == "production"
            and (
                not self.entitlement_file
                or any(
                    (urlsplit(value).hostname or "").endswith(".invalid")
                    for value in (self.sap_base_url, self.oauth_issuer, self.oauth_jwks_url)
                )
            )
        ):
            raise ValueError("Live production requires an entitlement file and explicit endpoints")
        if self.sap_live_enabled and (
            self.profile not in ("production", "local")
            or not all(
                [self.sap_client_cert_path, self.sap_client_key_path, self.sap_ca_bundle_path]
            )
        ):
            raise ValueError(
                "Live SAP requires production or loopback local profile and mTLS material"
            )
        return self
