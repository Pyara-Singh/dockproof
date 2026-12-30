import asyncio

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from dockproof.database import get_session
from dockproof.release_models import Project
from dockproof.releases import PROJECT_ID, worker_is_online

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/status")
async def system_status(request: Request, db: AsyncSession = Depends(get_session)) -> dict:
    """Expose component health without disclosing project or worker identifiers."""
    enabled = request.app.state.settings.release_provider != "off"
    worker = "unknown" if enabled else "disabled"
    try:
        async with asyncio.timeout(3):
            if enabled:
                seen = await db.scalar(select(Project.worker_seen).where(Project.id == PROJECT_ID))
                worker = "online" if worker_is_online(seen) else "offline"
            else:
                await db.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError, TimeoutError):
        return {"api": "online", "database": "unavailable", "release_worker": worker}
    return {"api": "online", "database": "online", "release_worker": worker}


@router.get("/policies")
async def policy_status(request: Request) -> dict:
    """Expose operational safeguards without exposing any credential or secret."""
    settings = request.app.state.settings
    hosted = settings.app_mode == "hosted"
    backend = "disabled" if hosted else settings.sandbox_backend
    return {
        "app_mode": settings.app_mode,
        "environment": settings.environment,
        "review": {
            "human_approval_required": True,
            "blocked_reviews_can_be_approved": False,
            "github_evidence_comments_enabled": settings.github_comments_enabled,
            "webhook_signature_required": bool(settings.github_webhook_secret),
        },
        "execution": {
            "backend": backend,
            "network_access": "disabled in Docker sandbox" if backend == "docker" else None,
            "local_execution_enabled": backend == "local" and settings.allow_local_execution,
            "timeout_seconds": settings.sandbox_timeout_seconds,
        },
        "coding_agent": {
            "enabled": not hosted and settings.coding_agent_enabled,
            "remote_push_enabled": not hosted
            and settings.coding_agent_enabled
            and settings.coding_auto_push,
            "maximum_proposed_files": settings.coding_max_files,
            "requires_clean_repository": True,
        },
    }
