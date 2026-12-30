from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, status

from dockproof.database import SessionFactory
from dockproof.events import KafkaReviewQueue
from dockproof.github import (
    GitHubClient,
    InvalidWebhookSignature,
    pull_request_from_webhook,
    verify_github_signature,
)
from dockproof.release_models import Delivery
from dockproof.releases import PROJECT_ID, lock_project, queue
from dockproof.repository import create_or_get_webhook_review, upsert_pull_request

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/github", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(request: Request, background_tasks: BackgroundTasks) -> dict:
    body = await request.body()
    settings = request.app.state.settings
    if not settings.github_webhook_secret:
        raise HTTPException(status_code=503, detail="GitHub webhook secret is not configured")
    try:
        verify_github_signature(
            body,
            request.headers.get("x-hub-signature-256"),
            settings.github_webhook_secret,
        )
    except InvalidWebhookSignature as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    event = request.headers.get("x-github-event", "")
    if event == "ping":
        return {"accepted": True, "event": "ping"}
    if event != "pull_request":
        return {"accepted": False, "reason": "event ignored"}
    payload = await request.json()
    actions = {"opened", "reopened", "synchronize", "ready_for_review", "converted_to_draft"}
    if settings.release_provider != "off":
        if payload.get("action") not in actions | {"closed", "edited"}:
            return {"accepted": False, "reason": "action ignored"}
        if settings.release_provider == "fake" or (
            payload.get("repository", {}).get("id") != settings.release_repository_id
        ):
            return {"accepted": False, "reason": "repository ignored"}
        delivery_id = request.headers.get("x-github-delivery", "")
        number = payload.get("number")
        if not 0 < len(delivery_id) <= 100 or type(number) is not int or number < 1:
            raise HTTPException(400, detail="Invalid GitHub delivery metadata")
        async with SessionFactory() as session:
            await lock_project(session, PROJECT_ID)
            if await session.get(Delivery, delivery_id):
                return {"accepted": True, "duplicate": True}
            session.add(Delivery(id=delivery_id, project_id=PROJECT_ID,
                                 number=number, event=payload["action"]))
            queue(session, PROJECT_ID, "review", delivery_id)
            await session.commit()
        return {"accepted": True, "delivery_id": delivery_id, "duplicate": False}
    if payload.get("action") not in actions - {"converted_to_draft"}:
        return {"accepted": False, "reason": "action ignored"}

    github = GitHubClient(settings)
    try:
        diff = await github.fetch_diff(payload["pull_request"].get("diff_url", ""))
    except Exception:
        diff = ""
    pull_request_data = pull_request_from_webhook(payload, diff)
    async with SessionFactory() as session:
        pull_request = await upsert_pull_request(session, pull_request_data)
        review, created = await create_or_get_webhook_review(
            session, pull_request, request.headers.get("x-github-delivery", "")[:100]
        )

    if not created:
        return {"accepted": True, "review_id": review.id, "duplicate": True}

    if settings.queue_backend == "kafka":
        await KafkaReviewQueue(settings).publish(review.id)
    else:
        background_tasks.add_task(request.app.state.orchestrator.run, review.id)
    return {"accepted": True, "review_id": review.id, "duplicate": False}
