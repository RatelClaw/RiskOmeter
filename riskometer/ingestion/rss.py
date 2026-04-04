"""
RSS News Feed Ingestor — BBC, Reuters, Al Jazeera, AP, Guardian, Yahoo, Google News and more.
Uses feedparser (no API key needed).
Priority focus on Middle East conflict keywords.
Articles older than NEWS_EXPIRY_DAYS (.env) are skipped.
"""
from __future__ import annotations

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

# RSS feeds and their credibility weights
RSS_SOURCES = [
    # ── Tier 1: High-credibility wire/broadsheet ────────────────────────────
    {
        "name": "rss_reuters",
        "url": "https://feeds.reuters.com/reuters/worldNews",
        "credibility": 1.0,
    },
    {
        "name": "rss_ap",
        "url": "https://rsshub.app/ap/topics/apf-intlnews",
        "credibility": 1.0,
    },
    {
        "name": "rss_bbc_world",
        "url": "https://feeds.bbci.co.uk/news/world/rss.xml",
        "credibility": 0.9,
    },
    {
        "name": "rss_bbc_middle_east",
        "url": "https://feeds.bbci.co.uk/news/world/middle_east/rss.xml",
        "credibility": 0.95,  # Higher weight — directly MEA-relevant
    },
    {
        "name": "rss_aljazeera",
        "url": "https://www.aljazeera.com/xml/rss/all.xml",
        "credibility": 0.9,
    },
    {
        "name": "rss_guardian_world",
        "url": "https://www.theguardian.com/world/rss",
        "credibility": 0.85,
    },
    # ── Tier 2: Broad aggregators ────────────────────────────────────────────
    {
        "name": "rss_yahoo_finance",
        "url": "https://finance.yahoo.com/news/rssindex",
        "credibility": 0.75,  # Finance desk — picks up sanctions, oil, conflict
    },
    {
        "name": "rss_google_war",
        "url": "https://news.google.com/rss/search?q=war+conflict+military&hl=en-US&gl=US&ceid=US:en",
        "credibility": 0.7,  # Aggregator — lower credibility
    },
    {
        "name": "rss_google_mea",
        "url": "https://news.google.com/rss/search?q=Middle+East+conflict+attack&hl=en-US&gl=US&ceid=US:en",
        "credibility": 0.75,
    },
    {
        "name": "rss_google_iran",
        "url": "https://news.google.com/rss/search?q=Iran+sanctions+military&hl=en-US&gl=US&ceid=US:en",
        "credibility": 0.7,
    },
]

# MEA city → (lat, lon) lookup for fast geo-tagging from text
MEA_CITY_COORDS: dict[str, tuple[float, float]] = {
    "baghdad": (33.34, 44.40),
    "basra": (30.51, 47.82),
    "mosul": (36.34, 43.13),
    "erbil": (36.19, 44.01),
    "kirkuk": (35.46, 44.39),
    "riyadh": (24.69, 46.72),
    "jeddah": (21.49, 39.19),
    "mecca": (21.38, 39.83),
    "medina": (24.47, 39.61),
    "dhahran": (26.28, 50.12),
    "aramco": (26.28, 50.12),
    "tehran": (35.69, 51.39),
    "isfahan": (32.66, 51.68),
    "mashhad": (36.30, 59.61),
    "tabriz": (38.08, 46.29),
    "sana'a": (15.35, 44.21),
    "sanaa": (15.35, 44.21),
    "aden": (12.77, 45.04),
    "hodeidah": (14.80, 42.95),
    "hodeida": (14.80, 42.95),
    "marib": (15.46, 45.32),
    "damascus": (33.51, 36.29),
    "aleppo": (36.20, 37.16),
    "idlib": (35.93, 36.63),
    "deir ez-zor": (35.33, 40.14),
    "beirut": (33.89, 35.50),
    "tripoli": (34.44, 35.85),
    "sidon": (33.56, 35.37),
    "southern lebanon": (33.25, 35.50),
    "gaza": (31.51, 34.47),
    "rafah": (31.29, 34.25),
    "khan younis": (31.34, 34.31),
    "west bank": (31.95, 35.30),
    "ramallah": (31.90, 35.20),
    "jenin": (32.46, 35.30),
    "jerusalem": (31.77, 35.22),
    "tel aviv": (32.08, 34.78),
    "haifa": (32.82, 34.99),
    "amman": (31.96, 35.95),
    "zarqa": (32.07, 36.09),
    "kuwait": (29.37, 47.98),
    "doha": (25.28, 51.53),
    "dubai": (25.20, 55.27),
    "abu dhabi": (24.47, 54.37),
    "muscat": (23.61, 58.59),
    "manama": (26.22, 50.58),
    "hormuz": (26.58, 56.27),
    "strait of hormuz": (26.58, 56.27),
    "red sea": (20.00, 38.00),
    "suez": (29.97, 32.54),
    "cairo": (30.04, 31.24),
    "sinai": (29.50, 33.82),
    "ankara": (39.92, 32.85),
    "istanbul": (41.01, 28.98),
    "kabul": (34.53, 69.17),
    "islamabad": (33.72, 73.06),
    "karachi": (24.86, 67.01),
}

