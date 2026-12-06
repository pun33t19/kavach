"""All runtime settings, read from environment variables (see .env.example)."""

import os
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="KAVACH_", extra="ignore")

    # Google Cloud / Vertex AI
    gcp_project: str = ""
    gcp_location: str = "global"
    live_model: str = "gemini-3.8-live"
    # The Live model is regional (not on "global"); Mumbai is closest to customers.
    live_location: str = "asia-south1"
    flash_model: str = "gemini-3.8-flash"

    # Services
    host: str = "0.0.0.0"  # noqa: S104 - container must listen on all interfaces
    port: int = 8080
    risk_port: int = 8081
    risk_agent_url: str = "http://localhost:8081"
    # Risk level rule (ticket 04): high at or above this score or with any critical signal.
    risk_high_threshold: float = Field(default=0.7, ge=0, le=1)
    risk_medium_threshold: float = Field(default=0.4, ge=0, le=1)
    # Gemini thinking tokens for the Risk Specialist; 0 = off (much faster). -1 = model default.
    risk_thinking_budget: int = 0

    # Voice check (ticket 05): a verified-low clear above this amount (rupees) needs one staff
    # acknowledgement; how long clear_check waits for a fresh assessment before escalating.
    clear_ack_threshold: int = 5_00_000
    check_decision_seconds: float = Field(default=15, ge=1, le=60)
    db_path: str = "data/kavach.db"

    # Secret used to sign staff sessions and confirmation tokens. Must be set outside demo mode.
    signing_key: str = Field(default="", repr=False)

    # Staff sign-in (ticket 03). One shared password for the seeded demo staff; empty = sign-in off.
    demo_staff_password: str = Field(default="", repr=False)
    session_hours: int = Field(default=8, ge=1, le=24)
    confirmation_token_seconds: int = Field(default=120, ge=10, le=600)
    # Send the session cookie only over HTTPS. Turn on behind HTTPS (Cloud Run, ticket 02b).
    cookie_secure: bool = False

    # Web Push (ticket 05b). Raw P-256 private key, base64url. Empty = push notifications off.
    # Generate with:
    #   uv run python -c "from kavach.push import generate_private_key as g; print(g())"
    vapid_private_key: str = Field(default="", repr=False)

    # Demo mode compresses timers and allows the reset/seed panel.
    demo_mode: bool = True

    # Shown to the customer on the pause screen: the official number the bank will call from.
    callback_number_display: str = "1600-XXX-XXXX"

    # Risk rule thresholds (whole rupees). See kavach.bank.rules.
    rule_fd_closure_min: int = 2_00_000
    rule_new_payee_window_hours: int = 24
    rule_new_payee_amount_min: int = 50_000
    rule_senior_age: int = 60
    rule_senior_multiple_of_usual: int = 3
    # UPI patterns (ticket #8): see bank/rules.py for what each one means.
    rule_upi_max_size_min: int = 90_000
    rule_upi_max_size_window_hours: int = 48
    rule_upi_max_size_count: int = 3
    rule_upi_new_ids_window_hours: int = 24
    rule_upi_new_ids_count: int = 2
    rule_fd_to_upi_window_hours: int = 72
    rule_fd_to_upi_amount_min: int = 20_000
    rule_upi_burst_window_minutes: int = 10
    rule_upi_burst_count: int = 3
    rule_upi_burst_total_min: int = 10_000
    # Model Armor (ticket #11): empty template = screening off (local development and tests).
    armor_template: str = ""  # template id, or its full resource name
    armor_location: str = "asia-south1"
    armor_timeout_seconds: float = 4.0
    rule_repeat_window_days: int = 7
    rule_repeat_amount_min: int = 10_000
    rule_repeat_new_payee_hours: int = 24
    rule_payee_case_window_days: int = 30

    # Twilio WhatsApp sandbox (ticket 08). Without a SID and token, alerts go to the demo outbox.
    twilio_account_sid: str = ""
    twilio_auth_token: str = Field(default="", repr=False)
    twilio_whatsapp_from: str = ""  # e.g. "whatsapp:+14155238886"; empty = no Twilio WhatsApp
    twilio_sms_from: str = ""  # the Twilio phone number that sends SMS, e.g. "+15551234567"
    twilio_join_phrase: str = ""  # e.g. "join quiet-river": shown on the join form
    # Some WhatsApp senders (newer Twilio test numbers, any business-initiated message) accept only
    # Content Templates. Set a template SID (HX...) per message type to send through it; without
    # one, the message is sent as plain text. Variables: see alerts.TEMPLATE_VARIABLES.
    twilio_template_code: str = ""
    twilio_template_alert: str = ""
    twilio_template_packet: str = ""

    # Live WhatsApp through Meta's WhatsApp Cloud API (used instead of Twilio when set). The test
    # number reaches up to 5 recipients added in Meta's dashboard; plain text works for 24 hours
    # after a phone messages the number. Delivery status arrives on /api/whatsapp/webhook.
    meta_access_token: str = Field(default="", repr=False)
    meta_phone_number_id: str = ""
    meta_whatsapp_number: str = ""  # the test number as people dial it, e.g. "+1 555 …"
    meta_graph_version: str = "v27.0"
    meta_app_secret: str = Field(default="", repr=False)  # checks the webhook's signature
    meta_verify_token: str = Field(default="", repr=False)  # pasted into Meta's webhook setup

    # Live email over SMTP (Gmail: an app password, which needs 2-step verification on the account).
    email_user: str = ""  # the sending address, e.g. "kavach.demo@gmail.com"
    email_app_password: str = Field(default="", repr=False)
    email_smtp_host: str = "smtp.gmail.com"
    email_smtp_port: int = 465
    email_from_name: str = "Demo Bank (Kavach demo)"

    @field_validator("email_app_password")
    @classmethod
    def _no_spaces(cls, value: str) -> str:
        """Google shows app passwords as "abcd efgh ijkl mnop", and people paste them so."""
        return value.replace(" ", "")

    # Bank-call retries when the customer does not answer (ticket 08). Demo mode is compressed.
    call_retries: int = 3
    call_retry_seconds: int = 600
    demo_call_retry_seconds: int = 60

    # Ask Kavach in the staff console (ticket 12): the back-office agent on Agent Runtime, as
    # projects/<project>/locations/<region>/reasoningEngines/<id>. Empty = the chat is off.
    back_office_agent: str = ""
    back_office_agent_timeout_seconds: float = Field(default=90, ge=5, le=300)
    # The morning digest (Cloud Scheduler): the service account whose identity token may trigger it.
    # Empty = the job route is off (staff can still make a digest from the Insights page).
    scheduler_service_account: str = ""
    # Two years of invented closed cases for the Insights charts (bank/history.py). Tests turn it
    # off unless they need it: seeding takes about 0.1 s per fresh database.
    synthetic_history: bool = True

    # Tracing (ticket 11): "" off, "console" prints spans here, "cloud" sends them to Cloud Trace.
    tracing: Literal["", "console", "cloud"] = ""

    # People who join the demo as themselves (invariant 6): deleted after this many hours.
    participant_hours: int = 24


@lru_cache
def get_settings() -> Settings:
    return Settings()


def use_vertex_ai(settings: Settings) -> None:
    """Point the Gen AI SDK (and so ADK) at Vertex AI in our project.

    Docker Compose and Cloud Run set these variables. `uv run kavach` on a laptop does not, and the
    SDK then calls the AI Studio API, which refuses a project and location: every voice call fails.
    Values already in the environment win.
    """
    if not settings.gcp_project:
        return
    os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "TRUE")
    os.environ.setdefault("GOOGLE_CLOUD_PROJECT", settings.gcp_project)
    os.environ.setdefault("GOOGLE_CLOUD_LOCATION", settings.gcp_location or "global")
