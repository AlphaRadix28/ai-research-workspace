"""Background ingestion worker (Phase 1 idle stub; polling begins in Phase 4)."""

from __future__ import annotations

import asyncio
import logging
import signal

from app.config import get_settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("workspace.worker")


async def run_idle_worker(poll_interval_sec: float = 5.0) -> None:
    """Keep worker container healthy until job polling is wired."""
    settings = get_settings()
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    logger.info(
        "Worker idle stub started (batch_pages=%s, embed_model=%s). Waiting for shutdown...",
        settings.ingest_batch_pages,
        settings.embed_model,
    )
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_interval_sec)
        except TimeoutError:
            continue
    logger.info("Worker idle stub stopped cleanly.")


def main() -> None:
    asyncio.run(run_idle_worker())


if __name__ == "__main__":
    main()
