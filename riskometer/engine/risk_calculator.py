"""
Risk Calculator — core scoring engine.

Formula:
    score = sum_top50(severity × credibility × recency_decay × mea_boost) × freq_mult
    final  = max(score, region.min_risk_score)

Risk Levels:
    R0: 0.0 – 3.0   (Minimal)
    R1: 3.0 – 12.0  (Low)
    R2: 12.0 – 35.0 (Moderate)
    R3: 35.0 – 80.0 (Elevated)
    R4: 80.0 – 200.0(High — alerts triggered)
    R5: > 200.0      (Critical — maximum alert)
"""
from __future__ import annotations

import json
import logging
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Sequence

from sqlmodel import Session, select

from riskometer.config import settings
from riskometer.engine.region_grid import REGION_MAP, get_region_for_coords
from riskometer.models.alert import Alert
from riskometer.models.event import RawEvent
from riskometer.models.region import RegionRisk

logger = logging.getLogger(__name__)

# CAMEO event-type → base severity score
SEVERITY_MAP: dict[str, float] = {
    # Armed conflict — maximum severity (MEA-relevant)
    "AIRSTRIKE": 5.0,
    "MISSILE_STRIKE": 5.0,
    "WAR": 5.0,
    "MILITARY_OPERATION": 4.5,
    "DRONE_ATTACK": 4.0,
    "IED_EXPLOSION": 4.0,
    "EXPLOSION": 4.0,
    "NAVAL_ATTACK": 4.0,
    "OIL_INFRASTRUCTURE_ATTACK": 4.0,
    "EARTHQUAKE_MAJOR": 5.0,    # M≥6
    "EARTHQUAKE_MODERATE": 4.0,  # M5-6
    "EARTHQUAKE_MINOR": 3.0,     # M4-5
    "EARTHQUAKE_SMALL": 2.0,     # M3-4
    "FIRE_LARGE": 4.0,
    "FIRE_MODERATE": 3.0,
    "CYBERATTACK": 3.0,
    "SANCTIONS": 2.5,
    "BLOCKADE": 3.5,
    "HUMANITARIAN_CRISIS": 3.0,
    "PROTEST": 2.0,
    "POLITICAL_TENSION": 1.0,
    "CEASEFIRE": 1.5,            # Low but noteworthy
    "UNKNOWN": 1.0,
}

# MEA country codes for boost
MEA_COUNTRY_CODES = {
    "IQ", "SA", "IR", "YE", "SY", "LB", "PS", "IL", "AE", "OM",
    "BH", "QA", "JO", "KW", "TR", "EG", "LY", "TN", "SD", "ET",
    "PK", "AF",
}