GLOBAL_CITY_COORDS: dict[str, tuple[float, float]] = {
    "kyiv": (50.45, 30.52),
    "moscow": (55.75, 37.62),
    "beijing": (39.91, 116.39),
    "taipei": (25.03, 121.57),
    "pyongyang": (39.01, 125.75),
    "seoul": (37.57, 126.98),
    "washington": (38.91, -77.04),
    "new york": (40.71, -74.01),
    "london": (51.51, -0.13),
    "paris": (48.85, 2.35),
    "berlin": (52.52, 13.41),
}

ALL_CITY_COORDS = {**MEA_CITY_COORDS, **GLOBAL_CITY_COORDS}


def _extract_coords_from_text(text: str) -> Optional[tuple[float, float]]:
    """Find lat/lon from city mentions in article text."""
    text_lower = text.lower()
    # Longer names first to avoid partial matches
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


class RssIngestor(BaseIngestor):
    source_name = "rss"
    credibility = 0.9

    async def fetch(self) -> list[RawEvent]:
        events: list[RawEvent] = []
        seen_hashes: set[str] = set()

        # Freshness cutoff — drop articles older than NEWS_EXPIRY_DAYS
        expiry_cutoff = datetime.now(timezone.utc) - timedelta(days=settings.news_expiry_days)
        stale_count = 0

        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            for source in RSS_SOURCES:
                try:
                    resp = await client.get(
                        source["url"],
                        headers={"User-Agent": "RiskOmeter/1.0 (geopolitical risk monitor)"},
                    )
                    resp.raise_for_status()
                    feed = feedparser.parse(resp.text)
                    source_cred = source["credibility"]

                    for entry in feed.entries[:40]:  # Up to 40 per feed
                        title = getattr(entry, "title", "")
                        summary = getattr(entry, "summary", "")
                        link = getattr(entry, "link", "")
                        full_text = f"{title} {summary}"

                        # ── Freshness filter ──────────────────────────────
                        event_at = _entry_to_datetime(entry)
                        if event_at and event_at < expiry_cutoff:
                            stale_count += 1
                            continue  # Skip old news

                        # ── Dedup ─────────────────────────────────────────
                        h = hashlib.md5(full_text[:200].encode()).hexdigest()
                        if h in seen_hashes:
                            continue
                        seen_hashes.add(h)

                        event_type = classify_event_type(full_text)
                        # Only emit events that have some risk signal
                        if event_type == "UNKNOWN":
                            continue

                        # ── Geo-coding ────────────────────────────────────
                        coords = _extract_coords_from_text(full_text)
                        lat = coords[0] if coords else None
                        lon = coords[1] if coords else None

                        raw = {
                            "source_name": source["name"],
                            "feed_title": feed.feed.get("title", ""),
                            "entry_title": title,
                        }

                        severity = SEVERITY_MAP.get(event_type, 1.0)

                        ev = RawEvent(
                            source=source["name"],
                            event_type=event_type,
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
                        events.append(ev)

                except Exception as e:
                    logger.warning(f"RSS {source['name']}: fetch failed — {e}")
                    continue

        logger.info(
            f"RSS: Fetched {len(events)} news events "
            f"({stale_count} stale articles skipped, cutoff={settings.news_expiry_days}d)"
        )
        return events
