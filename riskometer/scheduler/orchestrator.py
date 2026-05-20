"""
APScheduler orchestrator — periodic ingestion + risk recalculation.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from riskometer.config import settings

logger = logging.getLogger(__name__)

_last_ingest: dict[str, datetime] = {}


def _run_async(coro) -> None:
    """Run an async coroutine from a sync scheduler thread."""
    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(coro)
    finally:
        loop.close()


async def run_all_ingestion() -> None:
    """Run all ingestion sources, geo-verify, then recalculate risk."""
    from riskometer.ingestion.gdelt import GdeltIngestor
    from riskometer.ingestion.usgs import UsgsIngestor
    from riskometer.ingestion.nasa_firms import NasaFirmsIngestor
    from riskometer.ingestion.rss import RssIngestor
    from riskometer.engine.risk_calculator import recalculate_all_regions
    from riskometer.engine.geo_verifier import verify_and_filter
    from riskometer.engine.region_grid import REGION_MAP
    from riskometer.storage import get_session

    ingestors = [
        GdeltIngestor(),
        UsgsIngestor(),
        NasaFirmsIngestor(),
        RssIngestor(),
    ]

    all_events = []
    for ingestor in ingestors:
        try:
            evs = await ingestor.fetch()
            all_events.extend(evs)
            logger.info(f"  ✅ {ingestor.source_name}: {len(evs)} events")
        except Exception as e:
            logger.error(f"  ❌ {ingestor.source_name}: {e}")

    # ── Geo-relevance authentication layer ─────────────────────────────────
    # Filters out events mis-assigned to wrong region (e.g. "Indians killed in Russia"
    # assigned to New Delhi). Runs async AI verification in parallel batches.
    all_events = await verify_and_filter(all_events, REGION_MAP)

    # Persist verified events
    with get_session() as session:
        for ev in all_events:
            session.add(ev)
        session.commit()
        logger.info(f"Persisted {len(all_events)} geo-verified events to DB")

        # Recalculate risk scores
        recalculate_all_regions(session)

        # AI validation — assess whether computed scores are genuine
        from riskometer.engine.risk_validator import validate_risk_scores
        await validate_risk_scores(session)

    _last_ingest["all"] = datetime.utcnow()
    logger.info(f"Ingest cycle complete — {len(all_events)} verified events")


async def _gdelt_job() -> None:
    from riskometer.ingestion.gdelt import GdeltIngestor
    from riskometer.engine.risk_calculator import recalculate_all_regions
    from riskometer.engine.geo_verifier import verify_and_filter
    from riskometer.engine.risk_validator import validate_risk_scores
    from riskometer.engine.region_grid import REGION_MAP
    from riskometer.storage import get_session
    evs = await GdeltIngestor().fetch()
    evs = await verify_and_filter(evs, REGION_MAP)
    with get_session() as session:
        for ev in evs:
            session.add(ev)
        session.commit()
        recalculate_all_regions(session)
        await validate_risk_scores(session)
    _last_ingest["gdelt"] = datetime.utcnow()


async def _usgs_job() -> None:
    from riskometer.ingestion.usgs import UsgsIngestor
    from riskometer.engine.risk_calculator import recalculate_all_regions
    from riskometer.storage import get_session
    evs = await UsgsIngestor().fetch()  # USGS coords are precise — skip geo verify
    with get_session() as session:
        for ev in evs:
            session.add(ev)
        session.commit()
        recalculate_all_regions(session)
    _last_ingest["usgs"] = datetime.utcnow()


async def _rss_job() -> None:
    from riskometer.ingestion.rss import RssIngestor
    from riskometer.engine.risk_calculator import recalculate_all_regions
    from riskometer.engine.geo_verifier import verify_and_filter
    from riskometer.engine.risk_validator import validate_risk_scores
    from riskometer.engine.region_grid import REGION_MAP
    from riskometer.storage import get_session
    evs = await RssIngestor().fetch()
    evs = await verify_and_filter(evs, REGION_MAP)
    with get_session() as session:
        for ev in evs:
            session.add(ev)
        session.commit()
        recalculate_all_regions(session)
        await validate_risk_scores(session)
    _last_ingest["rss"] = datetime.utcnow()


async def _cleanup_job() -> None:
    """Remove events older than 72h — keep more history for trend analysis."""
    from datetime import timedelta, timezone
    from sqlmodel import delete
    from riskometer.models.event import RawEvent
    from riskometer.storage import get_session
    cutoff = datetime.now(timezone.utc) - timedelta(hours=72)
    with get_session() as session:
        session.exec(delete(RawEvent).where(RawEvent.ingested_at < cutoff))
        session.commit()
    logger.info("Cleaned up events older than 72h")


def start_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="UTC")

    scheduler.add_job(
        lambda: _run_async(_gdelt_job()),
        trigger=IntervalTrigger(minutes=settings.gdelt_interval_minutes),
        id="gdelt_ingest",
        name="GDELT Ingestion",
        max_instances=1,
    )
    scheduler.add_job(
        lambda: _run_async(_usgs_job()),
        trigger=IntervalTrigger(minutes=settings.usgs_interval_minutes),
        id="usgs_ingest",
        name="USGS Earthquake Ingestion",
        max_instances=1,
    )
    scheduler.add_job(
        lambda: _run_async(_rss_job()),
        trigger=IntervalTrigger(minutes=settings.rss_interval_minutes),
        id="rss_ingest",
        name="RSS News Ingestion",
        max_instances=1,
    )
    scheduler.add_job(
        lambda: _run_async(_cleanup_job()),
        trigger=IntervalTrigger(hours=settings.cleanup_interval_hours),
        id="cleanup",
        name="Event Cleanup",
        max_instances=1,
    )

    scheduler.start()
    logger.info(
        f"Scheduler started — GDELT:{settings.gdelt_interval_minutes}m, "
        f"USGS:{settings.usgs_interval_minutes}m, "
        f"RSS:{settings.rss_interval_minutes}m"
    )
    return scheduler


def get_last_ingest_times() -> dict[str, str]:
    return {k: v.isoformat() for k, v in _last_ingest.items()}
