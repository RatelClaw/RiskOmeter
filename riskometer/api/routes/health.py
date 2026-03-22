"""API route: /api/health."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter

from riskometer.storage import get_session
from riskometer.models.event import RawEvent
from riskometer.models.region import RegionRisk
from sqlmodel import select, func

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check():
    """System health status and statistics."""
    from riskometer.scheduler.orchestrator import get_last_ingest_times
    try:
        with get_session() as session:
            event_count = session.exec(select(func.count(RawEvent.id))).one()
            region_count = session.exec(select(func.count(RegionRisk.region_id))).one()
            # Highest risk region
            top = session.exec(
                select(RegionRisk).order_by(RegionRisk.risk_score.desc()).limit(1)
            ).first()
    except Exception as e:
        return {"status": "degraded", "error": str(e)}

    return {
        "status": "ok",
        "timestamp": datetime.utcnow().isoformat(),
        "stats": {
            "total_events_in_db": event_count,
            "total_regions": region_count,
            "highest_risk_region": {
                "id": top.region_id if top else None,
                "name": top.name if top else None,
                "risk_level": top.risk_level if top else "R0",
                "risk_score": top.risk_score if top else 0.0,
            },
        },
        "last_ingest": get_last_ingest_times(),
    }
