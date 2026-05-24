"""
GDELT 2.0 Ingestor — real-time global event feed.

GDELT is an automated aggregator, not a verified news source. Credibility
is scaled down (base 0.60) and further by mention count. Low-mention events
(< 2 mentions) are discarded as noise.

CAMEO codes: https://www.gdeltproject.org/data/documentation/CAMEO.Manual.CurrentVersion.pdf
  Root 18 = Assault (physical violence) → MILITARY_OPERATION (not AIRSTRIKE)
  Root 19 = Fight (armed conflict) → WAR
  Root 20 = Use mass violence → EXPLOSION
  194 = Fight with aerial weapons → AIRSTRIKE (the only valid air-strike code)
"""
from __future__ import annotations

import io
import json
import logging
import math
from datetime import datetime, timezone

import httpx

from riskometer.engine.risk_calculator import classify_event_type
from riskometer.ingestion.base import BaseIngestor
from riskometer.models.event import RawEvent

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# CAMEO root (2-digit) → event type
# Corrected: CAMEO 18 = Assault, NOT airstrike. CAMEO 19 = Armed fight.
# ---------------------------------------------------------------------------
CAMEO_ROOT_MAP: dict[str, str] = {
    "19": "WAR",               # Fight with armed force
    "18": "MILITARY_OPERATION",  # Assault/physical violence (not aerial)
    "20": "EXPLOSION",         # Use unconventional mass violence
    "17": "MILITARY_OPERATION",  # Coerce / threaten force
    "16": "POLITICAL_TENSION", # Reduce relations (sanctions/expulsions)
    "15": "PROTEST",           # Exhibit force posture (parades, exercises)
    "14": "PROTEST",           # Protest / demonstrate
    "13": "POLITICAL_TENSION", # Threaten / demand
    "12": "POLITICAL_TENSION", # Appeal / criticise
    "11": "POLITICAL_TENSION", # Disapprove / denounce
}

# 3-digit CAMEO codes that map to AIRSTRIKE specifically
CAMEO_AIRSTRIKE_CODES: frozenset[str] = frozenset({
    "194",  # Fight with aerial weapons
    "195",  # Use CBR (chemical/bio/radiological) weapons — treat as airstrike-class
    "196",  # Use WMD
    "200",  # Use unconventional mass violence (broad)
    "201",  # Abduct/hijack/take hostage in conflict context
})

# 3-digit codes for confirmed armed conflict (not just "assault")
CAMEO_HIGH_PRIORITY: frozenset[str] = frozenset({
    "190", "191", "192", "193", "194", "195", "196",  # Fight sub-types
    "180", "182", "183",                               # Assault sub-types
    "201", "202", "203",                               # Mass violence
    "171", "172", "173",                               # Coerce/threaten
})

# Human-readable CAMEO descriptions for titles
_CAMEO_LABEL: dict[str, str] = {
    "19": "Armed conflict",
    "190": "Armed fight",
    "191": "Violate ceasefire",
    "192": "Mass killing",
    "193": "Fight with small arms",
    "194": "Aerial weapons attack",
    "195": "CBR weapons use",
    "196": "WMD use",
    "18": "Physical assault",
    "180": "Physical coercion",
    "181": "Territory seizure",
    "182": "Arrest/detention",
    "183": "Force use",
    "185": "Torture",
    "186": "Kill",
    "17": "Use of force/coerce",
    "171": "Coerce",
    "172": "Threaten",
    "16": "Reduce relations",
    "161": "Impose sanctions/embargo",
    "163": "Halt cooperation",
    "20": "Mass violence",
    "201": "Abduct/hostage",
    "15": "Force posture display",
    "14": "Protest/demonstrate",
    "141": "Hunger strike",
    "13": "Threaten",
    "12": "Appeal",
    "138": "Demand/appeal to",
    "11": "Denounce/criticise",
}

GDELT_LASTUPDATE_URL = "http://data.gdeltproject.org/gdeltv2/lastupdate.txt"


def _cameo_label(event_code: str) -> str:
    """Return a human-readable description for a CAMEO code."""
    if len(event_code) >= 3:
        label = _CAMEO_LABEL.get(event_code[:3])
        if label:
            return label
    if len(event_code) >= 2:
        label = _CAMEO_LABEL.get(event_code[:2])
        if label:
            return label
    return f"CAMEO:{event_code}"


def _resolve_event_type(event_code: str, cameo_root: str) -> str:
    """Resolve CAMEO code to event type. 3-digit codes take priority."""
    code3 = event_code[:3] if len(event_code) >= 3 else ""
    if code3 in CAMEO_AIRSTRIKE_CODES:
        return "AIRSTRIKE"
    return CAMEO_ROOT_MAP.get(cameo_root, "UNKNOWN")


def _mentions_credibility(base_cred: float, num_mentions: int) -> float:
    """
    Scale credibility by mention count. GDELT with 1 mention = low signal.
    At 1 mention: ~0.45×base. At 10 mentions: ~0.80×base. At 20+: base.
    """
    scale = min(1.0, 0.4 + 0.6 * math.log(1 + num_mentions) / math.log(1 + 20))
    return round(min(1.0, base_cred * scale), 3)


