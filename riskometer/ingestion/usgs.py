"""
USGS Earthquake Ingestor — real-time seismic data.
Source: https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php
No API key required. Updates every minute.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

import httpx

from riskometer.ingestion.base import BaseIngestor
from riskometer.models.event import RawEvent

logger = logging.getLogger(__name__)

USGS_FEED_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_hour.geojson"

# MEA seismic zones (approximate bounding boxes for context)
MEA_SEISMIC_COUNTRIES = {
    "Iran", "Turkey", "Iraq", "Afghanistan", "Pakistan",
    "Saudi Arabia", "Yemen", "Greece", "Azerbaijan", "Armenia",
}


def _magnitude_to_severity(mag: float) -> tuple[str, float]:
    """Map earthquake magnitude to (event_type, severity)."""
    if mag >= 7.0:
        return "EARTHQUAKE_MAJOR", 5.0
    elif mag >= 6.0:
        return "EARTHQUAKE_MAJOR", 4.5
    elif mag >= 5.0:
        return "EARTHQUAKE_MODERATE", 4.0
    elif mag >= 4.0:
        return "EARTHQUAKE_MINOR", 3.0
    elif mag >= 3.0:
        return "EARTHQUAKE_SMALL", 2.0
    else:
        return "EARTHQUAKE_SMALL", 1.0


class UsgsIngestor(BaseIngestor):
    source_name = "usgs"
    credibility = 1.0  # Government scientific agency

    async def fetch(self) -> list[RawEvent]:
        events: list[RawEvent] = []
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.get(USGS_FEED_URL)
                resp.raise_for_status()
                data = resp.json()

            for feature in data.get("features", []):
                props = feature.get("properties", {})
                geom = feature.get("geometry", {})
                coords = geom.get("coordinates", [None, None, None])

                mag = props.get("mag")
                if mag is None or mag < 2.5:
                    continue

                lon, lat, depth = coords[0], coords[1], coords[2]
                if lat is None or lon is None:
                    continue

                place = props.get("place", "Unknown location")
                time_ms = props.get("time", 0)
                event_at = datetime.fromtimestamp(time_ms / 1000, tz=timezone.utc) if time_ms else None

                event_type, severity = _magnitude_to_severity(mag)

                # Check if alert level was issued (green/yellow/orange/red)
                alert = props.get("alert", "")
                if alert in ("orange", "red"):
                    severity = min(5.0, severity + 0.5)

                title = f"M{mag:.1f} Earthquake — {place}"
                description = (
                    f"Magnitude {mag:.1f} at depth {depth:.1f}km. "
                    f"USGS alert: {alert or 'none'}. Location: {place}"
                )

                raw = {
                    "mag": mag,
                    "depth_km": depth,
                    "place": place,
                    "alert": alert,
                    "tsunami": props.get("tsunami", 0),
                    "felt": props.get("felt"),
                }

                ev = RawEvent(
                    source=self.source_name,
                    event_type=event_type,
                    severity=severity,
                    credibility=self.credibility,
                    lat=lat,
                    lon=lon,
                    title=title,
                    description=description,
                    url=props.get("url", ""),
                    raw_data=json.dumps(raw),
                    event_at=event_at,
                )
                ev = self.prepare_event(ev)
                events.append(ev)

        except Exception as e:
            logger.error(f"USGS ingest failed: {e}")

        logger.info(f"USGS: Fetched {len(events)} earthquake events")
        return events
