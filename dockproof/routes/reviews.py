import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from dockproof.database import SessionFactory, get_session
from dockproof.demo import DEMO_DATA
from dockproof.events import KafkaReviewQueue
from dockproof.models import Decision, ReviewStatus, utcnow
from dockproof.release_models import Delivery, ReviewSnapshot
from dockproof.releases import conflict, lock_project, queue
from dockproof.repository import (
    create_review,
    get_review,
    list_reviews,
    save_human_decision,
    upsert_pull_request,
)
from dockproof.routes.auth import hosted_access, member, reviewer
from dockproof.schemas import (
    DemoReviewCreate,
    HumanDecisionCreate,
    ReviewList,
    ReviewRead,
)

router = APIRouter(prefix="/reviews", tags=["reviews"], dependencies=[Depends(hosted_access)])


async def dispatch_review(
    request: Request, background_tasks: BackgroundTasks, review_id: str
) -> None:
    settings = request.app.state.settings
    if settings.queue_backend == "kafka":
        await KafkaReviewQueue(settings).publish(review_id)
    else:
        background_tasks.add_task(request.app.state.orchestrator.run, review_id)


@router.get("", response_model=ReviewList)
async def reviews_index(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    q: str = Query(default="", max_length=150),
    session: AsyncSession = Depends(get_session),
) -> ReviewList:
    items, total = await list_reviews(session, limit=limit, offset=offset, search=q.strip())
    return ReviewList(items=[ReviewRead.model_validate(item) for item in items], total=total)


@router.get("/{review_id}", response_model=ReviewRead)
async def review_show(
    review_id: str,
    session: AsyncSession = Depends(get_session),
) -> ReviewRead:
    review = await get_review(session, review_id)
    if review is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review not found")
    return ReviewRead.model_validate(review)


@router.post("/demo", response_model=ReviewRead, status_code=status.HTTP_202_ACCEPTED)
async def create_demo_review(
    payload: DemoReviewCreate,
    request: Request,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> ReviewRead:
    pull_request = await upsert_pull_request(session, DEMO_DATA[payload.scenario])
    review = await create_review(session, pull_request)
    await dispatch_review(request, background_tasks, review.id)
    loaded = await get_review(session, review.id)
    if loaded is None:
        raise HTTPException(status_code=500, detail="Review could not be created")
    return ReviewRead.model_validate(loaded)


@router.post("/{review_id}/rerun", response_model=ReviewRead, status_code=status.HTTP_202_ACCEPTED)
async def rerun_review(
    review_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> ReviewRead:
    review = await get_review(session, review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found")
    snapshot = await session.get(ReviewSnapshot, review_id)
    if snapshot:
        await member(request, session)
        if request.app.state.settings.release_provider != "render":
            raise HTTPException(409, detail="Local release fixtures use fixed review evidence")
        await lock_project(session, snapshot.project_id)
        # Coalesce explicit refreshes for this PR during the same ten-second window.
        delivery_id = f"refresh:{snapshot.number}:{int(utcnow().timestamp()) // 10}"
        if not await session.get(Delivery, delivery_id):
            session.add(Delivery(id=delivery_id, project_id=snapshot.project_id,
                                 number=snapshot.number, event="manual_refresh"))
            queue(session, snapshot.project_id, "review", delivery_id)
        await session.commit()
        return ReviewRead.model_validate(review)
    if review.status == ReviewStatus.running:
        raise HTTPException(status_code=409, detail="Review is already running")
    review.status = ReviewStatus.queued
    review.summary = "Review queued for another evidence pass"
    review.error = ""
    await session.commit()
    await dispatch_review(request, background_tasks, review.id)
    return ReviewRead.model_validate(review)


@router.post("/{review_id}/decision", response_model=ReviewRead)
async def decide_review(
    review_id: str,
    payload: HumanDecisionCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> ReviewRead:
    snapshot = await session.get(ReviewSnapshot, review_id)
    if snapshot:
        await reviewer(await member(request, session))
        raise conflict("digest_approval_required")
    review = await get_review(session, review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found")
    identity = payload.reviewer
    if request.app.state.settings.app_mode == "hosted":
        actor = await reviewer(await member(request, session))
        identity = f"{actor.login} ({actor.id})"
    if review.decision_status != ReviewStatus.awaiting_approval:
        raise HTTPException(status_code=409, detail="Review is not awaiting human approval")
    if payload.decision == "approve" and review.overall_decision != Decision.pass_review:
        raise conflict("review_blocked")
    await save_human_decision(
        session,
        review,
        decision=payload.decision,
        reviewer=identity,
        note=payload.note,
    )
    loaded = await get_review(session, review.id)
    if loaded is None:
        raise HTTPException(status_code=500, detail="Decision could not be loaded")
    return ReviewRead.model_validate(loaded)


async def review_event_stream(review_id: str) -> AsyncIterator[str]:
    last_version = ""
    while True:
        async with SessionFactory() as session:
            review = await get_review(session, review_id)
            if review is None:
                yield 'event: error\ndata: {"detail":"Review not found"}\n\n'
                return
            data = ReviewRead.model_validate(review).model_dump(mode="json")
            version = json.dumps(data, sort_keys=True)
            if version != last_version:
                yield f"event: review\ndata: {json.dumps(data)}\n\n"
                last_version = version
            if review.decision_status in {
                ReviewStatus.awaiting_approval,
                ReviewStatus.approved,
                ReviewStatus.rejected,
                ReviewStatus.failed,
            }:
                return
        yield ": keepalive\n\n"
        await asyncio.sleep(1)


@router.get("/{review_id}/events")
async def review_events(review_id: str) -> StreamingResponse:
    return StreamingResponse(
        review_event_stream(review_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
