import asyncio
from datetime import UTC, timedelta
from time import monotonic
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from dockproof.ci import CIResult
from dockproof.database import get_session
from dockproof.demo import DEMO_DATA
from dockproof.models import PullRequest, ReviewSession, ReviewStatus, utcnow
from dockproof.release_models import (
    Delivery,
    Deployment,
    DeploymentEvent,
    Environment,
    ReleaseApproval,
    ReleaseJob,
    ReviewSnapshot,
    new_id,
)
from dockproof.release_providers import Providers
from dockproof.releases import (
    DIGEST,
    PROJECT_ID,
    SHA,
    check_snapshot,
    conflict,
    deployment_of,
    future,
    lock_project,
    project_of,
    promotion_gate,
    record,
    release_gate,
    repeat,
    require_ci,
    reserve,
    worker_is_online,
)
from dockproof.routes.auth import Actor, is_fake, member, reviewer

router = APIRouter(tags=["releases"])
Database = Annotated[AsyncSession, Depends(get_session)]
Member = Annotated[Actor, Depends(member)]
Reviewer = Annotated[Actor, Depends(reviewer)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=120)]
Sha = Annotated[str, StringConstraints(pattern="^" + SHA + "$")]


class RevisionAssertions(BaseModel):
    base_sha: Sha
    head_sha: Sha


class ApprovalAssertions(RevisionAssertions):
    digest: Annotated[str, StringConstraints(pattern="^" + DIGEST + "$")]


class RestoreAssertions(BaseModel):
    live_deployment_id: Annotated[str, StringConstraints(min_length=36, max_length=36)]
    restore_deployment_id: (
        Annotated[str, StringConstraints(min_length=36, max_length=36)] | None
    ) = None


async def previous_release(db: AsyncSession, env: Environment) -> Deployment | None:
    live = await db.get(Deployment, env.live_id) if env.live_id else None
    candidate_id = env.previous_id
    seen = set()
    while live and candidate_id and candidate_id not in seen:
        seen.add(candidate_id)
        previous = await db.get(Deployment, candidate_id)
        if not previous or previous.project_id != env.project_id or previous.environment != env.name:
            break
        if previous.status == "succeeded" and previous.digest and previous.digest != live.digest:
            return previous
        candidate_id = previous.previous_id
    return None


def iso(value):
    return value.replace(tzinfo=UTC).isoformat() if value else None


def operation_read(row, project, env):
    if not row:
        return None
    return {
        "id": row.id,
        "action": row.action,
        "environment": row.environment,
        "review_id": row.review_id,
        "approval_id": row.approval_id,
        "status": row.status,
        "head_sha": row.head_sha,
        "digest": row.digest,
        "image": f"{project.image}@{row.digest}" if row.digest else None,
        "provider_status": row.provider_status,
        "previous_live_id": row.previous_id,
        "error": {"code": row.error} if row.error else None,
        "fallback_verified": row.fallback_verified,
        "url": env.url,
        "build_url": (
            f"https://github.com/{project.repository}/actions/runs/{row.build_run}"
            if row.build_run and not env.service_id.startswith("fake-")
            else None
        ),
        "provider_url": (
            f"https://dashboard.render.com/web/{env.service_id}/deploys/{row.provider_id}"
            if row.provider_id and not env.service_id.startswith("fake-")
            else None
        ),
        "created_at": iso(row.created_at),
        "updated_at": iso(row.updated_at),
    }


def accepted(operation):
    return {"deployment_id": operation.id}


def approval_read(approval):
    return {
        "id": approval.id,
        "preview_id": approval.preview_id,
        "review_id": approval.review_id,
        "base_sha": approval.base_sha,
        "head_sha": approval.head_sha,
        "digest": approval.digest,
        "actor": approval.actor,
        "created_at": iso(approval.created_at),
    }


