"""Storage layer — SQLite database setup via SQLModel."""
from __future__ import annotations

from sqlmodel import Session, SQLModel, create_engine

from riskometer.config import settings
from riskometer.models.event import RawEvent  # noqa: F401 — registers table
from riskometer.models.region import RegionRisk  # noqa: F401
from riskometer.models.alert import Alert  # noqa: F401

engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False},  # SQLite threading
    echo=False,
)


def create_db_and_tables() -> None:
    """Create all tables if they don't exist, and apply lightweight migrations."""
    from sqlalchemy import text
    SQLModel.metadata.create_all(engine)
    # Graceful migration: add new columns to existing tables (SQLite doesn't auto-add)
    _migrations = [
        "ALTER TABLE region_risk ADD COLUMN override_locked_until DATETIME",
    ]
    with engine.connect() as conn:
        for stmt in _migrations:
            try:
                conn.execute(text(stmt))
                conn.commit()
            except Exception:
                pass  # Column already exists


def get_session() -> Session:
    """Return a new database session."""
    return Session(engine)
