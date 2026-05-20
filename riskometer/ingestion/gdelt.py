"""
GDELT 2.0 Ingestor — highest signal-to-effort ratio source.
Fetches last-update CSV from GDELT, parses CAMEO events with geo coordinates.
GDELT API: http://data.gdeltproject.org/gdeltv2/lastupdate.txt
No API key required.
"""
from __future__ import annotations

import io
import json
import logging
from datetime import datetime, timezone

import httpx

from riskometer.engine.risk_calculator import classify_event_type
from riskometer.ingestion.base import BaseIngestor
from riskometer.models.event import RawEvent

logger = logging.getLogger(__name__)

# CAMEO event root codes → event types (full taxonomy, roots 01-20)
# Roots 01-09 are cooperative/verbal — only kept if Goldstein < 0
CAMEO_CONFLICT_ROOTS = {
    "20": "WAR",            # Use conventional mass violence (fight, bombings)
    "19": "WAR",            # Fight
    "18": "AIRSTRIKE",      # Assault (physical violence)
    "17": "MILITARY_OPERATION",  # Coerce (besiege, threaten with force)
    "16": "SANCTIONS",      # Reduce relations (sanctions, expel diplomats)
    "15": "MILITARY_OPERATION",  # Exhibit military posture
    "14": "PROTEST",        # Protest, demonstrate
    "13": "POLITICAL_TENSION",  # Threaten (verbal threat)
    "12": "POLITICAL_TENSION",  # Reject / deny
    "11": "POLITICAL_TENSION",  # Disapprove / criticise
    "10": "POLITICAL_TENSION",  # Demand / insist
    "09": "POLITICAL_TENSION",  # Investigate / accuse
    "08": "POLITICAL_TENSION",  # Yield / concede (negative tone → crisis sign)
    # 01-07 are cooperative (verbal, diplomatic, economic aid) — excluded
}

# High-priority CAMEO 3-digit codes for MEA conflict
CAMEO_HIGH_PRIORITY = {
    "190", "191", "192", "193", "194", "195", "196",  # Fight
    "180", "181", "182", "183", "185",                  # Assault
    "201", "202", "203", "204",                         # Mass violence
    "171", "172", "173",                                # Coerce
    "160", "161", "163",                                # Reduce relations
}

GDELT_LASTUPDATE_URL = "http://data.gdeltproject.org/gdeltv2/lastupdate.txt"

# Track the last-fetched CSV URL — skip if GDELT hasn't published a new file yet
_last_fetched_url: str = ""

# Human-readable descriptions for CAMEO 3-digit codes used in CAMEO_HIGH_PRIORITY
_CAMEO_DESC: dict[str, str] = {
    "190": "Fight/conventional force",
    "191": "Impose curfew",
    "192": "Impose state of emergency",
    "193": "Declare war",
    "194": "Launch military force",
    "195": "Aerial/weapons assault",
    "196": "Violate ceasefire",
    "180": "Mass violence",
    "181": "Abduct/kidnap",
    "182": "Physical assault",
    "183": "Car/suicide bombing",
    "185": "Assassination",
    "201": "WMD use",
    "202": "Mass expulsion",
    "203": "Mass killings",
    "204": "Ethnic cleansing",
    "171": "Coerce/threaten",
    "172": "Blockade",
    "173": "Impose restrictions",
    "160": "Reduce relations",
    "161": "Reject proposal",
    "163": "Condemn",
}

# ISO-3 country code → readable name (top MEA + conflict actors)
_COUNTRY_NAME: dict[str, str] = {
    "ISR": "Israel", "PSE": "Palestine", "IRN": "Iran", "SAU": "Saudi Arabia",
    "YEM": "Yemen", "SYR": "Syria", "LBN": "Lebanon", "IRQ": "Iraq",
    "UKR": "Ukraine", "RUS": "Russia", "USA": "US", "CHN": "China",
    "PAK": "Pakistan", "IND": "India", "TUR": "Turkey", "EGY": "Egypt",
    "SDN": "Sudan", "ETH": "Ethiopia", "AFG": "Afghanistan", "LBY": "Libya",
    "NGA": "Nigeria", "SOM": "Somalia", "MLI": "Mali", "BFA": "Burkina Faso",
    "HTI": "Haiti", "MMR": "Myanmar", "PRK": "North Korea", "KOR": "South Korea",
    "JPN": "Japan", "TWN": "Taiwan", "PHL": "Philippines", "VNM": "Vietnam",
    "GBR": "UK", "FRA": "France", "DEU": "Germany", "ISL": "Israel",
}


def _goldstein_to_severity(goldstein: float, cameo_root: str) -> float:
    """Map GoldsteinScale (-10 to +10) and CAMEO root to severity 1–5."""
    # Negative Goldstein = destabilising event → higher severity
    normalized = (-goldstein + 10) / 20  # 0–1, higher=worse
    base_severity = 1.0 + normalized * 4.0  # 1–5

    # Boost for known conflict CAMEO roots
    if cameo_root in CAMEO_CONFLICT_ROOTS:
        boost = {"19": 1.0, "18": 0.8, "17": 0.5, "20": 0.8}.get(cameo_root, 0.0)
        base_severity = min(5.0, base_severity + boost)

    return round(base_severity, 2)