async def worker_check(db, project, kind, reference, *, reuse=False):
    if not worker_is_online(project.worker_seen):
        raise HTTPException(503, detail={"code": "preview_verification_unavailable"})
    job_id = new_id()
    if reuse:
        await lock_project(db, project.id)
        recent = await db.scalar(select(ReleaseJob).where(
            ReleaseJob.project_id == project.id, ReleaseJob.kind == kind,
            ReleaseJob.reference == reference, ReleaseJob.run_after >= utcnow() - timedelta(seconds=65),
        ).order_by(ReleaseJob.run_after.desc()).limit(1))
        if recent:
            job_id = recent.id
    else:
        recent = None
    if not recent:
        db.add(ReleaseJob(
            id=job_id, project_id=project.id, kind=kind, reference=reference,
            dedupe_key=f"{kind}:{job_id}",
        ))
    await db.commit()
    # Release writes wait for GitHub, Render, and the live service probes.
    wait_seconds = 45 if kind == "verify" else 18
    end = monotonic() + wait_seconds
    while monotonic() < end:
        job = await db.get(ReleaseJob, job_id, populate_existing=True)
        if job.state == "done" and job.result:
            return CIResult.from_record(job.result)
        if job.state == "failed" and job.error in {"preview_unverified", "revision_changed"}:
            raise conflict(job.error)
        if job.state in {"failed", "done"}:
            break
        await db.rollback()
        await asyncio.sleep(0.8)
    raise HTTPException(503, detail={"code": "preview_verification_unavailable"})


async def verify_release(request, db, project, snapshot, operation):
    settings = request.app.state.settings
    if is_fake(settings):
        env = await db.get(Environment, (project.id, "preview"))
        async with httpx.AsyncClient(timeout=8) as client:
            provider = Providers(settings, client)
            ci = await provider.ci(project, snapshot.head_sha)
            require_ci(ci, snapshot.head_sha, fake=True)
            if not await provider.verify_live_preview(project, env, operation):
                raise conflict("preview_unverified")
    else:
        ci = await worker_check(db, project, "verify", operation.id)
        if ci.state == "passed" and tuple(check.name for check in ci.checks) != settings.required_checks:
            raise HTTPException(503, detail={"code": "github_ci_unavailable"})
    return ci


async def existing_promotion(db, approval_id):
    return await db.scalar(
        select(Deployment).where(
            Deployment.approval_id == approval_id,
            Deployment.action == "promote",
            Deployment.status.not_in(("failed", "superseded")),
        ).order_by(Deployment.created_at.asc(), Deployment.id.asc()).limit(1)
    )


async def displayed_ci(request, db, project, snapshot):
    settings = request.app.state.settings
    if is_fake(settings):
        async with httpx.AsyncClient(timeout=8) as client:
            return await Providers(settings, client).ci(project, snapshot.head_sha)
    head_sha = snapshot.head_sha
    try:
        result = await worker_check(db, project, "ci", snapshot.review_id, reuse=True)
    except HTTPException:
        return CIResult(head_sha, "unavailable")
    if result.head_sha != head_sha:
        return CIResult(head_sha, "unavailable")
    return result


@router.get("/release-config")
async def release_config(request: Request):
    settings = request.app.state.settings
    return {
        "enabled": settings.release_provider != "off",
        "hosted": settings.app_mode == "hosted",
        "fake": is_fake(settings),
        "project_id": PROJECT_ID,
        "oauth": bool(settings.github_oauth_client_id),
    }


@router.get("/projects/{project_id}/environments")
async def environments(project_id: str, db: Database, actor: Member):
    project = await project_of(db, project_id)
    targets = []
    for name in ("preview", "staging"):
        env = await db.get(Environment, (project.id, name))
        live = await db.get(Deployment, env.live_id) if env.live_id else None
        latest = await db.get(Deployment, env.latest_id) if env.latest_id else None
        restore_target = await previous_release(db, env) if name == "staging" else None
        targets.append(
            {
                "name": name,
                "url": env.url,
                "owner_review_id": env.owner_id,
                "expires_at": iso(env.expires_at),
                "active_id": env.active_id,
                "previous_live_id": env.previous_id,
                "restore_target": {
                    "id": restore_target.id,
                    "head_sha": restore_target.head_sha,
                    "digest": restore_target.digest,
                }
                if restore_target
                else None,
                "live": operation_read(live, project, env),
                "latest": operation_read(latest, project, env),
            }
        )
    return {
        "id": project.id,
        "repository": project.repository,
        "items": targets,
        "worker_seen": iso(project.worker_seen),
        "worker_online": worker_is_online(project.worker_seen),
    }


