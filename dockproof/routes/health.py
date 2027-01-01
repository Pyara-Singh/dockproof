import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from dockproof import __version__
from dockproof.database import get_session
from dockproof.schemas import HealthRead

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthRead)
async def health(request: Request) -> HealthRead:
    return HealthRead(version=__version__, environment=request.app.state.settings.environment)


@router.get("/ready")
async def readiness(db: AsyncSession = Depends(get_session)) -> dict:
    try:
        async with asyncio.timeout(3):
            await db.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError, TimeoutError):
        raise HTTPException(503, detail={"code": "database_unavailable"}) from None
    return {"status": "ready"}
