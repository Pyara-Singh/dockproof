"""Release policy and transactional state shared by the API and worker."""

import json
import re
from datetime import UTC, timedelta

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from dockproof.database import SessionFactory
from dockproof.models import Decision, ReviewStatus, TaskStatus, utcnow
from dockproof.release_models import (
    Deployment,
    DeploymentEvent,
    Environment,
    Project,
    ReleaseApproval,
    ReleaseJob,
    ReviewSnapshot,
)
from dockproof.repository import get_review

PROJECT_ID = "demo"
SHA = r"[0-9a-f]{40}"
DIGEST = r"sha256:[0-9a-f]{64}"
DEMO_REPOSITORY_ID = 1
DEMO_REPOSITORY = "DockProof/demo"
LEGACY_DEMO_REPOSITORY = "PR_Agent/demo"


def future(value) -> bool:
    return bool(value and value.replace(tzinfo=UTC) > utcnow())


def worker_is_online(seen) -> bool:
    return bool(seen and future(seen.replace(tzinfo=UTC) + timedelta(seconds=95)))


def conflict(code: str, **details) -> HTTPException:
    return HTTPException(409, detail={"code": code, **details})


def release_project(settings) -> Project:
    if settings.release_provider == "fake":
        if settings.app_mode != "local":
            raise ValueError("The fake provider is local only")
        return Project(
            id=PROJECT_ID,
            repository_id=DEMO_REPOSITORY_ID,
            repository=DEMO_REPOSITORY,
            branch="main",
            image="ghcr.io/local/preview",
            workflow="build-release.yml",
        )
    if not (
        settings.release_repository_id > 0
        and re.fullmatch(r"[\w.-]+/[\w.-]+", settings.release_repository)
        and settings.release_branch
        and re.fullmatch(r"[\w.-]+\.ya?ml", settings.release_workflow)
        and re.fullmatch(r"ghcr\.io/[a-z0-9_./-]+", settings.release_image)
        and settings.release_head_prefix.strip()
        and settings.github_webhook_secret
        and settings.preview_service_id
        and settings.staging_service_id
        and settings.preview_service_id != settings.staging_service_id
        and settings.preview_url.startswith("https://")
        and settings.staging_url.startswith("https://")
        and re.fullmatch(DIGEST, settings.placeholder_digest)
        and re.fullmatch(SHA, settings.placeholder_sha)
    ):
        raise ValueError("Complete the repository, Render target, webhook and placeholder settings")
    return Project(
        id=PROJECT_ID,
        repository_id=settings.release_repository_id,
        repository=settings.release_repository,
        branch=settings.release_branch,
        image=settings.release_image,
        workflow=settings.release_workflow,
    )


async def register_project(settings) -> None:
    if settings.release_provider == "off":
        return
    config = release_project(settings)
    fake = settings.release_provider == "fake"
    async with SessionFactory() as db:
        try:
            async with db.begin_nested():
                db.add(config)
                await db.flush()
                for name in ("preview", "staging"):
                    db.add(
                        Environment(
                            project_id=config.id,
                            name=name,
                            service_id=f"fake-{name}"
                            if fake
                            else getattr(settings, f"{name}_service_id"),
                            url=(
                                f"{settings.api_prefix}/projects/{config.id}/{name}/demo"
                                if fake
                                else getattr(settings, f"{name}_url").rstrip("/")
                            ),
                        )
                    )
        except IntegrityError:
            stored = await db.get(Project, PROJECT_ID)
            if stored is None or any(
                getattr(config, field) != getattr(stored, field)
                for field in ("repository_id", "branch", "workflow", "image")
            ):
                raise RuntimeError(
                    "Release configuration differs from the registered project"
                ) from None
            if fake and stored.repository == LEGACY_DEMO_REPOSITORY:
                stored.repository = DEMO_REPOSITORY
            elif stored.repository != config.repository:
                raise RuntimeError(
                    "Release configuration differs from the registered project"
                ) from None
            for name in ("preview", "staging"):
                env = await db.get(Environment, (PROJECT_ID, name))
                if not env or (
                    not fake
                    and (
                        env.service_id != getattr(settings, f"{name}_service_id")
                        or env.url != getattr(settings, f"{name}_url").rstrip("/")
                    )
                ):
                    raise RuntimeError(
                        "Reconcile target changes before updating a registered project"
                    ) from None
        await db.commit()