@router.get("/reviews/{review_id}/release")
async def review_release(review_id: str, request: Request, db: Database, actor: Member):
    snapshot = await db.get(ReviewSnapshot, review_id)
    if not snapshot:
        if not await db.get(ReviewSession, review_id):
            raise HTTPException(404, detail={"code": "review_not_found"})
        return {"current": False, "eligible": False, "legacy": True}
    lifecycle = snapshot.lifecycle
    if lifecycle is None and not snapshot.current:
        last_event = await db.scalar(
            select(Delivery.event).where(
                Delivery.project_id == snapshot.project_id, Delivery.number == snapshot.number,
                Delivery.status == "processed", Delivery.event.in_(("closed", "reopened")),
            ).order_by(Delivery.created_at.desc()).limit(1)
        )
        if last_event == "closed":
            lifecycle = "closed"
    env = await db.get(Environment, (snapshot.project_id, "preview"))
    preview_id = None
    if env.owner_id == review_id:
        operation = await db.get(Deployment, env.active_id or env.live_id)
        if operation and operation.action == "preview":
            preview_id = operation.id
    if preview_id is None:
        preview_id = await db.scalar(
            select(Deployment.id)
            .where(
                Deployment.review_id == review_id,
                Deployment.action == "preview",
            )
            .order_by(Deployment.created_at.desc())
            .limit(1)
        )
    approval = (
        await db.scalar(
            select(ReleaseApproval).where(
                ReleaseApproval.preview_id == preview_id,
                ReleaseApproval.actor == actor.id,
            )
        )
        if preview_id
        else None
    )
    current = snapshot.current and snapshot.eligible
    preview = await db.get(Deployment, preview_id) if preview_id else None
    preview_ready = (
        current and env.owner_id == review_id and env.live_id == preview_id
        and env.active_id is None and future(env.expires_at) and preview is not None
        and preview.status == "ready" and preview.head_sha == snapshot.head_sha
        and preview.digest is not None
    )
    owner = await db.get(ReviewSnapshot, env.owner_id) if env.owner_id else None
    promotion = (
        await db.scalar(
            select(Deployment)
            .join(ReleaseApproval, ReleaseApproval.id == Deployment.approval_id)
            .where(
                ReleaseApproval.preview_id == preview_id,
                Deployment.project_id == snapshot.project_id,
                Deployment.action == "promote",
            )
            .order_by(Deployment.created_at.desc(), Deployment.id.desc())
            .limit(1)
        )
        if preview_id
        else None
    )
    result = {
        "lifecycle": lifecycle or "open",
        "current": snapshot.current,
        "eligible": snapshot.eligible,
        "base_sha": snapshot.base_sha,
        "head_sha": snapshot.head_sha,
        "preview_id": preview_id,
        "preview_ready": preview_ready,
        "preview_status": preview.status if preview else None,
        "promotion_id": promotion.id if promotion else None,
        "promotion_status": promotion.status if promotion else None,
        "promotion_error": promotion.error if promotion else None,
        "reserved": env.owner_id == review_id,
        "expires_at": iso(env.expires_at) if env.owner_id == review_id else None,
        "preview_slot": {
            "busy": bool(env.owner_id or env.active_id),
            "owner_review_id": env.owner_id,
            "owner_pr": owner.number if owner else None,
            "expires_at": iso(env.expires_at),
        },
        "approval": approval_read(approval) if approval else None,
    }
    ci = await displayed_ci(
        request, db, await project_of(db, snapshot.project_id), snapshot,
    ) if current else None
    return {**result, "ci": ci.read() if ci else None}


@router.post("/reviews/{review_id}/preview", status_code=202)
async def preview(
    review_id: str,
    assertions: RevisionAssertions,
    request: Request,
    db: Database,
    actor: Member,
    key: Key,
):
    await lock_project(db, PROJECT_ID)
    request_data = {"review_id": review_id, **assertions.model_dump()}
    existing, fingerprint = await repeat(db, PROJECT_ID, actor.id, "preview", key, request_data)
    if existing:
        return accepted(existing)
    snapshot = await db.get(ReviewSnapshot, review_id)
    check_snapshot(snapshot, (assertions.base_sha, assertions.head_sha))
    env = await db.get(Environment, (snapshot.project_id, "preview"))
    if env.owner_id or env.active_id:
        raise conflict("preview_busy", owner_review_id=env.owner_id, expires_at=iso(env.expires_at))
    env.owner_id = review_id
    operation = await reserve(
        db,
        request.app.state.settings,
        env,
        action="preview",
        actor=actor.id,
        head_sha=snapshot.head_sha,
        review_id=review_id,
        request_key=key,
        fingerprint=fingerprint,
    )
    await db.commit()
    return accepted(operation)


