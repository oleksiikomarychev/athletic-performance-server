import os
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration settings for accounts-service."""

    ACCOUNTS_DATABASE_URL: str = os.getenv(
        "ACCOUNTS_DATABASE_URL",
        os.getenv("DATABASE_URL", "sqlite+aiosqlite:///:memory:"),
    )
    ACCOUNTS_GRPC_PORT: int = int(os.getenv("ACCOUNTS_GRPC_PORT", "50055"))
    STRIPE_SECRET_KEY: str | None = os.getenv("STRIPE_SECRET_KEY")
    STRIPE_CONNECT_RETURN_URL: str | None = os.getenv("STRIPE_CONNECT_RETURN_URL")
    STRIPE_CONNECT_REFRESH_URL: str | None = os.getenv("STRIPE_CONNECT_REFRESH_URL")
    PLANS_SERVICE_URL: str | None = os.getenv("PLANS_SERVICE_URL")
    INTERNAL_GATEWAY_SECRET: str = os.getenv("INTERNAL_GATEWAY_SECRET", "")
    PUBLIC_APP_BASE_URL: str = os.getenv("PUBLIC_APP_BASE_URL", "https://workoutapp.fit")

    # Platform IAP subscriptions & Freemium quotas
    FREE_MAX_ACTIVE_ATHLETES: int = int(os.getenv("FREE_MAX_ACTIVE_ATHLETES", "3"))
    FREE_AI_CHAT_MESSAGES_PER_MONTH: int = int(os.getenv("FREE_AI_CHAT_MESSAGES_PER_MONTH", "10"))
    FREE_AI_PLAN_GENERATIONS_PER_MONTH: int = int(os.getenv("FREE_AI_PLAN_GENERATIONS_PER_MONTH", "1"))
    FREE_AI_MASS_EDITS_PER_MONTH: int = int(os.getenv("FREE_AI_MASS_EDITS_PER_MONTH", "3"))
    FREE_AI_AVATARS_PER_MONTH: int = int(os.getenv("FREE_AI_AVATARS_PER_MONTH", "1"))

    PAID_AI_FAIR_USE_CHAT_PER_MONTH: int = int(os.getenv("PAID_AI_FAIR_USE_CHAT_PER_MONTH", "1000"))
    PAID_AI_FAIR_USE_PLANS_PER_MONTH: int = int(os.getenv("PAID_AI_FAIR_USE_PLANS_PER_MONTH", "50"))
    PAID_AI_FAIR_USE_MASS_EDITS_PER_MONTH: int = int(os.getenv("PAID_AI_FAIR_USE_MASS_EDITS_PER_MONTH", "200"))
    PAID_AI_FAIR_USE_AVATARS_PER_MONTH: int = int(os.getenv("PAID_AI_FAIR_USE_AVATARS_PER_MONTH", "100"))

    REVENUECAT_WEBHOOK_AUTH_SECRET: str = os.getenv("REVENUECAT_WEBHOOK_AUTH_SECRET", "")
    REVENUECAT_SECRET_API_KEY: str = os.getenv("REVENUECAT_SECRET_API_KEY", "")
    REVENUECAT_API_BASE_URL: str = os.getenv("REVENUECAT_API_BASE_URL", "https://api.revenuecat.com/v1")
    REVENUECAT_COACH_PRO_ENTITLEMENT: str = os.getenv("REVENUECAT_COACH_PRO_ENTITLEMENT", "coach_pro")
    REVENUECAT_AI_SUBSCRIBE_ENTITLEMENT: str = os.getenv("REVENUECAT_AI_SUBSCRIBE_ENTITLEMENT", "ai_subscribe")

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    """Get cached application settings instance."""
    return Settings()


settings = get_settings()