# ── Keyword → event_type mapping ───────────────────────────────────────────
# Ordered by specificity (most specific first).
KEYWORD_EVENT_MAP: list[tuple[list[str], str]] = [
    # Airstrikes / bombardment
    (["airstrike", "air strike", "air raid", "bombed", "bombing", "bomb blast",
      "aerial attack", "airspace violation", "struck by", "strikes kill", "strike kills",
      "hit by missile", "targeted strike", "precision strike"], "AIRSTRIKE"),
    # Missiles / rockets
    (["missile", "rocket fire", "ballistic", "scud", "projectile launched",
      "rocket attack", "fired missiles", "intercept", "iron dome", "barrage"], "MISSILE_STRIKE"),
    # Drones
    (["drone attack", "drone strike", "uav", "unmanned aerial", "kamikaze drone",
      "loitering munition", "drone swarm"], "DRONE_ATTACK"),
    # IED / suicide bomb
    (["ied", "roadside bomb", "improvised explosive", "suicide bomb", "car bomb",
      "booby trap", "vest bomb", "truck bomb"], "IED_EXPLOSION"),
    # General explosions / shelling
    (["explosion", "blast kills", "exploded", "detonation", "shelling", "shelled",
      "shell fire", "artillery fire", "mortar attack", "mortar fire", "bombardment",
      "rocket barrage", "boom heard"], "EXPLOSION"),
    # Naval
    (["naval attack", "warship", "frigate", "destroyer", "sea mine", "ship attack",
      "maritime strike", "tanker attack", "vessel seized", "port attack",
      "red sea attack", "houthi ship"], "NAVAL_ATTACK"),
    # Oil / energy infrastructure
    (["aramco", "oil refinery", "pipeline attack", "oilfield attack",
      "energy infrastructure", "oil facility", "gas plant attack"], "OIL_INFRASTRUCTURE_ATTACK"),
    # Cyber
    (["cyberattack", "cyber attack", "ransomware", "ddos attack", "malware",
      "hacked infrastructure", "power grid hack", "critical system breach"], "CYBERATTACK"),
    # Blockade / siege
    (["blockade", "siege", "besieged", "surrounded", "encircled",
      "cut off supply", "port blockade"], "BLOCKADE"),
    # Ceasefire
    (["ceasefire", "truce", "armistice", "peace deal", "halt in fighting",
      "end of hostilities", "peace agreement"], "CEASEFIRE"),
    # Protests / civil unrest
    (["protest", "demonstrat", "riot", "uprising", "civil unrest",
      "march against", "crowd clashes", "clashes with police"], "PROTEST"),
    # Sanctions / economic measures
    (["sanction", "embargo", "trade ban", "asset freeze", "economic penalty",
      "export ban", "travel ban imposed"], "SANCTIONS"),
    # Humanitarian
    (["humanitarian crisis", "famine", "starvation", "mass displacement",
      "refugee camp", "civilian casualt", "mass casualt", "mass grave"], "HUMANITARIAN_CRISIS"),
    # Active war / military operations (broad — checked after specifics)
    (["war ", "warfare", "ground offensive", "ground operation", "counteroffensive",
      "troops invade", "forces enter", "military assault", "troops advance",
      "battle for", "fighting in", "forces kill", "soldiers killed", "troops killed",
      "military killed", "fighters killed", "attack kills", "strike kills",
      "killed in fighting", "dead in clashes", "casualties in", "soldiers dead",
      "troops enter", "invasion", "incursion", "conflict zone", "war zone"], "WAR"),
    # Gunfire / ambush (lower severity than WAR)
    (["gunfire", "shot dead", "shooting kills", "opened fire", "ambush kills",
      "crossfire", "sniper", "executed by", "killed by gunmen"], "MILITARY_OPERATION"),
    # Political tension / threats (catch-all for hostile signalling)
    (["tension", "threatens", "ultimatum", "standoff", "denounce", "condemn attack",
      "condemns killing", "warns of", "threatens retaliation", "military buildup",
      "troops mobilize", "forces mobilise", "war alert", "emergency declared",
      "state of emergency", "martial law", "curfew imposed"], "POLITICAL_TENSION"),
]


def classify_event_type(text: str) -> str:
    """Keyword-based event type classifier — O(keywords) — no ML needed."""
    text_lower = text.lower()
    for keywords, event_type in KEYWORD_EVENT_MAP:
        if any(kw in text_lower for kw in keywords):
            return event_type
    return "UNKNOWN"


def _recency_decay(event_at: datetime, half_life_hours: float) -> float:
    """Exponential decay: 1.0 at t=0, 0.5 at t=half_life_hours."""
    now = datetime.now(timezone.utc)
    if event_at.tzinfo is None:
        event_at = event_at.replace(tzinfo=timezone.utc)
    age_hours = (now - event_at).total_seconds() / 3600
    return math.exp(-math.log(2) * age_hours / half_life_hours)


def _frequency_boost(count: int) -> float:
    """Logarithmic boost: count=1→1.0, count=10→3.3, count=100→5.6."""
    return math.log(1 + count)


def score_to_risk_level(score: float) -> str:
    s = settings
    if score >= s.r5_threshold:
        return "R5"
    elif score >= s.r4_threshold:
        return "R4"
    elif score >= s.r3_threshold:
        return "R3"
    elif score >= s.r2_threshold:
        return "R2"
    elif score >= s.r1_threshold:
        return "R1"
    else:
        return "R0"


