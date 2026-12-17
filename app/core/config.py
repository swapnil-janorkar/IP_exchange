"""
Application settings, loaded once from environment variables / .env.

Every module (auth, patents, search, ...) imports `settings` from here
instead of reading os.environ directly — keeps config in one place and
makes it trivial to override in tests.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- App ---
    environment: str = "development"
    debug: bool = True

    # --- Database ---
    database_url: str

    # --- Auth (Phase 2) ---
    jwt_secret_key: str = "dev-only-placeholder-change-before-auth-phase"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    cookie_secure: bool = False  # True in production (HTTPS only)

    # --- Security & Rate Limiting ---
    rate_limit_enabled: bool = True
    rate_limit_auth_per_minute: int = 15
    rate_limit_search_per_minute: int = 60
    rate_limit_ai_per_minute: int = 20
    default_share_link_minutes: int = 15
    max_share_link_minutes: int = 1440

    # Notifications. Leaving the host unset enables inbox-only delivery.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from: str = "IP Exchange <noreply@example.com>"
    smtp_starttls: bool = True
    frontend_url: str = "http://localhost:3000"

    # --- AI providers (Phase 5) ---
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None


@lru_cache
def get_settings() -> Settings:
    """Cached so we parse the environment only once per process."""
    return Settings()


settings = get_settings()
