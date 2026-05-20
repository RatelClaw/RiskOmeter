"""API route: /api/events — recent raw events."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Query
from sqlmodel import select, desc

from riskometer.models.event import RawEvent
from riskometer.storage import get_session

router = APIRouter(tags=["events"])


@router.get("/events")
def list_events(
    limit: int = Query(50, ge=1, le=500),
    mea_only: bool = Query(False),
    source: Optional[str] = Query(None),
    hours: int = Query(24, ge=1, le=168),
    region_id: Optional[str] = Query(None, description="Filter to a specific region"),
):
    """Return recent events sorted by ingestion time."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    with get_session() as session:
        stmt = (
            select(RawEvent)
            .where(RawEvent.ingested_at >= cutoff)
            .order_by(desc(RawEvent.ingested_at))
            .limit(limit)
        )
        if mea_only:
            stmt = stmt.where(RawEvent.is_mea == True)
        if source:
            stmt = stmt.where(RawEvent.source == source)
        if region_id:
            stmt = stmt.where(RawEvent.region_id == region_id)
        events = session.exec(stmt).all()

    return {
        "events": [_ev_dict(e) for e in events],
        "meta": {"count": len(events), "hours": hours, "mea_only": mea_only, "region_id": region_id},
    }


@router.get("/alerts")
def list_alerts(limit: int = Query(20, ge=1, le=100)):
    """Return recent R4/R5 alerts."""
    from riskometer.models.alert import Alert
    with get_session() as session:
        alerts = session.exec(
            select(Alert)
            .order_by(desc(Alert.triggered_at))
            .limit(limit)
        ).all()
    return {
        "alerts": [
            {
                "id": a.id,
                "region_id": a.region_id,
                "region_name": a.region_name,
                "risk_level": a.risk_level,
                "risk_score": a.risk_score,
                "message": a.message,
                "triggered_at": a.triggered_at.isoformat(),
                "acknowledged": a.acknowledged,
            }
            for a in alerts
        ]
    }


@router.post("/ingest/now")
async def trigger_ingest():
    """Manually trigger a full ingestion cycle."""
    import asyncio
    from riskometer.scheduler.orchestrator import run_all_ingestion
    asyncio.create_task(run_all_ingestion())
    return {"status": "ingestion started", "triggered_at": datetime.utcnow().isoformat()}


def _ev_dict(e: RawEvent) -> dict:
    return {
        "id": e.id,
        "source": e.source,
        "event_type": e.event_type,
        "severity": e.severity,
        "credibility": e.credibility,
        "lat": e.lat,
        "lon": e.lon,
        "region_id": e.region_id,
        "title": e.title,
        "description": e.description[:300] if e.description else "",
        "url": e.url,
        "is_mea": e.is_mea,
        "ingested_at": e.ingested_at.isoformat() if e.ingested_at else None,
        "event_at": e.event_at.isoformat() if e.event_at else None,
    }
