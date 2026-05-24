"""Application configuration via Pydantic Settings."""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Database ──────────────────────────────────────────────────────────────
    database_url: str = "sqlite:///./riskometer.db"

    # ── Optional API keys ─────────────────────────────────────────────────────
    nasa_firms_api_key: str = ""
    news_api_key: str = ""

    # ── AI Validator (multi-agent authenticity verification) ──────────────────
    # Toggle: AI_VALIDATOR_ENABLED=true  to enable, false to skip (default)
    # Model:  AI_VALIDATOR_MODEL=deepseek/deepseek-r1:free  (or any OpenRouter model)
    # Key:    OPEN_ROUTER_KEY=sk-or-...
    ai_validator_enabled: bool = True
    ai_validator_model: str = "openai/gpt-oss-120b:free"
    open_router_key: str = ""
    ai_validator_concurrency: int = 3
    ai_validator_timeout: int = 15
    ai_validator_min_severity: float = 3.0

    # ── Scheduler intervals ───────────────────────────────────────────────────
    gdelt_interval_minutes: int = 15
    usgs_interval_minutes: int = 10
    nasa_interval_minutes: int = 30
    rss_interval_minutes: int = 20
    cleanup_interval_hours: int = 6

    # ── News freshness ────────────────────────────────────────────────────────
    news_expiry_days: int = 3
    event_retention_hours: int = 24

    # ── Risk thresholds (R0<3, R1<12, R2<35, R3<80, R4<200, R5≥200) ─────────
    recency_decay_half_life_hours: float = 6.0
    r1_threshold: float = 3.0
    r2_threshold: float = 12.0
    r3_threshold: float = 35.0
    r4_threshold: float = 80.0
    r5_threshold: float = 200.0

    # ── MEA boost ─────────────────────────────────────────────────────────────
    mea_boost_factor: float = 2.0

    # ── Server ────────────────────────────────────────────────────────────────
    api_host: str = "0.0.0.0"
    api_port: int = 8080
    log_level: str = "INFO"

    # ── Features ──────────────────────────────────────────────────────────────
    risk_override_enabled: bool = True

    # ── GCP Pub/Sub ───────────────────────────────────────────────────────────
    gcp_pubsub_enabled: bool = False
    gcp_project_id: str = "geoshield-demo"
    gcp_topic_id: str = "geo-shiled-tp"
    gcp_sa_json: str = ""
    google_application_credentials: str = ""


settings = Settings()
