"""LocalAgentUI backend entry point with logging configured before app import."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

from backend.core.logging_config import configure_logging


def main() -> None:
    configure_logging()
    import uvicorn

    # Uvicorn's built-in access logger is disabled; RequestContextMiddleware
    # writes structured access events with correlation identifiers.
    uvicorn.run(
        "backend.main:app",
        host=os.getenv("LOCAL_AGENT_HOST", "127.0.0.1"),
        port=int(os.getenv("LOCAL_AGENT_PORT", "8000")),
        log_config=None,
        log_level=None,
        access_log=False,
        workers=1,
    )


if __name__ == "__main__":
    main()
