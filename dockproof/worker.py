import asyncio

import httpx
import structlog

from dockproof.config import get_settings
from dockproof.database import create_schema, dispose_engine
from dockproof.events import KafkaReviewQueue
from dockproof.orchestrator import ReviewOrchestrator
from dockproof.release_providers import Providers
from dockproof.release_worker import ReleaseWorker
from dockproof.releases import register_project


async def run_worker() -> None:
    settings = get_settings()
    if settings.release_provider != "off":
        if settings.release_provider == "render" and not (settings.render_api_key and settings.github_token):
            raise RuntimeError("The release worker requires GitHub and Render credentials")
        if settings.app_mode == "local":
            await create_schema()
        await register_project(settings)
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                worker = ReleaseWorker(settings, Providers(settings, client, worker=True))
                while True:
                    try:
                        if not await worker.run_once():
                            await asyncio.sleep(2)
                    except Exception as exc:
                        structlog.get_logger().warning("release_worker_error", error_type=type(exc).__name__)
                        await asyncio.sleep(5)
        finally:
            await dispose_engine()
        return
    if settings.queue_backend != "kafka":
        raise RuntimeError("Worker requires DOCKPROOF_QUEUE_BACKEND=kafka")
    await create_schema()
    queue = KafkaReviewQueue(settings)
    orchestrator = ReviewOrchestrator(settings)
    try:
        async for review_id in queue.consume():
            await orchestrator.run(review_id)
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(run_worker())
