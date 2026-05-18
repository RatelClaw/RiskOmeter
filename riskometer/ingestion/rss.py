"""
RSS News Feed Ingestor — curated high-credibility sources with multi-layer quality filtering.

Filtering pipeline (in order):
  1. Freshness: skip articles older than NEWS_EXPIRY_DAYS
  2. Title-level signal: event type must appear in the TITLE (not just summary)
  3. Noise blocklist: reject sports/entertainment/finance noise
  4. Dedup by content hash
  5. Geo-coding: city/country lookup from text
  6. AI verification (optional, OpenRouter): verify high-severity claims are real current events
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

import feedparser  # type: ignore
import httpx

from riskometer.config import settings
from riskometer.engine.risk_calculator import classify_event_type, SEVERITY_MAP
from riskometer.ingestion.base import BaseIngestor
from riskometer.models.event import RawEvent

logger = logging.getLogger(__name__)

# ── RSS Sources — tiered by credibility ────────────────────────────────────
RSS_SOURCES = [
    # Tier 1: Wire services / government broadcasters (highest credibility)
    {"name": "rss_reuters", "url": "https://feeds.reuters.com/reuters/worldNews", "credibility": 1.0},
    {"name": "rss_ap", "url": "https://feeds.apnews.com/rss/apf-intlnews", "credibility": 1.0},
    {"name": "rss_bbc_world", "url": "https://feeds.bbci.co.uk/news/world/rss.xml", "credibility": 0.95},
    {"name": "rss_bbc_middle_east", "url": "https://feeds.bbci.co.uk/news/world/middle_east/rss.xml", "credibility": 0.95},
    {"name": "rss_aljazeera", "url": "https://www.aljazeera.com/xml/rss/all.xml", "credibility": 0.90},
    {"name": "rss_cnn_world", "url": "https://rss.cnn.com/rss/edition_world.rss", "credibility": 0.90},
    {"name": "rss_guardian_world", "url": "https://www.theguardian.com/world/rss", "credibility": 0.88},

    # Tier 2: Broad regional broadsheets
    {"name": "rss_abc_au", "url": "https://www.abc.net.au/news/feed/51120/rss.xml", "credibility": 0.88},
    {"name": "rss_france24", "url": "https://www.france24.com/en/rss", "credibility": 0.88},
    {"name": "rss_dw", "url": "https://rss.dw.com/rdf/rss-en-all", "credibility": 0.88},
    {"name": "rss_dawn_pk", "url": "https://www.dawn.com/feeds/home", "credibility": 0.82},
    {"name": "rss_haaretz", "url": "https://www.haaretz.com/cmlink/1.628765", "credibility": 0.85},

    # Tier 3: Aggregators — lower weight, strict title-filter applied
    {"name": "rss_google_war", "url": "https://news.google.com/rss/search?q=war+conflict+military+attack&hl=en-US&gl=US&ceid=US:en", "credibility": 0.60},
    {"name": "rss_google_mea", "url": "https://news.google.com/rss/search?q=Middle+East+airstrike+missile&hl=en-US&gl=US&ceid=US:en", "credibility": 0.65},
    {"name": "rss_google_asia", "url": "https://news.google.com/rss/search?q=Asia+conflict+military+crisis&hl=en-US&gl=US&ceid=US:en", "credibility": 0.60},
]

# ── Noise blocklist — titles matching these are immediately rejected ─────────
# Pattern: any of these being present in the lowercase title triggers rejection
_NOISE_PATTERNS: list[str] = [
    # Sports
    "nfl", "nba", "mlb", "nhl", "epl", "premier league", "champions league",
    "world cup qualifier", "touchdown", "hat trick", "slam dunk", "playoffs",
    "championship game", "roster", "transfer fee", "fantasy team",
    # Entertainment / celebrity
    "box office", "trailer drops", "season finale", "album release", "music video",
    "celebrity", "oscars", "grammy", "emmy", "golden globes", "bafta",
    "reality show", "tv show", "streaming exclusive", "netflix",
    # Pure finance / markets (not risk-related)
    "quarterly earnings", "stock split", "ipo priced", "dividend declared",
    "hedge fund", "market cap", "earnings per share", "mutual fund",
    "crypto price", "bitcoin rally", "nft",
    # Lifestyle / tech product
    "iphone", "android update", "product launch", "software update", "firmware",
    "cooking recipe", "health tip", "workout", "diet plan",
    # Noise phrases
    "you won't believe", "shocking reveal", "goes viral", "this is why",
    "opinion:", "explainer:", "watch:", "listen:", "gallery:", "quiz:",
    "review: ", "recap:", "photos:", "vs.", " vs ",
]

# ── High-severity event types that trigger AI verification ───────────────────
_AI_VERIFY_TYPES = {"AIRSTRIKE", "WAR", "MISSILE_STRIKE", "EXPLOSION", "NAVAL_ATTACK", "DRONE_ATTACK"}

# ── Persistent cross-cycle deduplication ────────────────────────────────────
# Key: title hash → first_seen datetime. Prevents the same article from being
# ingested on every 20-minute RSS cycle (articles stay in feeds for 24-48h).
_seen_rss_hashes: dict[str, datetime] = {}

# ── City → (lat, lon) lookup ─────────────────────────────────────────────────
ALL_CITY_COORDS: dict[str, tuple[float, float]] = {
    # MEA
    "baghdad": (33.34, 44.40), "basra": (30.51, 47.82), "mosul": (36.34, 43.13),
    "erbil": (36.19, 44.01), "kirkuk": (35.46, 44.39), "riyadh": (24.69, 46.72),
    "jeddah": (21.49, 39.19), "mecca": (21.38, 39.83), "medina": (24.47, 39.61),
    "dhahran": (26.28, 50.12), "aramco": (26.28, 50.12), "tehran": (35.69, 51.39),
    "isfahan": (32.66, 51.68), "mashhad": (36.30, 59.61), "tabriz": (38.08, 46.29),
    "sana'a": (15.35, 44.21), "sanaa": (15.35, 44.21), "aden": (12.77, 45.04),
    "hodeidah": (14.80, 42.95), "hodeida": (14.80, 42.95), "marib": (15.46, 45.32),
    "damascus": (33.51, 36.29), "aleppo": (36.20, 37.16), "idlib": (35.93, 36.63),
    "deir ez-zor": (35.33, 40.14), "beirut": (33.89, 35.50), "tripoli lebanon": (34.44, 35.85),
    "sidon": (33.56, 35.37), "southern lebanon": (33.25, 35.50),
    "gaza": (31.51, 34.47), "rafah": (31.29, 34.25), "khan younis": (31.34, 34.31),
    "west bank": (31.95, 35.30), "ramallah": (31.90, 35.20), "jenin": (32.46, 35.30),
    "jerusalem": (31.77, 35.22), "tel aviv": (32.08, 34.78), "haifa": (32.82, 34.99),
    "amman": (31.96, 35.95), "kuwait city": (29.37, 47.98), "doha": (25.28, 51.53),
    "dubai": (25.20, 55.27), "abu dhabi": (24.47, 54.37), "muscat": (23.61, 58.59),
    "manama": (26.22, 50.58), "hormuz": (26.58, 56.27), "strait of hormuz": (26.58, 56.27),
    "red sea": (20.00, 38.00), "suez": (29.97, 32.54), "cairo": (30.04, 31.24),
    "sinai": (29.50, 33.82), "ankara": (39.92, 32.85), "istanbul": (41.01, 28.98),
    "kabul": (34.53, 69.17), "islamabad": (33.72, 73.06), "karachi": (24.86, 67.01),
    "peshawar": (34.01, 71.58), "lahore": (31.55, 74.34), "kandahar": (31.61, 65.71),
    "tripoli libya": (32.90, 13.18), "benghazi": (32.12, 20.07), "tunis": (36.82, 10.17),
    "khartoum": (15.55, 32.53), "addis ababa": (8.99, 38.76),

    # Europe
    "kyiv": (50.45, 30.52), "kharkiv": (49.99, 36.23), "mariupol": (47.10, 37.56),
    "zaporizhzhia": (47.84, 35.14), "odessa": (46.48, 30.73), "lviv": (49.84, 24.03),
    "moscow": (55.75, 37.62), "st petersburg": (59.95, 30.32), "minsk": (53.90, 27.57),
    "warsaw": (52.23, 21.01), "riga": (56.95, 24.11), "tallinn": (59.44, 24.75),
    "vilnius": (54.69, 25.28), "london": (51.51, -0.13), "paris": (48.85, 2.35),
    "berlin": (52.52, 13.41), "brussels": (50.85, 4.35), "amsterdam": (52.37, 4.90),
    "madrid": (40.42, -3.70), "lisbon": (38.72, -9.14), "rome": (41.90, 12.49),
    "athens": (37.98, 23.73), "belgrade": (44.82, 20.46), "bucharest": (44.44, 26.10),
    "stockholm": (59.33, 18.07), "oslo": (59.91, 10.75), "helsinki": (60.17, 24.94),
    "copenhagen": (55.68, 12.57), "vienna": (48.21, 16.37), "zurich": (47.38, 8.54),

    # East Asia
    "beijing": (39.91, 116.39), "shanghai": (31.23, 121.47), "shenzhen": (22.55, 114.05),
    "hong kong": (22.32, 114.17), "taipei": (25.03, 121.57), "kaohsiung": (22.63, 120.27),
    "pyongyang": (39.01, 125.75), "seoul": (37.57, 126.98), "busan": (35.10, 129.04),
    "tokyo": (35.68, 139.69), "osaka": (34.69, 135.50), "fukushima": (37.75, 140.47),
    "okinawa": (26.21, 127.68), "south china sea": (15.00, 115.00),

    # South Asia
    "new delhi": (28.61, 77.20), "mumbai": (19.08, 72.88), "kolkata": (22.57, 88.36),
    "chennai": (13.08, 80.27), "bangalore": (12.97, 77.59), "dhaka": (23.72, 90.41),
    "yangon": (16.87, 96.17), "naypyidaw": (19.75, 96.12),

    # Southeast Asia
    "bangkok": (13.75, 100.52), "singapore": (1.35, 103.82), "kuala lumpur": (3.15, 101.69),
    "jakarta": (-6.21, 106.85), "surabaya": (-7.25, 112.75), "manila": (14.60, 120.98),
    "ho chi minh": (10.82, 106.63), "hanoi": (21.03, 105.85), "phnom penh": (11.56, 104.92),
    "yangon myanmar": (16.87, 96.17), "naypyidaw myanmar": (19.75, 96.12),

    # Australia / Pacific
    "sydney": (-33.87, 151.21), "melbourne": (-37.81, 144.96), "brisbane": (-27.47, 153.03),
    "perth": (-31.95, 115.86), "adelaide": (-34.93, 138.60), "darwin": (-12.46, 130.84),
    "auckland": (-36.86, 174.77), "wellington": (-41.29, 174.78), "canberra": (-35.28, 149.13),

    # Americas
    "washington": (38.91, -77.04), "washington dc": (38.91, -77.04),
    "new york": (40.71, -74.01), "los angeles": (34.05, -118.24), "chicago": (41.88, -87.63),
    "houston": (29.76, -95.37), "miami": (25.77, -80.19), "dallas": (32.78, -96.80),
    "atlanta": (33.75, -84.39), "san francisco": (37.77, -122.42), "seattle": (47.61, -122.33),
    "toronto": (43.70, -79.42), "montreal": (45.51, -73.57), "vancouver": (49.25, -123.12),
    "ottawa": (45.42, -75.69), "mexico city": (19.43, -99.13), "guadalajara": (20.68, -103.35),
    "bogota": (4.71, -74.07), "medellin": (6.25, -75.57), "caracas": (10.48, -66.88),
    "lima": (-12.05, -77.03), "santiago": (-33.46, -70.65), "buenos aires": (-34.61, -58.38),
    "sao paulo": (-23.55, -46.63), "rio de janeiro": (-22.91, -43.17),
    "brasilia": (-15.78, -47.93), "manaus": (-3.10, -60.03),

    # Africa
    "lagos": (6.52, 3.38), "abuja": (9.06, 7.40), "nairobi": (-1.29, 36.82),
    "kinshasa": (-4.32, 15.32), "johannesburg": (-26.20, 28.04), "cape town": (-33.93, 18.42),
    "dar es salaam": (-6.79, 39.21), "kampala": (0.32, 32.58), "dakar": (14.72, -17.47),
    "accra": (5.56, -0.20), "bamako": (12.65, -8.00), "niamey": (13.51, 2.12),
    "mogadishu": (2.05, 45.34), "juba": (4.85, 31.60),

    # Central Asia / Caucasus
    "almaty": (43.24, 76.95), "nur-sultan": (51.18, 71.45), "astana": (51.18, 71.45),
    "tashkent": (41.30, 69.24), "tbilisi": (41.69, 44.83), "yerevan": (40.18, 44.51),
    "baku": (40.41, 49.87),
}


def _is_noise(title: str) -> bool:
    """Return True if the title matches a known noise pattern."""
    t = title.lower()
    return any(p in t for p in _NOISE_PATTERNS)


def _extract_coords_from_text(text: str) -> Optional[tuple[float, float]]:
    """Find lat/lon from city mentions in article text (longest match first)."""
    text_lower = text.lower()
    for city, coords in sorted(ALL_CITY_COORDS.items(), key=lambda x: -len(x[0])):
        if city in text_lower:
            return coords
    return None


def _entry_to_datetime(entry) -> Optional[datetime]:
    """Parse RSS entry published date."""
    for field in ("published", "updated"):
        val = getattr(entry, field, None)
        if val:
            try:
                return parsedate_to_datetime(val).astimezone(timezone.utc)
            except Exception:
                pass
    return None


async def _ai_verify_articles(
    articles: list[dict],
    api_key: str,
    model: str,
) -> dict[str, float]:
    """
    Call OpenRouter to verify high-severity news articles are real current events.
    Returns {content_hash: credibility_multiplier (0.0–1.0)}.
    Gracefully returns empty dict on any failure.
    """
    if not articles or not api_key:
        return {}

    # Build a compact batch prompt
    lines = []
    for i, art in enumerate(articles[:12], 1):  # max 12 per call
        lines.append(f'{i}. "{art["title"]}"')
    prompt = (
        "You are a geopolitical risk analyst. For each headline, determine if it describes "
        "a REAL, CURRENT security event (active armed conflict, attack, disaster, invasion, "
        "serious diplomatic crisis). NOT historical analysis, NOT metaphorical language, "
        "NOT sports/entertainment context.\n\n"
        "Headlines:\n" + "\n".join(lines) + "\n\n"
        "Respond with a JSON array only, one entry per headline: "
        '[{"real": true/false, "confidence": 0.0-1.0}]'
    )

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://geoshield.in",
                    "X-Title": "RiskOmeter",
                },
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 300,
                    "temperature": 0.1,
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"].strip()

            # Extract JSON array from response
            start = content.find("[")
            end = content.rfind("]") + 1
            if start == -1 or end == 0:
                return {}
            results = json.loads(content[start:end])

            multipliers: dict[str, float] = {}
            for i, result in enumerate(results):
                if i >= len(articles):
                    break
                h = articles[i]["hash"]
                if result.get("real", True):
                    multipliers[h] = min(1.0, 0.5 + result.get("confidence", 0.8) * 0.5)
                else:
                    multipliers[h] = max(0.0, result.get("confidence", 0.2) * 0.3)
            return multipliers

    except Exception as e:
        logger.debug(f"AI verify failed (using defaults): {e}")
        return {}


class RssIngestor(BaseIngestor):
    source_name = "rss"
    credibility = 0.9

    async def fetch(self) -> list[RawEvent]:
        global _seen_rss_hashes
        events: list[RawEvent] = []
        now = datetime.now(timezone.utc)

        # Prune hashes older than 48h from the persistent store
        _seen_rss_hashes = {
            h: t for h, t in _seen_rss_hashes.items()
            if (now - t).total_seconds() < 48 * 3600
        }

        expiry_cutoff = now - timedelta(days=settings.news_expiry_days)
        stale_count = 0
        noise_count = 0
        dedup_count = 0

        # Collect articles pending AI verification (high-severity, lower-credibility sources)
        ai_pending: list[dict] = []
        raw_events_by_hash: dict[str, RawEvent] = {}

        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            for source in RSS_SOURCES:
                try:
                    resp = await client.get(
                        source["url"],
                        headers={"User-Agent": "RiskOmeter/1.0 (geopolitical risk monitor; geoshield.in)"},
                    )
                    resp.raise_for_status()
                    feed = feedparser.parse(resp.text)
                    source_cred = source["credibility"]

                    for entry in feed.entries[:40]:
                        title = getattr(entry, "title", "").strip()
                        summary = getattr(entry, "summary", "").strip()
                        link = getattr(entry, "link", "")
                        full_text = f"{title} {summary}"

                        if not title or len(title) < 15:
                            continue

                        # ── Freshness ──────────────────────────────────────
                        event_at = _entry_to_datetime(entry)
                        if event_at and event_at < expiry_cutoff:
                            stale_count += 1
                            continue

                        # ── Noise filter ───────────────────────────────────
                        if _is_noise(title):
                            noise_count += 1
                            continue

                        # ── Signal check — title first, then full_text for trusted sources ─
                        title_event_type = classify_event_type(title)
                        if title_event_type == "UNKNOWN":
                            # High-credibility sources: allow full_text fallback
                            if source_cred >= 0.88:
                                title_event_type = classify_event_type(full_text)
                            if title_event_type == "UNKNOWN":
                                continue

                        # ── Dedup (persistent across cycles — same article stays 48h) ──
                        h = hashlib.md5(title[:200].encode()).hexdigest()
                        if h in _seen_rss_hashes:
                            dedup_count += 1
                            continue
                        _seen_rss_hashes[h] = now

                        # ── Geo-coding ─────────────────────────────────────
                        coords = _extract_coords_from_text(full_text)
                        lat = coords[0] if coords else None
                        lon = coords[1] if coords else None

                        severity = SEVERITY_MAP.get(title_event_type, 1.0)

                        raw = {"source_name": source["name"], "entry_title": title}
                        ev = RawEvent(
                            source=source["name"],
                            event_type=title_event_type,
                            severity=severity,
                            credibility=source_cred,
                            lat=lat,
                            lon=lon,
                            title=title[:500],
                            description=summary[:1000],
                            url=link,
                            raw_data=json.dumps(raw),
                            event_at=event_at,
                        )
                        ev = self.prepare_event(ev)

                        # Flag high-severity articles from aggregators for AI check
                        needs_ai = (
                            title_event_type in _AI_VERIFY_TYPES
                            and source_cred < 0.80
                            and settings.open_router_key
                        )
                        if needs_ai:
                            ai_pending.append({"hash": h, "title": title})
                            raw_events_by_hash[h] = ev

                        events.append(ev)

                except Exception as e:
                    logger.warning(f"RSS {source['name']}: fetch failed — {e}")
                    continue

        # ── AI verification pass (non-blocking) ──────────────────────────────
        if ai_pending and settings.open_router_key:
            ai_results = await _ai_verify_articles(
                ai_pending,
                settings.open_router_key,
                settings.open_router_model,
            )
            # Apply credibility adjustments to flagged events
            for ev in events:
                content_hash = hashlib.md5(ev.title[:200].encode()).hexdigest()
                if content_hash in ai_results:
                    multiplier = ai_results[content_hash]
                    ev.credibility = round(ev.credibility * multiplier, 3)
                    if multiplier < 0.3:
                        logger.debug(f"AI filter: low credibility ({multiplier:.2f}) for: {ev.title[:80]}")

            # Drop articles the AI flagged as non-events (credibility < 0.1)
            before = len(events)
            events = [e for e in events if e.credibility >= 0.1]
            dropped = before - len(events)
            if dropped:
                logger.info(f"AI filter: dropped {dropped} likely-noise articles")

        logger.info(
            f"RSS: {len(events)} events accepted "
            f"({stale_count} stale, {noise_count} noise, "
            f"{dedup_count} dedup-skipped, {len(ai_pending)} AI-verified)"
        )
        return events
