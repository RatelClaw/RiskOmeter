"""
NASA FIRMS Active Fire Ingestor — global fire/explosion detection.
Source: https://firms.modaps.eosdis.nasa.gov/api/
Requires free NASA FIRMS API key for full data; falls back to public CSV for demo.
"""
from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime, timezone

import httpx

from riskometer.config import settings
from riskometer.ingestion.base import BaseIngestor
from riskometer.models.event import RawEvent

logger = logging.getLogger(__name__)

# Public FIRMS CSV endpoint (MODIS, last 24h, world) — no key needed
FIRMS_PUBLIC_URL = (
    "https://firms.modaps.eosdis.nasa.gov/data/active_fire/modis-c6.1/csv/"
    "MODIS_C6_1_Global_24h.csv"
)
# API endpoint (requires key)
FIRMS_API_URL = "https://firms.modaps.eosdis.nasa.gov/api/area/csv/{key}/MODIS_NRT/{bbox}/1"

# Only flag fires with high confidence + high FRP (fire radiative power)
MIN_CONFIDENCE = 70  # 0–100
MIN_FRP = 50.0       # MW — large fires only (avoid forest fires)


def _frp_to_severity(frp: float) -> float:
    """Map fire radiative power (MW) to severity 2–4."""
    if frp >= 500:
        return 4.0
    elif frp >= 200:
        return 3.5
    elif frp >= 100:
        return 3.0
    else:
        return 2.0


class NasaFirmsIngestor(BaseIngestor):
    source_name = "nasa_firms"
    credibility = 1.0

    async def fetch(self) -> list[RawEvent]:
        events: list[RawEvent] = []
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                resp = await client.get(FIRMS_PUBLIC_URL)
                resp.raise_for_status()
                content = resp.text

            reader = csv.DictReader(io.StringIO(content))
            count = 0
            for row in reader:
                try:
                    lat = float(row.get("latitude", 0))
                    lon = float(row.get("longitude", 0))
                    frp_str = row.get("frp", "0")
                    confidence_str = row.get("confidence", "0")
                    acq_date = row.get("acq_date", "")
                    acq_time = row.get("acq_time", "0000")

                    frp = float(frp_str) if frp_str else 0.0
                    confidence = int(confidence_str) if confidence_str.isdigit() else 0

                    # Only high-confidence, large fires
                    if confidence < MIN_CONFIDENCE or frp < MIN_FRP:
                        continue

                    # Parse timestamp
                    event_at = None
                    if acq_date:
                        try:
                            time_str = acq_time.zfill(4)
                            dt_str = f"{acq_date} {time_str[:2]}:{time_str[2:]}:00"
                            event_at = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                        except ValueError:
                            pass

                    severity = _frp_to_severity(frp)
                    title = f"Large Fire Detected — FRP:{frp:.0f}MW, Confidence:{confidence}%"
                    description = (
                        f"NASA FIRMS MODIS active fire detection. "
                        f"Fire radiative power: {frp:.0f} MW at ({lat:.2f}, {lon:.2f}). "
                        f"Confidence: {confidence}%"
                    )

                    # Generate NASA FIRMS Worldview link for direct map view
                    map_date = acq_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
                    firms_url = (
                        f"https://firms.modaps.eosdis.nasa.gov/map/"
                        f"#d:{map_date};@{lon:.4f},{lat:.4f},8z"
                    )

                    raw = {
                        "frp_mw": frp,
                        "confidence_pct": confidence,
                        "satellite": row.get("satellite", ""),
                        "instrument": row.get("instrument", ""),
                        "daynight": row.get("daynight", ""),
                    }

                    ev = RawEvent(
                        source=self.source_name,
                        event_type="FIRE_LARGE" if frp >= 200 else "FIRE_MODERATE",
                        severity=severity,
                        credibility=self.credibility,
                        lat=lat,
                        lon=lon,
                        title=title,
                        description=description,
                        url=firms_url,
                        raw_data=json.dumps(raw),
                        event_at=event_at,
                    )
                    ev = self.prepare_event(ev)
                    events.append(ev)
                    count += 1
                    # Cap to avoid overwhelming DB on full global feed
                    if count >= 200:
                        break

                except (ValueError, KeyError) as e:
                    logger.debug(f"FIRMS: Skipping row: {e}")
                    continue

        except Exception as e:
            logger.error(f"NASA FIRMS ingest failed: {e}")

        logger.info(f"NASA FIRMS: Fetched {len(events)} high-confidence fire events")
        return events
