"""
Risk Score Validator — DeepSeek R1 powered AI assessment layer.

Runs AFTER recalculate_all_regions. For each notable region (R2+ or MEA),
examines the top events, the computed score, and the baseline floor, then
reasons about whether the risk level is genuinely supported by evidence or
just held up by the static min_risk_score floor.

Stores per region:
  - ai_confidence   : float 0.0–1.0 (how credible the score is)
  - ai_assessment   : str, 1–2 sentence reasoning
  - is_baseline_only: bool (score == floor, no real events)
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlmodel import Session, select

from riskometer.config import settings
from riskometer.models.event import RawEvent
from riskometer.models.region import RegionRisk

logger = logging.getLogger(__name__)

# Validate regions at R2 and above, plus all MEA regions
_VALIDATE_LEVELS = {"R2", "R3", "R4", "R5"}

# Send up to this many regions per API call
_BATCH_SIZE = 6


def _strip_thinking(content: str) -> str:
    """Remove DeepSeek R1 <think>...</think> blocks from response."""
    if "<think>" in content:
        end = content.rfind("</think>")
        if end != -1:
            content = content[end + len("</think>"):].strip()
    return content


async def _call_validator(
    batch: list[dict],
    api_key: str,
    model: str,
) -> list[dict]:
    """Send one batch to the AI validator; return list of assessment dicts."""
    region_blocks = []
    for item in batch:
        if item["events"]:
            evts = "\n".join(
                f"    • {e['event_type']} | sev={e['severity']:.1f} | {e['title'][:100]}"
                for e in item["events"]
            )
        else:
            evts = "    • No events in last 24h (score from baseline floor only)"

        region_blocks.append(
            f"Region: {item['name']} (id={item['region_id']})\n"
            f"Computed risk: {item['risk_level']} (score={item['risk_score']:.1f})\n"
            f"Events (24h): {item['event_count_24h']} | Baseline floor: {item['min_risk_score']:.1f}\n"
            f"Top driving events:\n{evts}"
        )

    prompt = (
        "You are a senior geopolitical risk analyst for a cloud infrastructure risk platform.\n\n"
        "Evaluate whether each region's computed risk level is genuinely supported by real events "
        "or is artificially elevated by a static baseline floor.\n\n"
        "Risk scale: R0=minimal, R1=low, R2=moderate, R3=elevated, R4=high, R5=critical\n\n"
        "For each region:\n"
        "1. Is the risk driven by real events, or purely by the baseline floor?\n"
        "2. Does the risk level match current geopolitical reality (use your world knowledge)?\n"
        "3. Is the score too conservative or too aggressive given the evidence?\n\n"
        "Regions:\n\n" +
        "\n\n---\n\n".join(region_blocks) +
        "\n\n"
        "Respond with a JSON array ONLY (no other text):\n"
        "[\n"
        '  {\n'
        '    "region_id": "...",\n'
        '    "confidence": 0.0-1.0,\n'
        '    "is_baseline_only": true/false,\n'
        '    "assessment": "1-2 sentence evaluation"\n'
        '  }\n'
        "]\n\n"
        "confidence scoring:\n"
        "  0.9-1.0 = risk level perfectly reflects current reality with strong event evidence\n"
        "  0.6-0.8 = reasonable assessment, moderate evidence\n"
        "  0.3-0.5 = events sparse or score seems off relative to known situation\n"
        "  0.0-0.2 = score is misleading — floor-only, or significantly wrong\n"
    )

    try:
        async with httpx.AsyncClient(timeout=50.0) as client:
            resp = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://geoshield.in",
                    "X-Title": "RiskOmeter-Validator",
                },
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 1200,
                    "temperature": 0.1,
                },
            )
            resp.raise_for_status()
            raw = resp.json()["choices"][0]["message"]["content"].strip()
            content = _strip_thinking(raw)
            start = content.find("[")
            end = content.rfind("]") + 1
            if start == -1 or end == 0:
                logger.warning("RiskValidator: no JSON array in response")
                return []
            return json.loads(content[start:end])
    except Exception as e:
        logger.warning(f"RiskValidator: batch call failed: {e}")
        return []


async def validate_risk_scores(session: Session) -> None:
    """
    Main entry point. Query notable regions, build event context, call DeepSeek R1,
    write ai_confidence / ai_assessment / is_baseline_only back to DB.
    """
    if not settings.open_router_key:
        return

    from riskometer.engine.region_grid import REGION_MAP

    # Load regions worth validating
    regions: list[RegionRisk] = session.exec(
        select(RegionRisk).where(
            (RegionRisk.risk_level.in_(list(_VALIDATE_LEVELS))) | (RegionRisk.is_mea == True)
        )
    ).all()

    if not regions:
        return

    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)

    def _impact(ev: RawEvent) -> float:
        ts = ev.event_at or ev.ingested_at
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age_h = (datetime.now(timezone.utc) - ts).total_seconds() / 3600
        return ev.severity * ev.credibility * math.exp(
            -math.log(2) * age_h / max(settings.recency_decay_half_life_hours, 1)
        )

    # Build payload for each region
    batch_payload: list[dict] = []
    for rr in regions:
        region_def = REGION_MAP.get(rr.region_id)
        min_floor = region_def.min_risk_score if region_def else 0.0

        evts = session.exec(
            select(RawEvent)
            .where(RawEvent.region_id == rr.region_id)
            .where(RawEvent.ingested_at >= cutoff)
        ).all()
        top5 = sorted(evts, key=_impact, reverse=True)[:5]

        batch_payload.append({
            "region_id": rr.region_id,
            "name": rr.name,
            "risk_level": rr.risk_level,
            "risk_score": rr.risk_score,
            "event_count_24h": rr.event_count_24h,
            "min_risk_score": min_floor,
            "events": [
                {
                    "event_type": ev.event_type,
                    "severity": ev.severity,
                    "title": ev.title[:120],
                }
                for ev in top5
            ],
        })

    # Send in batches
    batches = [
        batch_payload[i: i + _BATCH_SIZE]
        for i in range(0, len(batch_payload), _BATCH_SIZE)
    ]

    all_results: list[dict] = []
    for i, batch in enumerate(batches):
        results = await _call_validator(batch, settings.open_router_key, settings.risk_validator_model)
        all_results.extend(results)
        if i < len(batches) - 1:
            await asyncio.sleep(1.5)  # Brief pause between batches

    # Write back to DB
    result_map = {r["region_id"]: r for r in all_results if "region_id" in r}
    updated = 0
    for rr in regions:
        res = result_map.get(rr.region_id)
        if not res:
            continue
        rr.ai_confidence = round(float(res.get("confidence", 0.5)), 2)
        rr.ai_assessment = str(res.get("assessment", ""))[:500]
        rr.is_baseline_only = bool(res.get("is_baseline_only", False))
        session.add(rr)
        updated += 1

    if updated:
        session.commit()
        logger.info(f"RiskValidator: assessed {updated}/{len(regions)} regions")
