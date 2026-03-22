"""Alert model — triggered when region crosses R4/R5 threshold."""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from sqlmodel import Field, SQLModel


class Alert(SQLModel, table=True):
    __tablename__ = "alerts"

    id: Optional[int] = Field(default=None, primary_key=True)
    region_id: str = Field(index=True)
    region_name: str = ""
    risk_level: str              # R4 or R5
    risk_score: float
    message: str
    event_types: str = "[]"      # JSON list of event types that triggered this
    triggered_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    acknowledged: bool = False
