"""Application configuration via Pydantic Settings."""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    database_url: str = "sqlite:///./riskometer.db"

    # Optional API keys
    nasa_firms_api_key: str = ""
    news_api_key: str = ""

    # OpenRouter AI — two models:
    #   geo_verifier: smarter model for geographic relevance checking (the critical layer)
    #   rss_filter:   cheaper model for RSS article quality pre-screening
    open_router_key: str = ""
    open_router_model: str = "meta-llama/llama-3.1-8b-instruct:free"        # RSS pre-screen
    geo_verifier_model: str = "meta-llama/llama-3.3-70b-instruct:free"      # Geo auth layer (per-event)
    risk_validator_model: str = "deepseek/deepseek-r1:free"                  # Risk score validator (per-region, deep reasoning)

    # Scheduler intervals
    gdelt_interval_minutes: int = 15
    usgs_interval_minutes: int = 10
    nasa_interval_minutes: int = 30
    rss_interval_minutes: int = 20
    cleanup_interval_hours: int = 6

    # News freshness — articles older than this are skipped during RSS ingest
    news_expiry_days: int = 3

    # Risk thresholds — calibrated so R5 is genuinely rare (active war-zone level)
    recency_decay_half_life_hours: float = 6.0
    r1_threshold: float = 3.0
    r2_threshold: float = 12.0
    r3_threshold: float = 35.0
    r4_threshold: float = 80.0
    r5_threshold: float = 200.0

    # MEA boost — priority weight for Middle East & Africa regions
    mea_boost_factor: float = 2.0

    # Override lock — minutes a manual override is protected from auto-recalculation
    override_lock_minutes: int = 15

    # Server
    api_host: str = "0.0.0.0"
    api_port: int = 8080
    log_level: str = "INFO"

    # Risk override — enable the manual risk override API endpoint (for testing)
    risk_override_enabled: bool = True

    # GCP Pub/Sub integration
    gcp_pubsub_enabled: bool = False        # Set true when credentials are configured
    gcp_project_id: str = "geoshield-demo"
    gcp_topic_id: str = "geo-shiled-tp"    # topic name as provided
    gcp_sa_json: str = ""                  # Full SA JSON as string (for cloud envs)
    google_application_credentials: str = ""  # Path to SA JSON file (for local dev)


# Singleton
settings = Settings()
