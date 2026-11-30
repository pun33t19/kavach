"""All runtime settings, read from environment variables (see .env.example)."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="KAVACH_", extra="ignore")

    # Google Cloud / Vertex AI
    gcp_project: str = ""
    gcp_location: str = "global"
    live_model: str = "gemini-3.8-live"
    flash_model: str = "gemini-3.8-flash"

    # Services
    host: str = "0.0.0.0"  # noqa: S104 - container must listen on all interfaces
    port: int = 8080
    risk_port: int = 8081
    risk_agent_url: str = "http://localhost:8081"
    db_path: str = "data/kavach.db"

    # Secret used to sign staff sessions and confirmation tokens. Must be set outside demo mode.
    signing_key: str = Field(default="", repr=False)

    # Demo mode compresses timers and allows the reset/seed panel.
    demo_mode: bool = True

    # Twilio WhatsApp sandbox (ticket 08)
    twilio_account_sid: str = ""
    twilio_auth_token: str = Field(default="", repr=False)
    twilio_whatsapp_from: str = "whatsapp:+14155238886"


@lru_cache
def get_settings() -> Settings:
    return Settings()
