"""Central configuration — the only place env vars are read.

Per Dev Spec §15.1, every module reads settings from this class, never from `os.environ`.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LB_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Database
    database_url: PostgresDsn = Field(
        default="postgresql+psycopg://lb:lb@postgres:5432/lb",  # type: ignore[arg-type]
        description="Main Postgres DSN (psycopg3)",
    )
    secret_key: SecretStr = Field(
        default=SecretStr("change-me-use-openssl-rand-hex-32"),
        description="Session signing + token hashing",
    )

    # Operator identity (Dev Spec §15)
    operator_name: str = Field(default="", description="Shown on reports + email footer")
    operator_phone: str = Field(default="", description="E.164, shown on Visibility Report")
    operator_address: str = Field(default="", description="Required by CAN-SPAM")

    # HTTP Basic auth (Dev Spec §11 personal-use security).
    # If owner_pass is empty, auth is DISABLED (useful for local dev).
    owner_user: str = Field(default="owner")
    owner_pass: SecretStr = Field(default=SecretStr(""))

    # Politeness
    user_agent: str = Field(
        default="LeadBeastBot/0.1 (+contact@example.com)",
        description="UA on every outbound HTTP request",
    )
    daily_request_cap_per_host: int = Field(default=500)
    default_timeout_seconds: float = Field(default=30.0)

    # Cost guard (§11, §14)
    monthly_cap_cents: int = Field(default=3000, description="Global monthly spend cap")

    # LLM waterfall — Groq default, Ollama fallback, Gemini third
    model_client: Literal["groq", "ollama", "gemini"] = Field(default="groq")
    groq_api_key: SecretStr = Field(default=SecretStr(""))
    groq_model: str = Field(default="openai/gpt-oss-120b")
    ollama_url: str = Field(default="http://ollama:11434")
    ollama_model: str = Field(default="llama3.1:8b")
    gemini_api_key: SecretStr = Field(default=SecretStr(""))
    gemini_model: str = Field(default="gemini-flash-lite-latest")

    # Google Places (hybrid discovery fallback)
    google_places_api_key: SecretStr = Field(default=SecretStr(""))
    google_places_cost_per_call_cents: int = Field(
        default=3, description="Rounded Nearby Search cost in cents (~$0.032/call)"
    )

    # Overture Maps (primary discovery source per spec v1.4 §3)
    # Free bulk Parquet on S3 — queried in place by DuckDB, no download.
    overture_release: str = Field(
        default="2026-10-21.0",
        description="Overture Maps release (YYYY-MM-DD.N) used by OvertureSource.",
    )
    overture_s3_prefix: str = Field(
        default="",
        description="Override for Overture places S3 glob. Empty = compose from release.",
    )

    # Panic Alerts / notifications
    ntfy_url: str = Field(default="http://ntfy:80")
    ntfy_topic: str = Field(default="leadbeast-alerts")
    telegram_bot_token: SecretStr = Field(default=SecretStr(""))
    telegram_chat_id: str = Field(default="")

    # SMTP (email digest)
    smtp_host: str = Field(default="")
    smtp_port: int = Field(default=587)
    smtp_user: str = Field(default="")
    smtp_password: SecretStr = Field(default=SecretStr(""))
    smtp_from: str = Field(default="")

    # CRM (M10)
    espocrm_url: str = Field(default="http://espocrm:80")
    espocrm_api_key: SecretStr = Field(default=SecretStr(""))

    # Feature flags
    enable_paid_contact_finder: bool = Field(default=False)
    enable_aeo_check: bool = Field(default=False)
    enable_backlink_check: bool = Field(default=False)
    enable_gbp_apis: bool = Field(default=False, description="S45/S46, post-sale only")

    # Environment
    environment: Literal["dev", "test", "prod"] = Field(default="dev")
    log_level: Literal["debug", "info", "warning", "error"] = Field(default="info")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached singleton. Use this everywhere; tests can override via `get_settings.cache_clear()`."""
    return Settings()
