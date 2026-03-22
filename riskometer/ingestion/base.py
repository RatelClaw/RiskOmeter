"""Base ingestor interface."""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import Any

from riskometer.engine.region_grid import get_region_for_coords
from riskometer.models.event import RawEvent

logger = logging.getLogger(__name__)

# List of MEA keywords for is_mea flag
MEA_KEYWORDS = [
    "iraq", "saudi", "iran", "yemen", "syria", "lebanon", "gaza", "west bank",
    "houthi", "hezbollah", "hamas", "irgc", "idf", "riyadh", "baghdad",
    "tehran", "beirut", "sana'a", "sanaa", "rafah", "hormuz", "aramco",
    "jordan", "kuwait", "bahrain", "oman", "uae", "qatar", "israel",
    "red sea", "suez", "sinai", "mosul", "aleppo", "idlib", "fallujah",
    "palestine", "lebanese", "yemeni", "iraqi", "iranian", "syrian",
]


class BaseIngestor(ABC):
    """Abstract base for all data source ingestion modules."""

    source_name: str = "unknown"
    credibility: float = 0.8  # Override in subclasses

    @abstractmethod
    async def fetch(self) -> list[RawEvent]:
        """Fetch and parse raw events from the data source."""
        ...

    def _is_mea(self, text: str) -> bool:
        """Check if event text mentions MEA region."""
        text_lower = text.lower()
        return any(kw in text_lower for kw in MEA_KEYWORDS)

    def _assign_region(self, event: RawEvent) -> RawEvent:
        """Assign region_id to event based on coordinates."""
        if event.lat is not None and event.lon is not None:
            region = get_region_for_coords(event.lat, event.lon)
            if region:
                event.region_id = region.region_id
        return event

    def _mark_mea(self, event: RawEvent) -> RawEvent:
        """Set is_mea flag if event is MEA-related."""
        text = f"{event.title} {event.description}"
        event.is_mea = self._is_mea(text) or (
            event.region_id is not None and event.region_id.startswith("MEA-")
        )
        return event

    def prepare_event(self, event: RawEvent) -> RawEvent:
        """Assign region and MEA flag to an event."""
        event = self._assign_region(event)
        event = self._mark_mea(event)
        return event
