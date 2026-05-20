"""Region and RegionRisk models."""
from __future__ import annotations

from datetime import datetime
from typing import Optional, List
from sqlmodel import Field, SQLModel
from pydantic import BaseModel


class RegionRisk(SQLModel, table=True):
    """Stores current computed risk score per region."""
    __tablename__ = "region_risk"

    region_id: str = Field(primary_key=True)
    name: str
    lat: float
    lon: float
    risk_score: float = 0.0
    risk_level: str = "R0"       # R0–R5
    event_count_24h: int = 0
    dominant_event_type: str = ""
    cloud_regions: str = "[]"    # JSON list of cloud region strings
    last_updated: datetime = Field(default_factory=datetime.utcnow)
    trend: str = "stable"        # "escalating", "stable", "de-escalating"
    is_mea: bool = False         # Middle East & Africa priority region
    override_locked_until: Optional[datetime] = Field(default=None)  # Manual override lock
    # AI validation layer — populated by risk_validator.py after each scoring cycle
    ai_confidence: Optional[float] = Field(default=None)      # 0.0–1.0, how genuine the score is
    ai_assessment: Optional[str] = Field(default=None)        # 1-2 sentence reasoning
    is_baseline_only: bool = Field(default=False)             # True if score = floor, no real events


class RegionDefinition(BaseModel):
    """Static definition of a geographic region (not stored in DB)."""
    region_id: str
    name: str
    lat: float
    lon: float
    radius_km: float = 1000.0
    cloud_regions: List[str] = []
    is_mea: bool = False
    country_codes: List[str] = []  # ISO-2 country codes in region
    min_risk_score: float = 0.0   # Baseline floor — guarantees minimum risk level even in news-quiet periods
