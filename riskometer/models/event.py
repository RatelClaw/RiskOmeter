"""Raw event model — represents a single ingested geopolitical signal."""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from sqlmodel import Field, SQLModel


class RawEvent(SQLModel, table=True):
    __tablename__ = "raw_events"

    id: Optional[int] = Field(default=None, primary_key=True)
    source: str = Field(index=True)           # e.g. "gdelt", "usgs", "rss_aljazeera"
    event_type: str                            # e.g. "AIRSTRIKE", "EARTHQUAKE", "PROTEST"
    severity: float                            # 1–5 raw severity score
    credibility: float                         # Source credibility weight 0–1
    lat: Optional[float] = None
    lon: Optional[float] = None
    region_id: Optional[str] = Field(default=None, index=True)
    title: str = ""
    description: str = ""
    url: str = ""
    raw_data: str = "{}"                       # JSON blob of original payload
    ingested_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    event_at: Optional[datetime] = None        # Original event timestamp if known
    is_mea: bool = Field(default=False, index=True)  # Middle East/Africa region flag