@router.post("/deployments/{preview_id}/approval", status_code=201)
async def approve(
    preview_id: str, assertions: ApprovalAssertions, request: Request, db: Database, actor: Reviewer
):
    settings = request.app.state.settings
    evidence_assertions = (assertions.base_sha, assertions.head_sha, assertions.digest)
    operation = await deployment_of(db, preview_id)
    snapshot = await release_gate(db, operation, evidence_assertions)
    project = await project_of(db, snapshot.project_id)
    ci = await verify_release(request, db, project, snapshot, operation)
    await db.rollback()
    await lock_project(db, PROJECT_ID)
    operation = await deployment_of(db, preview_id)
    snapshot = await release_gate(db, operation, evidence_assertions)
    require_ci(ci, snapshot.head_sha, fake=is_fake(settings))
    existing = await db.scalar(
        select(ReleaseApproval).where(
            ReleaseApproval.preview_id == preview_id,
            ReleaseApproval.actor == actor.id,
        )
    )
    if existing:
        return approval_read(existing)
    approval = ReleaseApproval(
        project_id=snapshot.project_id,
        review_id=snapshot.review_id,
        preview_id=preview_id,
        actor=actor.id,
        **assertions.model_dump(),
    )
    db.add(approval)
    await db.flush()
    record(db, operation, "release_approved", actor=actor.id, approval_id=approval.id,
           digest=approval.digest, revision=approval.head_sha, ci=ci.read())
    await db.commit()
    return approval_read(approval)


@router.post("/approvals/{approval_id}/promote", status_code=202)
async def promote(approval_id: str, request: Request, db: Database, actor: Reviewer, key: Key):
    settings = request.app.state.settings
    request_data = {"approval_id": approval_id}
    existing, fingerprint = await repeat(db, PROJECT_ID, actor.id, "promote", key, request_data)
    if existing:
        return accepted(existing)
    approval = await db.get(ReleaseApproval, approval_id)
    if not approval:
        raise HTTPException(404, detail={"code": "approval_not_found"})
    duplicate = await existing_promotion(db, approval_id)
    if duplicate:
        return accepted(duplicate)
    snapshot = await promotion_gate(db, approval)
    project = await project_of(db, approval.project_id)
    operation = await deployment_of(db, approval.preview_id)
    ci = await verify_release(request, db, project, snapshot, operation)
    await db.rollback()
    await lock_project(db, PROJECT_ID)
    existing, fingerprint = await repeat(db, PROJECT_ID, actor.id, "promote", key, request_data)
    if existing:
        return accepted(existing)
    duplicate = await existing_promotion(db, approval_id)
    if duplicate:
        return accepted(duplicate)
    approval = await db.get(ReleaseApproval, approval_id)
    snapshot = await promotion_gate(db, approval)
    require_ci(ci, snapshot.head_sha, fake=is_fake(settings))
    env = await db.get(Environment, (approval.project_id, "staging"))
    if env.active_id:
        raise conflict("staging_busy")
    live = await db.get(Deployment, env.live_id) if env.live_id else None
    if live and live.digest == approval.digest:
        raise conflict("digest_already_staged", deployment_id=live.id)
    operation = await reserve(
        db,
        settings,
        env,
        action="promote",
        actor=actor.id,
        head_sha=approval.head_sha,
        review_id=approval.review_id,
        request_key=key,
        fingerprint=fingerprint,
        digest=approval.digest,
        approval_id=approval.id,
    )
    await db.commit()
    return accepted(operation)


@router.post("/projects/{project_id}/staging/restore", status_code=202)
async def restore(
    project_id: str,
    assertions: RestoreAssertions,
    request: Request,
    db: Database,
    actor: Reviewer,
    key: Key,
):
    await lock_project(db, project_id)
    existing, fingerprint = await repeat(
        db, project_id, actor.id, "restore", key, assertions.model_dump(exclude_none=True)
    )
    if existing:
        return accepted(existing)
    env = await db.get(Environment, (project_id, "staging"))
    if env.active_id:
        raise conflict("staging_busy")
    if env.live_id != assertions.live_deployment_id:
        raise conflict("staging_version_changed")
    previous = await previous_release(db, env)
    if previous is None:
        raise conflict("no_previous_release")
    if assertions.restore_deployment_id and assertions.restore_deployment_id != previous.id:
        raise conflict("restore_target_changed")
    operation = await reserve(
        db,
        request.app.state.settings,
        env,
        action="restore",
        actor=actor.id,
        review_id=previous.review_id,
        head_sha=previous.head_sha,
        digest=previous.digest,
        request_key=key,
        fingerprint=fingerprint,
    )
    await db.commit()
    return accepted(operation)


