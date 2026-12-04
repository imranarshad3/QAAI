"""Configuration, read from the process environment only.

This module NEVER writes, creates, or reads a `.env` file. Every setting has a
working local default, so Verity QA runs with no configuration at all. Variable
names are documented in `docs/CONFIGURATION_REFERENCE.md`.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Provider env var names. The value is read lazily and never persisted or logged.
PROVIDER_KEY_ENV = {
    "gemini": "GEMINI_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
    "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}


class Settings(BaseSettings):
    # `env_file` is deliberately unset: we do not read or create .env files.
    model_config = SettingsConfigDict(env_prefix="VERITY_", extra="ignore")

    app_env: str = "local"
    log_level: str = "INFO"
    host: str = "127.0.0.1"
    port: int = 8000

    # Data lives outside source control (see .gitignore).
    data_dir: Path = Path(os.environ.get("VERITY_DATA_DIR", "./data")).expanduser()
    db_url: str = ""

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Shared secret for a hosted deployment. Empty (the default) means no gate,
    # which is correct for localhost and wrong for anything with a public URL.
    api_token: str = ""

    max_upload_bytes: int = 20 * 1024 * 1024
    artifact_retention_days: int = 90

    # Browser runner defaults (overridable per environment/run).
    browser_engine: str = "chromium"
    browser_headless: bool = True
    nav_timeout_ms: int = 30_000
    action_timeout_ms: int = 10_000
    max_pages: int = 25
    max_depth: int = 3
    run_timeout_s: int = 900

    # Visual regression default. A signal for review, not proof of a defect.
    visual_diff_threshold: float = 0.1

    ai_timeout_s: int = 90
    ai_max_retries: int = 2

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def resolved_db_url(self) -> str:
        if self.db_url:
            return self.db_url
        return f"sqlite:///{(self.data_dir / 'verity.sqlite3').resolve()}"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def provider_key(self, provider: str) -> str | None:
        """Read a provider key from the environment. Never cached, never logged."""
        env_name = PROVIDER_KEY_ENV.get(provider)
        if not env_name:
            return None
        value = os.environ.get(env_name) or None
        return value

    @property
    def psi_api_key(self) -> str | None:
        """PageSpeed Insights API key. Env only, never persisted or logged.
        None means SEO sync runs the self-crawl checks without PageSpeed."""
        return os.environ.get("PSI_API_KEY") or None

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.artifacts_dir, self.uploads_dir):
            d.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s


settings = get_settings()
