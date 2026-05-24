"""
Region insight — AI geopolitical analysis per region.

GET /api/regions/{region_id}/insight
  Returns a 2-sentence plain-English assessment of WHY a region has its
  current risk score and whether cloud teams should act on it.

Only successful AI responses are cached (25 min). Fallback is never cached
so the next request retries the AI call.
"""
from __future__ import annotations

import logging
import re
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from fastapi import APIRouter, HTTPException
from sqlmodel import select

from riskometer.config import settings
from riskometer.engine.risk_calculator import REGION_CONTEXT
from riskometer.models.event import RawEvent
from riskometer.models.region import RegionRisk
from riskometer.storage import get_session

router = APIRouter()
logger = logging.getLogger(__name__)

_cache: dict[str, tuple[str, float]] = {}
_CACHE_TTL = 25 * 60  # 25 min — only AI results are stored here

_INSIGHT_MODELS = [
    "openai/gpt-oss-120b:free",
    "openai/gpt-oss-20b:free",
    "openrouter/free",
    "meta-llama/llama-3.3-70b-instruct:free",
]


def _cached(region_id: str) -> Optional[str]:
    entry = _cache.get(region_id)
    if entry and (time.time() - entry[1]) < _CACHE_TTL:
        return entry[0]
    return None


def _fallback(region: RegionRisk, event_counts: dict) -> str:
    """Short template used only when AI is unavailable — never cached."""
    score = region.risk_score or 0.0
    top = max(event_counts, key=event_counts.get) if event_counts else "unknown"
    top_label = top.lower().replace("_", " ")
    ctx = REGION_CONTEXT.get(region.region_id, "")
    ctx_short = ctx.split(".")[0] + "." if ctx else ""

    if score < 3:
        return f"No significant events detected. {ctx_short}"
    if score < 35:
        return (f"Score driven by {event_counts.get(top, '?')}× {top_label} events — "
                f"likely background activity, not a direct cloud threat. {ctx_short}")
    return (f"Elevated {top_label} activity detected. "
            f"Assess proximity to actual cloud infrastructure before escalating. {ctx_short}")


async def _ai_insight(
    region: RegionRisk,
    top_titles: list[str],
    event_counts: dict,
    event_sources: dict,
) -> Optional[str]:
    """Call OpenRouter. Returns text on success, None on all failures."""
    if not settings.open_router_key:
        return None

    ctx = REGION_CONTEXT.get(region.region_id, "No specific context available.")
    events_line = ", ".join(
        f"{cnt}× {et.lower().replace('_',' ')}"
        for et, cnt in sorted(event_counts.items(), key=lambda x: -x[1])
    )
    sources_line = ", ".join(
        f"{cnt} via {src}" for src, cnt in sorted(event_sources.items(), key=lambda x: -x[1])
    )
    titles_block = "\n".join(f"  • {t[:90]}" for t in top_titles[:4]) or "  (none)"

    sparse = not event_counts or sum(event_counts.values()) < 3
    sparse_note = (
        "NOTE: Live event data is sparse right now (data pipeline gap or fresh start). "
        "Use your knowledge of current real-world geopolitics to assess the TRUE situation — "
        "do NOT say 'no data detected' or 'no threat found' if this region is known to be in active conflict."
        if sparse else ""
    )

    prompt = f"""You are a senior geopolitical risk analyst advising cloud infrastructure directors at AWS, Azure, and GCP.

REGION: {region.name}  |  RISK LEVEL: {region.risk_level} (score {(region.risk_score or 0):.1f})
EVENTS (24 h): {events_line or "none detected in this window"}
RECENT TITLES:
{titles_block}
{sparse_note}

GEOPOLITICAL CONTEXT:
{ctx}

Write EXACTLY 2 sentences for a senior decision-maker:
1. What is the TRUE current situation in this region and does it pose a real threat to cloud infrastructure?
2. Should cloud ops teams act — what specifically is (or is not) at risk (name actual cloud regions like ap-south-1)?

Be direct. Use real geopolitical judgment. No bullet points. Max 60 words total."""

    async with httpx.AsyncClient(timeout=28.0) as client:
        for model in _INSIGHT_MODELS:
            try:
                resp = await client.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {settings.open_router_key}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "https://geoshield.in",
                        "X-Title": "RiskOmeter-Insight",
                    },
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 120,
                        "temperature": 0.2,
                    },
                    timeout=24.0,
                )
                if resp.status_code == 200:
                    raw = resp.json()["choices"][0]["message"]["content"]
                    text = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
                    if len(text) > 20:
                        logger.info(f"Insight OK for {region.region_id} via {model}")
                        return text
                else:
                    logger.debug(f"Insight: {model} → {resp.status_code}")
            except Exception as exc:
                logger.debug(f"Insight: {model} error: {exc}")

    return None


@router.get("/regions/{region_id}/insight")
async def get_region_insight(region_id: str) -> dict:
    cached = _cached(region_id)
    if cached:
        return {"insight": cached, "cached": True, "region_id": region_id}

    with get_session() as session:
        region = session.get(RegionRisk, region_id)
        if not region:
            raise HTTPException(404, f"Region {region_id} not found")

        cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
        rows = session.exec(
            select(RawEvent)
            .where(RawEvent.region_id == region_id)
            .where(RawEvent.ingested_at >= cutoff)
            .where(RawEvent.event_type.notin_(["FIRE_MODERATE", "FIRE_LARGE"]))
            .order_by(RawEvent.severity.desc())
            .limit(20)
        ).all()

        event_counts = dict(Counter(ev.event_type for ev in rows))
        event_sources = dict(Counter(ev.source for ev in rows))
        top_titles = [ev.title for ev in rows[:4]]

        snap = RegionRisk(
            region_id=region.region_id,
            name=region.name,
            risk_level=region.risk_level,
            risk_score=region.risk_score,
        )

    text = await _ai_insight(snap, top_titles, event_counts, event_sources)

    if text:
        _cache[region_id] = (text, time.time())          # only cache AI success
        return {"insight": text, "cached": False, "region_id": region_id}

    # Fallback — not cached so next open retries AI
    return {"insight": _fallback(snap, event_counts), "cached": False, "region_id": region_id}