class GdeltIngestor(BaseIngestor):
    source_name = "gdelt"
    credibility = 1.0  # GDELT aggregates multiple credible sources

    async def fetch(self) -> list[RawEvent]:
        global _last_fetched_url
        events: list[RawEvent] = []
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                # Step 1: Get the last update manifest
                resp = await client.get(GDELT_LASTUPDATE_URL)
                resp.raise_for_status()
                # Manifest has 3 lines: export, mentions, gkg CSVs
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

                # Skip if GDELT hasn't published a new file since last fetch
                if csv_url == _last_fetched_url:
                    logger.debug("GDELT: same file as last fetch, skipping")
                    return events
                _last_fetched_url = csv_url

                # Step 2: Download the gzipped CSV
                csv_resp = await client.get(csv_url)
                csv_resp.raise_for_status()

                # Step 3: Parse CSV (tab-separated, zipped)
                import zipfile
                with zipfile.ZipFile(io.BytesIO(csv_resp.content)) as zf:
                    names = zf.namelist()
                    if not names:
                        return events
                    with zf.open(names[0]) as f:
                        lines_csv = f.read().decode("utf-8", errors="replace").split("\n")

                seen_event_ids: set[str] = set()
                for line in lines_csv[:2000]:  # Scan more rows, but filter hard below
                    if len(events) >= 80:       # Hard cap: max 80 conflict events per cycle
                        break
                    parts = line.strip().split("\t")
                    if len(parts) < 60:
                        continue
                    try:
                        global_event_id = parts[0]
                        if global_event_id in seen_event_ids:
                            continue
                        seen_event_ids.add(global_event_id)

                        event_code = parts[26] if parts[26] else ""
                        # EventRootCode is at column 28 — 2-digit root, more reliable than slicing
                        cameo_root = parts[28][:2] if len(parts) > 28 and parts[28] else (event_code[:2] if len(event_code) >= 2 else "")
                        goldstein_raw = parts[30]
                        goldstein = float(goldstein_raw) if goldstein_raw else 0.0

                        # Skip cooperative/positive events — they are not risk signals
                        if goldstein >= 0:
                            continue

                        num_mentions = int(parts[31]) if parts[31].isdigit() else 1
                        num_sources = int(parts[32]) if parts[32].isdigit() else 1

                        # Only high-priority conflict events (3-digit CAMEO code) OR very destabilising
                        event_root3 = event_code[:3] if len(event_code) >= 3 else ""
                        is_high_priority = event_root3 in CAMEO_HIGH_PRIORITY
                        is_very_negative = goldstein < -5
                        if not is_high_priority and not is_very_negative:
                            continue

                        # Require at least 2 mentions — single-source events are noisy
                        if num_mentions < 2:
                            continue
                        avg_tone_raw = parts[34]
                        avg_tone = float(avg_tone_raw) if avg_tone_raw else 0.0

                        # GDELT 2.0 column layout (0-indexed, 61 cols total):
                        # ActionGeo: Type[51] FullName[52] Country[53] ADM1[54] ADM2[55] Lat[56] Long[57]
                        # Fall back to Actor1Geo (Lat[40] Long[41]) if ActionGeo empty
                        lat, lon = None, None
                        for lat_col, lon_col in ((56, 57), (40, 41), (48, 49)):
                            if lat_col < len(parts) and lon_col < len(parts):
                                try:
                                    _lat = float(parts[lat_col])
                                    _lon = float(parts[lon_col])
                                    if _lat != 0.0 or _lon != 0.0:
                                        lat, lon = _lat, _lon
                                        break
                                except ValueError:
                                    continue
                        if lat is None:
                            continue

                        # Date: YYYYMMDDHHMMSS
                        date_str = parts[1] if len(parts[1]) >= 8 else ""
                        event_at = None
                        if len(date_str) >= 8:
                            try:
                                event_at = datetime.strptime(date_str[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
                            except ValueError:
                                event_at = datetime.strptime(date_str[:8], "%Y%m%d").replace(tzinfo=timezone.utc)

                        severity = _goldstein_to_severity(goldstein, cameo_root)
                        # Boost for mentions
                        credibility_adj = min(1.0, self.credibility * (0.7 + 0.3 * min(num_sources, 10) / 10))

                        actor1_country = parts[7] if len(parts) > 7 else ""
                        actor2_country = parts[17] if len(parts) > 17 else ""
                        geo_country = parts[53] if len(parts) > 53 else ""

                        # Build readable title: "Aerial assault: Russia → Ukraine (mentions:12, Goldstein:-8.0)"
                        cameo_desc = _CAMEO_DESC.get(event_root3, f"CAMEO:{event_code}")
                        a1 = _COUNTRY_NAME.get(actor1_country, actor1_country) if actor1_country else "Unknown"
                        a2 = _COUNTRY_NAME.get(actor2_country, actor2_country) if actor2_country else "Unknown"
                        actors = f"{a1} → {a2}" if actor2_country and actor2_country != actor1_country else a1
                        title = f"{cameo_desc}: {actors} (mentions:{num_mentions}, Goldstein:{goldstein:.1f})"

                        raw = {
                            "event_code": event_code,
                            "goldstein": goldstein,
                            "num_mentions": num_mentions,
                            "num_sources": num_sources,
                            "avg_tone": avg_tone,
                            "actor1_country": actor1_country,
                            "actor2_country": actor2_country,
                            "geo_country": geo_country,
                        }

                        event_type = CAMEO_CONFLICT_ROOTS.get(cameo_root, classify_event_type(title))

                        ev = RawEvent(
                            source=self.source_name,
                            event_type=event_type,
                            severity=severity,
                            credibility=credibility_adj,
                            lat=lat,
                            lon=lon,
                            title=title,
                            description=f"GDELT CAMEO event. Mentions:{num_mentions}, Sources:{num_sources}",
                            raw_data=json.dumps(raw),
                            event_at=event_at,
                        )
                        ev = self.prepare_event(ev)
                        events.append(ev)

                    except (ValueError, IndexError) as e:
                        logger.debug(f"GDELT: Skipping malformed row: {e}")
                        continue

        except Exception as e:
            logger.error(f"GDELT ingest failed: {e}")

        logger.info(f"GDELT: Fetched {len(events)} events")
        return events