def recalculate_all_regions(session: Session) -> None:
    """
    Main risk recalculation job.
    Reads all events from the last 48h, scores each region, writes RegionRisk rows.
    Override-locked regions are skipped until their lock expires.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    stmt = select(RawEvent).where(RawEvent.ingested_at >= cutoff)
    events: Sequence[RawEvent] = session.exec(stmt).all()

    # Group events by region
    region_events: dict[str, list[RawEvent]] = defaultdict(list)
    for ev in events:
        if ev.region_id:
            region_events[ev.region_id].append(ev)

    # Also ensure all known REGION_MAP entries exist (even if no events)
    for rid in REGION_MAP:
        if rid not in region_events:
            region_events[rid] = []

    now_utc = datetime.utcnow()

    for region_id, region_evs in region_events.items():
        region_def = REGION_MAP.get(region_id)
        if not region_def:
            continue

        # Skip regions that are override-locked
        existing = session.get(RegionRisk, region_id)
        if existing and existing.override_locked_until and existing.override_locked_until > now_utc:
            logger.debug(
                f"Region {region_id} override-locked until {existing.override_locked_until}, skipping recalc"
            )
            continue

        # Compute weighted risk score
        # Score each event individually, then take top 50 by impact.
        # This caps the score regardless of DB accumulation, keeping it stable over time.
        scored_events: list[tuple[float, str]] = []

        for ev in region_evs:
            sev = SEVERITY_MAP.get(ev.event_type, 1.0)
            decay = _recency_decay(
                ev.event_at or ev.ingested_at,
                settings.recency_decay_half_life_hours,
            )
            base = sev * ev.credibility * decay
            if region_def.is_mea:
                base *= settings.mea_boost_factor
            scored_events.append((base, ev.event_type))

        # Rank by impact; only the top 50 contribute to the score
        scored_events.sort(key=lambda x: x[0], reverse=True)
        top_events = scored_events[:50]
        total_score = sum(s for s, _ in top_events)
        event_types = [t for _, t in scored_events]  # All events for trend/dominant

        # Frequency boost based on total event count (density signal), capped at 1.6×
        count = len(region_evs)
        if count > 0:
            freq_mult = min(1.0 + math.log(1 + count) * 0.10, 1.6)
            total_score *= freq_mult

        # Apply baseline floor — strategic hot zones never drop below their minimum
        total_score = max(total_score, region_def.min_risk_score)

        risk_level = score_to_risk_level(total_score)
        non_unknown = [t for t in event_types if t != "UNKNOWN"]
        dominant = max(set(non_unknown), key=non_unknown.count) if non_unknown else (event_types[0] if event_types else "")

        # Trend: compare recent 6h event density to full 48h window
        trend = "stable"
        recent_cut = datetime.now(timezone.utc) - timedelta(hours=6)
        recent_evs = [
            e for e in region_evs
            if (e.event_at or e.ingested_at).replace(tzinfo=timezone.utc)
               >= recent_cut
        ]
        if count > 0:
            if len(recent_evs) > count / 2:
                trend = "escalating"
            elif len(recent_evs) < count / 6:
                trend = "de-escalating"

        # Upsert RegionRisk
        if existing:
            old_level = existing.risk_level
            existing.risk_score = round(total_score, 3)
            existing.risk_level = risk_level
            existing.event_count_24h = count
            existing.dominant_event_type = dominant
            existing.trend = trend
            existing.cloud_regions = json.dumps(region_def.cloud_regions)
            existing.last_updated = datetime.utcnow()
            existing.is_mea = region_def.is_mea
            session.add(existing)

            # Trigger Pub/Sub notification on level change
            if old_level != risk_level and settings.gcp_pubsub_enabled:
                from riskometer.notifications.pubsub import publish_risk_change
                publish_risk_change(
                    region_id=region_id,
                    region_name=region_def.name,
                    cloud_regions=region_def.cloud_regions,
                    previous_risk_level=old_level,
                    current_risk_level=risk_level,
                    project_id=settings.gcp_project_id,
                    topic_id=settings.gcp_topic_id
                )
        else:
            rr = RegionRisk(
                region_id=region_id,
                name=region_def.name,
                lat=region_def.lat,
                lon=region_def.lon,
                risk_score=round(total_score, 3),
                risk_level=risk_level,
                event_count_24h=count,
                dominant_event_type=dominant,
                cloud_regions=json.dumps(region_def.cloud_regions),
                trend=trend,
                is_mea=region_def.is_mea,
            )
            session.add(rr)
            # For new regions, we don't necessarily have a "change" from a previous R level in DB,
            # but if it's not R0, we might want to notify. For now sticking to change-only as per instructions.

        # Create alert if R4/R5
        if risk_level in ("R4", "R5"):
            _maybe_create_alert(session, region_id, region_def.name, risk_level, total_score, event_types)

    session.commit()
    logger.info(f"Risk recalculation complete — {len(region_events)} regions updated")


def _maybe_create_alert(
    session: Session,
    region_id: str,
    region_name: str,
    risk_level: str,
    score: float,
    event_types: list[str],
) -> None:
    """Create alert only if none created in last 2 hours for same region/level."""
    cooloff = datetime.utcnow() - timedelta(hours=2)
    existing = session.exec(
        select(Alert)
        .where(Alert.region_id == region_id)
        .where(Alert.risk_level == risk_level)
        .where(Alert.triggered_at >= cooloff)
    ).first()
    if existing:
        return

    et_set = list(set(event_types))[:5]
    alert = Alert(
        region_id=region_id,
        region_name=region_name,
        risk_level=risk_level,
        risk_score=round(score, 2),
        message=f"⚠️  {region_name} has reached {risk_level} (score: {score:.2f}). Events: {', '.join(et_set)}",
        event_types=json.dumps(et_set),
    )
    session.add(alert)
    logger.warning(f"ALERT: {alert.message}")
