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

    # Scheduler intervals
    gdelt_interval_minutes: int = 15
    usgs_interval_minutes: int = 10
    nasa_interval_minutes: int = 30
    rss_interval_minutes: int = 20
    cleanup_interval_hours: int = 6

    # Risk thresholds
    recency_decay_half_life_hours: float = 6.0
    r1_threshold: float = 1.0
    r2_threshold: float = 5.0
    r3_threshold: float = 15.0
    r4_threshold: float = 50.0
    r5_threshold: float = 150.0

    # MEA boost
    mea_boost_factor: float = 8.0

    # Server
    api_host: str = "0.0.0.0"
    api_port: int = 8080
    log_level: str = "INFO"


# Singleton
settings = Settings()
