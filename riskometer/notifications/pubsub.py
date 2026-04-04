"""
GCP Pub/Sub Publisher — risk level change notifications.

Publishes one message per affected cloud region whenever a risk level changes.
Supports two auth modes (checked in order):
  1. GCP_SA_JSON env var — full JSON string (ideal for Docker/App Runner)
  2. GOOGLE_APPLICATION_CREDENTIALS env var — path to SA JSON file

Message schema (per cloud region):
  {
    "region_id":          "MEA-IRN",
    "region_name":        "Iran",
    "cloud_provider":     "aws",
    "id":                 "me-central-1",
    "previous_risk_level":"R3",
    "current_risk_level": "R5",
    "time":               "2026-03-29T12:00:00Z",
    "status_change":      true
  }

To disable silently set GCP_PUBSUB_ENABLED=false in .env.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

# Thread-local publisher cache (PublisherClient is thread-safe but creation is heavy)
_publisher = None
_publisher_lock = threading.Lock()


def _get_publisher():
    """Lazily init and cache the Pub/Sub publisher client."""
    global _publisher
    if _publisher is not None:
        return _publisher

    with _publisher_lock:
        if _publisher is not None:
            return _publisher
        try:
            from google.cloud import pubsub_v1
            from google.oauth2 import service_account

            # Auth mode 1: JSON string in env var (cloud-friendly)
            sa_json = os.environ.get("GCP_SA_JSON", "").strip()
            if sa_json:
                sa_info = json.loads(sa_json)
                creds = service_account.Credentials.from_service_account_info(
                    sa_info,
                    scopes=["https://www.googleapis.com/auth/pubsub"],
                )
                _publisher = pubsub_v1.PublisherClient(credentials=creds)
                logger.info("Pub/Sub: authenticated via GCP_SA_JSON env var")
                return _publisher

            # Auth mode 2: Path to key file
            sa_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
            if sa_path and os.path.exists(sa_path):
                creds = service_account.Credentials.from_service_account_file(
                    sa_path,
                    scopes=["https://www.googleapis.com/auth/pubsub"],
                )
                _publisher = pubsub_v1.PublisherClient(credentials=creds)
                logger.info(f"Pub/Sub: authenticated via key file {sa_path}")
                return _publisher

            logger.warning(
                "Pub/Sub: no credentials found. "
                "Set GCP_SA_JSON or GOOGLE_APPLICATION_CREDENTIALS."
            )
            return None
        except Exception as e:
            logger.error(f"Pub/Sub: failed to init publisher — {e}")
            return None


def publish_risk_change(
    *,
    region_id: str,
    region_name: str,
    cloud_regions: list[str],  # e.g. ["aws:me-central-1", "gcp:me-central1"]
    previous_risk_level: str,
    current_risk_level: str,
    project_id: str,
    topic_id: str,
) -> None:
    """
    Publish one Pub/Sub message per affected cloud region.
    Fire-and-forget — errors are logged, never raised.
    """
    if previous_risk_level == current_risk_level:
        return  # No change — nothing to publish

    publisher = _get_publisher()
    if publisher is None:
        return

    topic_path = publisher.topic_path(project_id, topic_id)
    now = datetime.now(timezone.utc).isoformat()

    for cr in cloud_regions:
        try:
            # cr format: "aws:me-central-1" or just "me-central-1"
            if ":" in cr:
                cloud_provider, cloud_id = cr.split(":", 1)
            else:
                cloud_provider, cloud_id = "unknown", cr

            payload = {
                "region_id": region_id,
                "region_name": region_name,
                "cloud_provider": cloud_provider,
                "id": cloud_id,
                "previous_risk_level": previous_risk_level,
                "current_risk_level": current_risk_level,
                "time": now,
                "status_change": True,
            }

            data = json.dumps(payload).encode("utf-8")
            future = publisher.publish(
                topic_path,
                data,
                # Pub/Sub message attributes for server-side filtering
                region_id=region_id,
                cloud_provider=cloud_provider,
                current_risk_level=current_risk_level,
                previous_risk_level=previous_risk_level,
            )
            msg_id = future.result(timeout=10)
            logger.info(
                f"Pub/Sub ✓ [{cloud_provider}:{cloud_id}] "
                f"{previous_risk_level}→{current_risk_level} | msg_id={msg_id}"
            )
        except Exception as e:
            logger.error(
                f"Pub/Sub ✗ [{cr}] {previous_risk_level}→{current_risk_level}: {e}"
            )