def _goldstein_to_severity(goldstein: float, cameo_root: str, code3: str) -> float:
    """Map GoldsteinScale (–10 to +10) and CAMEO codes to severity 1–5."""
    # Negative Goldstein = destabilising → higher severity
    normalized = (-goldstein + 10) / 20  # 0–1, higher = more destabilising
    base_sev = 1.0 + normalized * 4.0   # 1.0–5.0

    # Boost for confirmed conflict CAMEO codes
    if code3 in CAMEO_HIGH_PRIORITY:
        boost = 1.0 if cameo_root == "19" else 0.5
        base_sev = min(5.0, base_sev + boost)
    elif cameo_root in ("19", "18"):
        base_sev = min(5.0, base_sev + 0.3)

    return round(base_sev, 2)


class GdeltIngestor(BaseIngestor):
    source_name = "gdelt"
    # GDELT is automated aggregation — not verified journalism.
    # Credibility is further scaled by mention count in fetch().
    credibility = 0.60

    async def fetch(self) -> list[RawEvent]:
        events: list[RawEvent] = []
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(GDELT_LASTUPDATE_URL)
                resp.raise_for_status()

                lines = resp.text.strip().split("\n")
                csv_url = None
                for line in lines:
                    parts = line.strip().split(" ")
                    if len(parts) >= 3 and "export" in parts[2]:
                        csv_url = parts[2]
                        break

                if not csv_url:
                    logger.warning("GDELT: No export CSV URL found in lastupdate.txt")
                    return events

                csv_resp = await client.get(csv_url)
                csv_resp.raise_for_status()

                import zipfile
                with zipfile.ZipFile(io.BytesIO(csv_resp.content)) as zf:
                    names = zf.namelist()
                    if not names:
                        return events
                    with zf.open(names[0]) as f:
                        lines_csv = f.read().decode("utf-8", errors="replace").split("\n")

                for line in lines_csv[:500]:
                    parts = line.strip().split("\t")
                    if len(parts) < 60:
                        continue
                    try:
                        event_code = parts[26] if parts[26] else ""
                        cameo_root = event_code[:2] if len(event_code) >= 2 else ""
                        code3 = event_code[:3] if len(event_code) >= 3 else ""

                        # Skip non-conflict CAMEO roots entirely — they add noise
                        if cameo_root and cameo_root not in CAMEO_ROOT_MAP:
                            continue

                        goldstein_raw = parts[30]
                        goldstein = float(goldstein_raw) if goldstein_raw else 0.0
                        num_mentions = int(parts[31]) if parts[31].isdigit() else 1
                        num_sources = int(parts[32]) if parts[32].isdigit() else 1
                        avg_tone_raw = parts[34]
                        avg_tone = float(avg_tone_raw) if avg_tone_raw else 0.0

                        # Filter: too few mentions = unreliable signal
                        if num_mentions < 2:
                            continue

                        # For non-high-priority codes, require more mentions
                        if code3 not in CAMEO_HIGH_PRIORITY and cameo_root not in ("19", "18") and num_mentions < 3:
                            continue

                        lat_str = parts[53]
                        lon_str = parts[54]
                        if not lat_str or not lon_str:
                            continue
                        lat = float(lat_str)
                        lon = float(lon_str)
                        if lat == 0.0 and lon == 0.0:
                            continue

                        date_str = parts[1] if len(parts[1]) >= 8 else ""
                        event_at = None
                        if len(date_str) >= 8:
                            try:
                                event_at = datetime.strptime(
                                    date_str[:14], "%Y%m%d%H%M%S"
                                ).replace(tzinfo=timezone.utc)
                            except ValueError:
                                event_at = datetime.strptime(
                                    date_str[:8], "%Y%m%d"
                                ).replace(tzinfo=timezone.utc)

                        actor1 = parts[7] if len(parts) > 7 else ""
                        actor2 = parts[17] if len(parts) > 17 else ""
                        geo_country = parts[51] if len(parts) > 51 else ""

                        event_type = _resolve_event_type(event_code, cameo_root)
                        severity = _goldstein_to_severity(goldstein, cameo_root, code3)
                        credibility_adj = _mentions_credibility(self.credibility, num_mentions)

                        label = _cameo_label(event_code)
                        actor_from = actor1 or geo_country or "Unknown"
                        actor_to = actor2 or "Unknown"
                        title = (
                            f"{label}: {actor_from}"
                            + (f" → {actor_to}" if actor_to != "Unknown" else "")
                            + f" (mentions:{num_mentions}, Goldstein:{goldstein})"
                        )

                        raw = {
                            "event_code": event_code,
                            "goldstein": goldstein,
                            "num_mentions": num_mentions,
                            "num_sources": num_sources,
                            "avg_tone": avg_tone,
                            "actor1": actor1,
                            "actor2": actor2,
                            "geo_country": geo_country,
                        }

                        ev = RawEvent(
                            source=self.source_name,
                            event_type=event_type,
                            severity=severity,
                            credibility=credibility_adj,
                            lat=lat,
                            lon=lon,
                            title=title,
                            description=f"GDELT event. Mentions:{num_mentions}, Sources:{num_sources}",
                            raw_data=json.dumps(raw),
                            event_at=event_at,
                        )
                        ev = self.prepare_event(ev)
                        events.append(ev)

                    except (ValueError, IndexError) as e:
                        logger.debug(f"GDELT: Skipping malformed row: {e}")
                        continue

        except Exception as e:
            logger.error(f"GDELT ingest failed: {e}", exc_info=True)

        logger.info(f"GDELT: Fetched {len(events)} events (after mentions filter)")
        return events
