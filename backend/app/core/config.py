"""Application settings (specs/05 env table). Reads backend/.env via pydantic-settings."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Supabase
    supabase_url: str
    supabase_anon_key: str
    supabase_service_role_key: str

    # App
    frontend_url: str = "http://localhost:3000"
    app_secret: str = "dev-secret-change-me"
    demo_auto_confirm: bool = False
    mock_otp: bool = True
    sms_provider: str = "console"
    student_discount_percent: int = 10
    student_email_domains: str = ".edu.in,.ac.in,.edu"
    delivery_charge: float = 49
    free_delivery_threshold: float = 499
    cors_origins: str = "http://localhost:3000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def student_email_domain_list(self) -> list[str]:
        return [d.strip().lower() for d in self.student_email_domains.split(",") if d.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
