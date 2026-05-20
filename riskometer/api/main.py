"""FastAPI main app — REST API + dashboard static serving."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from riskometer.api.routes import events, health, override, regions
from riskometer.config import settings
from riskometer.engine.risk_calculator import recalculate_all_regions
from riskometer.engine.region_grid import REGION_MAP
from riskometer.models.region import RegionRisk
from riskometer.storage import create_db_and_tables, get_session

logger = logging.getLogger(__name__)

DASHBOARD_DIR = Path(__file__).parent.parent / "dashboard"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: init DB, seed regions, run initial ingest."""
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logger.info("🚀 RiskOmeter starting up...")
    create_db_and_tables()
    _seed_regions()

    # Start scheduler in background
    from riskometer.scheduler.orchestrator import start_scheduler
    scheduler = start_scheduler()

    # Run initial ingestion immediately on startup
    asyncio.create_task(_initial_ingest())
    yield
    scheduler.shutdown(wait=False)
    logger.info("RiskOmeter shut down.")


def _seed_regions() -> None:
    """Ensure all regions exist in DB (even before first events)."""
    import json
    with get_session() as session:
        for region_id, rd in REGION_MAP.items():
            existing = session.get(RegionRisk, region_id)
            if not existing:
                rr = RegionRisk(
                    region_id=region_id,
                    name=rd.name,
                    lat=rd.lat,
                    lon=rd.lon,
                    cloud_regions=json.dumps(rd.cloud_regions),
                    is_mea=rd.is_mea,
                )
                session.add(rr)
        session.commit()
    logger.info(f"Seeded {len(REGION_MAP)} regions")


async def _initial_ingest() -> None:
    """Run 3 rapid warmup rounds at startup so the deployed DB isn't empty.
    GDELT deduplicates by URL, so it only fetches when a new file is available.
    RSS/USGS/FIRMS can fetch fresh data each round.
    """
    from riskometer.scheduler.orchestrator import run_all_ingestion
    await asyncio.sleep(2)
    await run_all_ingestion()
    logger.info("Warmup round 1/3 complete")
    await asyncio.sleep(300)   # 5 minutes
    await run_all_ingestion()
    logger.info("Warmup round 2/3 complete")
    await asyncio.sleep(300)   # 5 minutes
    await run_all_ingestion()
    logger.info("Warmup round 3/3 complete — handing off to scheduler")


app = FastAPI(
    title="RiskOmeter",
    description="Global Geopolitical Risk Engine — Middle East War Scenario Monitor",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# REST routes
app.include_router(regions.router, prefix="/api")
app.include_router(events.router, prefix="/api")
app.include_router(health.router, prefix="/api")
app.include_router(override.router, prefix="/api")

# Serve dashboard as static
if DASHBOARD_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(DASHBOARD_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    async def dashboard_root():
        return FileResponse(str(DASHBOARD_DIR / "index.html"))
