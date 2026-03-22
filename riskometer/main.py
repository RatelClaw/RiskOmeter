"""Main entrypoint — starts the RiskOmeter server."""
from __future__ import annotations

import uvicorn
from riskometer.config import settings


def main() -> None:
    uvicorn.run(
        "riskometer.api.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=False,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
