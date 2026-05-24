"""API route: /api/regions — current risk per region."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Query
from sqlmodel import select

from riskometer.models.region import RegionRisk
from riskometer.storage import get_session

router = APIRouter(tags=["regions"])


@router.get("/regions")
def list_regions(mea_only: bool = Query(False, description="Filter to MEA regions only")):
    """Return all regions with current risk scores."""
    with get_session() as session:
        stmt = select(RegionRisk)
        if mea_only:
            stmt = stmt.where(RegionRisk.is_mea == True)
        stmt = stmt.order_by(RegionRisk.risk_score.desc())
        regions = session.exec(stmt).all()

    return {
        "type": "FeatureCollection",
        "features": [_to_feature(r) for r in regions],
        "meta": {
            "total": len(regions),
            "mea_only": mea_only,
            "generated_at": datetime.utcnow().isoformat(),
        },
    }


@router.get("/regions/{region_id}")
def get_region(region_id: str):
    """Get a single region's risk details."""
    with get_session() as session:
        region = session.get(RegionRisk, region_id)
    if not region:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Region not found")
    return _to_feature(region)


def _to_feature(r: RegionRisk) -> dict:
    cloud = json.loads(r.cloud_regions) if r.cloud_regions else []
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [r.lon, r.lat]},
        "properties": {
            "region_id": r.region_id,
            "name": r.name,
            "risk_score": r.risk_score,
            "risk_level": r.risk_level,
            "event_count_24h": r.event_count_24h,
            "dominant_event_type": r.dominant_event_type,
            "cloud_regions": cloud,
            "trend": r.trend,
            "is_mea": r.is_mea,
            "last_updated": r.last_updated.isoformat() if r.last_updated else None,
            "color": _risk_color(r.risk_level),
        },
    }


def _risk_color(level: str) -> str:
    return {
        "R0": "#22c55e",  # green
        "R1": "#84cc16",  # lime
        "R2": "#eab308",  # yellow
        "R3": "#f97316",  # orange
        "R4": "#f87171",  # light red
        "R5": "#991b1b",  # dark red (critical)
    }.get(level, "#6b7280")