@router.get("/deployments/{deployment_id}")
async def deployment(deployment_id: str, db: Database, actor: Member):
    operation = await deployment_of(db, deployment_id)
    project = await project_of(db, operation.project_id)
    env = await db.get(Environment, (project.id, operation.environment))
    live = await db.get(Deployment, env.live_id) if env.live_id else None
    timeline = (
        await db.scalars(
            select(DeploymentEvent)
            .where(
                DeploymentEvent.deployment_id == operation.id,
            )
            .order_by(DeploymentEvent.created_at.desc())
            .limit(100)
        )
    ).all()
    return {
        **operation_read(operation, project, env),
        "expires_at": iso(env.expires_at),
        "observed_live": operation_read(live, project, env),
        "timeline": [
            {
                "kind": event.kind,
                "actor": event.actor,
                "detail": event.detail,
                "at": iso(event.created_at),
            }
            for event in reversed(timeline)
        ],
    }


@router.get("/projects/{project_id}/deployments")
async def history(
    project_id: str,
    db: Database,
    actor: Member,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    project = await project_of(db, project_id)
    rows = (
        await db.scalars(
            select(Deployment)
            .where(
                Deployment.project_id == project_id,
            )
            .order_by(Deployment.created_at.desc(), Deployment.id)
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()
    targets = {
        name: await db.get(Environment, (project_id, name)) for name in ("preview", "staging")
    }
    return {
        "items": [operation_read(row, project, targets[row.environment]) for row in rows[:limit]],
        "next_offset": offset + limit if len(rows) > limit else None,
    }


@router.get("/projects/{project_id}/{name}/demo")
async def fake_target(
    project_id: str,
    name: Literal["preview", "staging"],
    request: Request,
    db: Database,
    actor: Member,
):
    if not is_fake(request.app.state.settings):
        raise HTTPException(404)
    await project_of(db, project_id)
    env = await db.get(Environment, (project_id, name))
    operation = await db.get(Deployment, env.live_id) if env.live_id else None
    return {
        "environment": name,
        "revision": operation.head_sha if operation else None,
        "digest": operation.digest if operation else None,
        "placeholder": operation is None or operation.action == "cleanup",
    }


@router.post("/projects/{project_id}/demo-review", status_code=202)
async def fake_review(
    project_id: str,
    variant: Literal["baseline", "update", "staging-failure"],
    request: Request,
    db: Database,
    actor: Member,
):
    if not is_fake(request.app.state.settings):
        raise HTTPException(404)
    project = await lock_project(db, project_id)
    index = ("baseline", "update", "staging-failure").index(variant)
    number, base, head = 100 + index, "3" * 40, str(index) * 39 + str(index)
    if variant == "baseline":
        head = "a" * 40
    snapshot = await db.scalar(
        select(ReviewSnapshot).where(
            ReviewSnapshot.project_id == project_id,
            ReviewSnapshot.number == number,
        )
    )
    if snapshot:
        return {"review_id": snapshot.review_id}
    data = DEMO_DATA["secure-fix"].model_dump()
    data.update(
        repository=project.repository,
        number=number,
        title=f"Demo release: {variant}",
        base_sha=base,
        head_sha=head,
        html_url="",
    )
    pull = PullRequest(**data)
    db.add(pull)
    await db.flush()
    review = ReviewSession(
        pull_request_id=pull.id, status=ReviewStatus.awaiting_approval,
        summary="Local fixture uses simulated CI.",
    )
    db.add(review)
    await db.flush()
    db.add(
        ReviewSnapshot(
            review_id=review.id,
            project_id=project.id,
            number=number,
            base_sha=base,
            head_sha=head,
            eligible=True,
            lifecycle="open",
        )
    )
    await db.commit()
    return {"review_id": review.id}
