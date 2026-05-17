"""
API route: /api/override/risk
Manual risk level override — protected by a configurable lock window.

POST /api/override/risk
    body: { region_id, risk_level, note }
    Locks the region from auto-recalculation for OVERRIDE_LOCK_MINUTES (default 15).

GET  /api/override/risk
    returns: list of all active overrides + lock expiry times

DELETE /api/override/risk/{region_id}
    clears the override and releases the lock immediately
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator
from sqlmodel import select

from riskometer.config import settings
from riskometer.engine.risk_calculator import score_to_risk_level
from riskometer.models.alert import Alert
from riskometer.models.region import RegionRisk
from riskometer.storage import get_session

logger = logging.getLogger(__name__)
router = APIRouter(tags=["override"])

# In-memory store of active overrides: region_id → override info
# (Only the DB row is the source of truth; this is for audit trail)
_active_overrides: dict[str, dict] = {}

VALID_LEVELS = {"R0", "R1", "R2", "R3", "R4", "R5"}


class OverrideRequest(BaseModel):
    region_id: str
    risk_level: str
    note: Optional[str] = "manual override"

    @field_validator("risk_level")
    @classmethod
    def validate_level(cls, v: str) -> str:
        if v.upper() not in VALID_LEVELS:
            raise ValueError(f"risk_level must be one of {sorted(VALID_LEVELS)}")
        return v.upper()


@router.post("/override/risk")
def override_risk(req: OverrideRequest):
    """
    Manually set risk level for a region (testing / simulation).
    Requires RISK_OVERRIDE_ENABLED=true in .env.
    Sets risk_score to the midpoint of the requested band so the level
    persists until the next recalculation cycle, and triggers an alert.
    """
    if not settings.risk_override_enabled:
        raise HTTPException(
            status_code=403,
            detail="Risk overrides are disabled. Set RISK_OVERRIDE_ENABLED=true to enable.",
        )

    with get_session() as session:
        region = session.get(RegionRisk, req.region_id)
        if not region:
            raise HTTPException(status_code=404, detail=f"Region '{req.region_id}' not found.")

        old_level = region.risk_level
        old_score = region.risk_score

        # Map requested level → a representative score within that band
        # so the next auto-recalc may replace it, but it sticks visually
        score_map = {
            "R0": 0.0,
            "R1": 2.5,  # midpoint between R1=1.0 and R2=5.0
            "R2": 10.0, # midpoint between R2=5.0 and R3=15.0
            "R3": 30.0, # midpoint between R3=15.0 and R4=50.0
            "R4": 90.0, # midpoint between R4=50.0 and R5=150.0
            "R5": 200.0,
        }
        new_score = score_map[req.risk_level]

        lock_until = datetime.utcnow() + timedelta(minutes=settings.override_lock_minutes)
        region.risk_level = req.risk_level
        region.risk_score = new_score
        region.last_updated = datetime.utcnow()
        region.trend = "escalating" if score_map.get(req.risk_level, 0) > old_score else "de-escalating"
        region.override_locked_until = lock_until
        session.add(region)

        # Create an alert if elevated to R4/R5
        if req.risk_level in ("R4", "R5"):
            alert = Alert(
                region_id=region.region_id,
                region_name=region.name,
                risk_level=req.risk_level,
                risk_score=round(new_score, 2),
                message=(
                    f"🔧 MANUAL OVERRIDE: {region.name} set to {req.risk_level} "
                    f"(was {old_level}). Note: {req.note}"
                ),
                event_types="[]",
            )
            session.add(alert)

        session.commit()

    # Trigger Pub/Sub notification on override change
    if old_level != req.risk_level and settings.gcp_pubsub_enabled:
        from riskometer.engine.region_grid import REGION_MAP
        from riskometer.notifications.pubsub import publish_risk_change
        
        region_def = REGION_MAP.get(req.region_id)
        if region_def:
            publish_risk_change(
                region_id=req.region_id,
                region_name=region_def.name,
                cloud_regions=region_def.cloud_regions,
                previous_risk_level=old_level,
                current_risk_level=req.risk_level,
                project_id=settings.gcp_project_id,
                topic_id=settings.gcp_topic_id
            )

    # Track in memory for audit
    _active_overrides[req.region_id] = {
        "region_id": req.region_id,
        "original_level": old_level,
        "original_score": old_score,
        "override_level": req.risk_level,
        "override_score": new_score,
        "note": req.note,
        "set_at": datetime.utcnow().isoformat(),
        "locked_until": lock_until.isoformat(),
    }

    logger.warning(
        f"RISK OVERRIDE: {req.region_id} {old_level}→{req.risk_level} "
        f"(score {old_score:.2f}→{new_score:.2f}) — {req.note}"
    )

    return {
        "status": "ok",
        "region_id": req.region_id,
        "previous": {"level": old_level, "score": old_score},
        "current": {"level": req.risk_level, "score": new_score},
        "note": req.note,
        "lock": {
            "locked_until": lock_until.isoformat(),
            "lock_minutes": settings.override_lock_minutes,
            "message": f"Auto-recalculation suppressed for {settings.override_lock_minutes} minutes.",
        },
    }


@router.get("/override/risk")
def list_overrides():
    """Return all active manual overrides applied this session."""
    if not settings.risk_override_enabled:
        raise HTTPException(status_code=403, detail="Risk overrides are disabled.")
    return {
        "active_overrides": list(_active_overrides.values()),
        "count": len(_active_overrides),
    }


@router.delete("/override/risk/{region_id}")
def clear_override(region_id: str):
    """
    Clear a manual override for a region.
    Note: the actual score/level will revert on the next auto-recalculation.
    This just removes it from the audit trail.
    """
    if not settings.risk_override_enabled:
        raise HTTPException(status_code=403, detail="Risk overrides are disabled.")
    removed = _active_overrides.pop(region_id, None)
    if not removed:
        raise HTTPException(
            status_code=404,
            detail=f"No active override found for region '{region_id}'.",
        )
    # Release the DB lock so next recalculation cycle restores computed score
    with get_session() as session:
        region = session.get(RegionRisk, region_id)
        if region:
            region.override_locked_until = None
            session.add(region)
            session.commit()
    logger.info(f"Override cleared and lock released for {region_id}")
    return {"status": "cleared", "region_id": region_id, "removed": removed}
