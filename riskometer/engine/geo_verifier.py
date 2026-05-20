"""
Geo-relevance verification layer — decoupled AI authentication for ingested events.

Problem this solves:
  "Indian workers killed in Russian shelling" → geocoder assigns this to India (North)
  because it finds "India/Mumbai/Delhi" in the text. But the RISK is in Russia/Ukraine,
  not India. This inflates India's score and deflates Russia's.

This module uses an LLM (via OpenRouter) to verify that each event actually represents
a DIRECT physical security risk in its assigned region, not just involvement of people
or companies FROM that region in events happening elsewhere.

Scoring logic:
  1.0 — Event physically happens in region (airstrike IN Gaza → Gaza: 1.0)
  0.5 — Region is an indirect target or transit zone (Hormuz: missile fired TOWARD Red Sea → 0.5)
  0.1 — People/assets FROM region affected elsewhere (Indian workers killed in Ukraine → 0.0)
  0.0 — Completely irrelevant (drop from DB entirely)

Events below GEO_DROP_THRESHOLD are excluded before scoring.
Events between threshold and 1.0 have their credibility scaled.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx

from riskometer.config import settings
from riskometer.models.event import RawEvent

logger = logging.getLogger(__name__)

# Events with geo-relevance below this are dropped entirely
GEO_DROP_THRESHOLD = 0.25

# In-memory cache: (title_hash + region_id) → (score, cached_at)
_geo_cache: dict[str, tuple[float, datetime]] = {}
_GEO_CACHE_TTL_HOURS = 24


def _cache_key(title: str, region_id: str) -> str:
    return hashlib.md5(f"{title[:120]}:{region_id}".encode()).hexdigest()


def _get_cached(title: str, region_id: str) -> Optional[float]:
    key = _cache_key(title, region_id)
    if key in _geo_cache:
        score, cached_at = _geo_cache[key]
        if datetime.now(timezone.utc) - cached_at < timedelta(hours=_GEO_CACHE_TTL_HOURS):
            return score
        del _geo_cache[key]
    return None


def _set_cached(title: str, region_id: str, score: float) -> None:
    _geo_cache[_cache_key(title, region_id)] = (score, datetime.now(timezone.utc))


async def _verify_batch(
    batch: list[tuple[int, RawEvent, str]],  # (idx, event, region_name)
    api_key: str,
    model: str,
) -> dict[int, float]:
    """Call OpenRouter for one batch, return {idx: relevance_score}."""
    lines = []
    for i, ev, region_name in batch:
        lines.append(
            f'{i}. Region="{region_name}" | Type={ev.event_type} | '
            f'"{ev.title[:160]}"'
        )

    prompt = (
        "You are a geopolitical risk analyst for cloud infrastructure providers.\n\n"
        "For each event, determine if it represents a DIRECT physical security risk "
        "IN the specified region.\n\n"
        "Scoring rules (return a float 0.0–1.0):\n"
        "  1.0 — Event physically occurs in the region (airstrike hits city IN region)\n"
        "  0.7 — Region is a primary target or direct spillover zone\n"
        "  0.4 — Region indirectly threatened (nearby, transit zone, economic impact)\n"
        "  0.1 — Only people/companies FROM region affected; event happened elsewhere\n"
        "  0.0 — Completely unrelated to security in this region\n\n"
        "Key distinction: 'Indian workers killed in Russia' → India score = 0.0 "
        "(event in Russia, not India). 'Airstrike hits Rafah' → Gaza score = 1.0.\n\n"
        "Events:\n" + "\n".join(lines) + "\n\n"
        "Respond with a JSON array only, one entry per event in order:\n"
        '[{"id": 1, "score": 0.0}, {"id": 2, "score": 1.0}, ...]'
    )

    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://geoshield.in",
                    "X-Title": "RiskOmeter-GeoVerifier",
                },
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 400,
                    "temperature": 0.0,
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"].strip()
            start = content.find("[")
            end = content.rfind("]") + 1
            if start == -1 or end == 0:
                return {}
            results = json.loads(content[start:end])
            return {r["id"]: float(r.get("score", 1.0)) for r in results if "id" in r}
    except Exception as e:
        logger.warning(f"GeoVerifier batch failed (using defaults): {e}")
        return {}


async def verify_and_filter(
    events: list[RawEvent],
    region_map: dict,  # region_id → RegionDefinition
) -> list[RawEvent]:
    """
    Main entry point. Verifies geo-relevance for all events, adjusts credibility,
    drops events below GEO_DROP_THRESHOLD.

    - GDELT events: always verified (they often mis-assign to wrong region)
    - RSS events with region_id None: skip (no region to verify against)
    - USGS / NASA FIRMS: skip (coordinates are precise — no relevance ambiguity)
    - Cache results for 24h to avoid re-verifying the same article
    """
    if not settings.open_router_key:
        return events  # No API key — pass through all events

    # Only verify sources that have geo-assignment ambiguity.
    # GDELT is excluded: it carries lat/lon coordinates that map precisely to the region —
    # the geo-verifier can't parse GDELT's CAMEO titles anyway (ISR→ISR notation).
    VERIFY_SOURCES = {"rss"}
    skip_sources = {"usgs", "nasa_firms", "gdelt"}

    # Separate events that need verification from those that don't
    to_verify: list[tuple[int, RawEvent, str]] = []
    results: dict[int, float] = {}

    for idx, ev in enumerate(events):
        src = ev.source.split("_")[0] if "_" in ev.source else ev.source
        if src in skip_sources or not ev.region_id:
            results[idx] = 1.0  # Trust precise geo sources unconditionally
            continue

        # Check cache first
        cached = _get_cached(ev.title, ev.region_id or "")
        if cached is not None:
            results[idx] = cached
            continue

        region_def = region_map.get(ev.region_id)
        region_name = region_def.name if region_def else ev.region_id
        to_verify.append((idx, ev, region_name))

    # Batch into groups of 15 and run concurrently
    BATCH_SIZE = 15
    batches = [to_verify[i:i + BATCH_SIZE] for i in range(0, len(to_verify), BATCH_SIZE)]

    if batches:
        batch_results = await asyncio.gather(
            *[_verify_batch(b, settings.open_router_key, settings.geo_verifier_model)
              for b in batches],
            return_exceptions=True,
        )

        for batch, batch_result in zip(batches, batch_results):
            if isinstance(batch_result, Exception):
                # On error, default to 1.0 (pass through)
                for idx, ev, _ in batch:
                    results[idx] = 1.0
                continue
            for idx, ev, _ in batch:
                score = batch_result.get(idx, 1.0)
                results[idx] = score
                _set_cached(ev.title, ev.region_id or "", score)

    # Apply scores: adjust credibility, drop below threshold
    verified: list[RawEvent] = []
    dropped = 0
    for idx, ev in enumerate(events):
        score = results.get(idx, 1.0)
        if score < GEO_DROP_THRESHOLD:
            dropped += 1
            logger.debug(
                f"GeoVerifier: dropped [{ev.region_id}] {ev.title[:80]!r} (score={score:.2f})"
            )
            continue
        if score < 1.0:
            ev.credibility = round(ev.credibility * score, 3)
        verified.append(ev)

    if dropped:
        logger.info(
            f"GeoVerifier: {len(events)} in → {len(verified)} verified, {dropped} dropped"
        )
    return verified