async def lock_project(db: AsyncSession, project_id: str) -> Project:
    """Serialize project writes on PostgreSQL and SQLite."""
    result = await db.execute(
        update(Project).where(Project.id == project_id).values(revision=Project.revision + 1)
    )
    if result.rowcount != 1:
        raise HTTPException(404, detail={"code": "project_not_found"})
    return await db.get(Project, project_id)


async def project_of(db: AsyncSession, project_id: str) -> Project:
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, detail={"code": "project_not_found"})
    return project


async def deployment_of(db: AsyncSession, deployment_id: str) -> Deployment:
    operation = await db.get(Deployment, deployment_id)
    if operation is None:
        raise HTTPException(404, detail={"code": "deployment_not_found"})
    return operation


def record(db: AsyncSession, operation: Deployment, kind: str, *, actor: int = 0, **detail):
    db.add(DeploymentEvent(deployment_id=operation.id, kind=kind, detail=detail, actor=actor))


def queue(db: AsyncSession, project_id: str, kind: str, reference: str) -> None:
    db.add(
        ReleaseJob(
            project_id=project_id, kind=kind, reference=reference, dedupe_key=f"{kind}:{reference}"
        )
    )


async def repeat(db, project_id, actor, action, key, assertions):
    fingerprint = json.dumps(assertions, sort_keys=True, separators=(",", ":"))
    operation = await db.scalar(
        select(Deployment).where(
            Deployment.project_id == project_id,
            Deployment.actor == actor,
            Deployment.action == action,
            Deployment.request_key == key,
        )
    )
    if operation is not None and operation.fingerprint != fingerprint:
        raise conflict("idempotency_conflict")
    return operation, fingerprint


async def reserve(db, settings, env, *, action, actor, head_sha, **fields) -> Deployment:
    operation = Deployment(
        project_id=env.project_id,
        environment=env.name,
        action=action,
        actor=actor,
        head_sha=head_sha,
        previous_id=env.live_id,
        deadline=utcnow() + timedelta(minutes=settings.release_deadline_minutes),
        **fields,
    )
    db.add(operation)
    await db.flush()
    env.active_id = env.latest_id = operation.id
    record(db, operation, "queued", actor=actor)
    queue(db, env.project_id, "deploy", operation.id)
    return operation


def check_snapshot(snapshot, assertions=None):
    if not snapshot or not snapshot.current or not snapshot.eligible:
        raise conflict("revision_changed")
    if assertions and (snapshot.base_sha, snapshot.head_sha) != assertions:
        raise conflict("revision_changed")


async def release_gate(db, preview, assertions, *, fake=False):
    snapshot = await db.get(ReviewSnapshot, preview.review_id)
    check_snapshot(snapshot, assertions[:2])
    env = await db.get(Environment, (preview.project_id, "preview"))
    if not future(env.expires_at) or preview.status == "expired":
        raise conflict("preview_expired")
    if (
        preview.action != "preview"
        or preview.status != "ready"
        or env.live_id != preview.id
        or env.active_id
        or env.owner_id != preview.review_id
        or preview.digest != assertions[2]
    ):
        raise conflict("preview_unverified")
    review = await get_review(db, snapshot.review_id)
    if review.status != ReviewStatus.approved or review.overall_decision == Decision.blocked:
        raise conflict("review_approval_required")
    reproduction = next((task for task in review.tasks if task.agent_role == "reproduction"), None)
    if not reproduction or reproduction.status != TaskStatus.passed:
        raise conflict("required_test_missing_or_failed")
    evidence = reproduction.evidence
    verified = (
        type(evidence.get("base", {}).get("exit_code")) is int
        and evidence.get("head", {}).get("exit_code") == 0
        and not evidence["base"].get("timed_out")
        and not evidence["head"].get("timed_out")
    )
    if not verified and not (fake and evidence.get("same_test_used")):
        raise conflict("required_test_missing_or_failed")
    return snapshot


async def promotion_gate(db, approval: ReleaseApproval, *, fake=False):
    preview = await deployment_of(db, approval.preview_id)
    snapshot = await release_gate(
        db,
        preview,
        (approval.base_sha, approval.head_sha, approval.digest),
        fake=fake,
    )
    if snapshot.project_id != approval.project_id or snapshot.review_id != approval.review_id:
        raise conflict("revision_changed")
    return snapshot
