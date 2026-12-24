"""Service configuration read from environment variables (and an optional .env file)."""

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["critical", "error", "warning", "info", "debug"]
LLMProviderName = Literal["gemini", "fake"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True,
    )

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: LogLevel = "info"

    # LLM client (app/llm). "fake" needs no key and makes no paid calls.
    llm_provider: LLMProviderName = "fake"
    gemini_api_key: SecretStr | None = None
    llm_model: str = "gemini-3.5-flash-lite"
    llm_timeout_s: float = Field(default=30, gt=0)
    llm_max_retries: int = Field(default=3, ge=0, le=3)
    # Seconds one evaluation may spend waiting for the provider's rate limit in total. Keep it well
    # below AIP_TIMEOUT_SECONDS of Admin-Backend (180), which gives up on the whole evaluation.
    llm_rate_limit_wait_s: float = Field(default=100, ge=0)

    # Precheck (app/agents/precheck): rounds in which the LLM may call company tools.
    precheck_max_tool_rounds: int = Field(default=3, ge=0, le=3)

    # Company settings come from Admin-Backend (SCRUM-96). Both are needed for an evaluation.
    admin_service_url: str | None = None
    service_token: SecretStr | None = None

    # Company admins type the addresses of their catalog API. One inside our own network is refused,
    # except these "host:port" values, separated by commas. OTA_* names stay accepted for existing env files.
    tool_private_hosts: str = Field(
        default="",
        validation_alias=AliasChoices("tool_private_hosts", "TOOL_PRIVATE_HOSTS", "OTA_PRIVATE_HOSTS"),
    )
    # Seconds one request to a company tool address may take. A timeout ends the evaluation.
    tool_timeout_s: float = Field(
        default=10,
        gt=0,
        validation_alias=AliasChoices("tool_timeout_s", "TOOL_TIMEOUT_S", "OTA_TIMEOUT_S"),
    )

    @field_validator("log_level", "llm_provider", mode="before")
    @classmethod
    def _lowercase(cls, value: object) -> object:
        return value.lower() if isinstance(value, str) else value

    @field_validator("gemini_api_key", "admin_service_url", "service_token", mode="before")
    @classmethod
    def _empty_key_is_unset(cls, value: object) -> object:
        # .env.example ships "GEMINI_API_KEY=", which must mean "no key", not an empty key.
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def allowed_private_hosts(self) -> frozenset[str]:
        return frozenset(item.strip().lower() for item in self.tool_private_hosts.split(",") if item.strip())

    @model_validator(mode="after")
    def _gemini_needs_a_key(self) -> "Settings":
        if self.llm_provider == "gemini" and self.gemini_api_key is None:
            raise ValueError("LLM_PROVIDER=gemini requires GEMINI_API_KEY to be set")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
