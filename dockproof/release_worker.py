"""Durable release jobs, provider submissions, and reconciliation."""

import asyncio
from contextlib import suppress
from datetime import UTC, timedelta

import httpx
import structlog
from fastapi import HTTPException
from sqlalchemy import and_, case, or_, select, update

from dockproof.database import SessionFactory
from dockproof.github import pull_request_from_webhook
from dockproof.models import PullRequest, ReviewSession, ReviewStatus, utcnow
from dockproof.release_models import (
    Delivery,
    Deployment,
    Environment,
    Project,
    ReleaseApproval,
    ReleaseJob,
    ReviewSnapshot,
    new_id,
)
from dockproof.release_providers import (
    RENDER_FAILURES,
    RENDER_PENDING,
    ProviderFailure,
    ProviderPending,
    Providers,
    fake_digest,
    same_revision,
)
from dockproof.releases import (
    PROJECT_ID,
    check_snapshot,
    future,
    lock_project,
    promotion_gate,
    record,
    require_ci,
    reserve,
)

LOG = structlog.get_logger(__name__)
LEASE = timedelta(seconds=90)
PLACEHOLDER = "0" * 40


class LeaseLost(Exception):
    pass


class ReleaseWorker:
    def __init__(self, settings, providers, *, worker_id=None):
        self.settings = settings
        self.providers: Providers = providers
        self.id = worker_id or new_id()
        self.job_id = None

    async def heartbeat(self) -> bool:
        now = utcnow()
        async with SessionFactory() as db, db.begin():
            acquired = await db.execute(
                update(Project)
                .where(
                    Project.id == PROJECT_ID,
                    or_(
                        Project.worker_owner == self.id,
                        Project.worker_until.is_(None),
                        Project.worker_until <= now,
                    ),
                )
                .values(worker_seen=now, worker_owner=self.id, worker_until=now + LEASE)
            )
            if acquired.rowcount != 1:
                return False
            if self.job_id:
                renewed = await db.execute(
                    update(ReleaseJob)
                    .where(
                        ReleaseJob.id == self.job_id,
                        ReleaseJob.lease_owner == self.id,
                    )
                    .values(lease_until=now + LEASE)
                )
                if renewed.rowcount != 1:
                    raise LeaseLost
        return True

    async def claim(self):
        now = utcnow()
        available = and_(
            ReleaseJob.project_id == PROJECT_ID,
            ReleaseJob.run_after <= now,
            or_(
                ReleaseJob.state == "queued",
                and_(
                    ReleaseJob.state == "running",
                    ReleaseJob.lease_until <= now,
                ),
            ),
        )
        query = (
            select(ReleaseJob.id)
            .where(available)
            .order_by(
                case((ReleaseJob.kind == "verify", 0), (ReleaseJob.kind == "ci", 1), else_=2),
                ReleaseJob.run_after,
                ReleaseJob.id,
            )
            .limit(1)
            .scalar_subquery()
        )
        async with SessionFactory() as db, db.begin():
            return (
                await db.execute(
                    update(ReleaseJob)
                    .where(
                        ReleaseJob.id == query,
                        available,
                    )
                    .values(
                        state="running",
                        lease_owner=self.id,
                        lease_until=now + LEASE,
                        attempts=ReleaseJob.attempts + 1,
                    )
                    .returning(ReleaseJob)
                )
            ).scalar_one_or_none()

    async def locked(self, db):
        project = await lock_project(db, PROJECT_ID)
        job = await db.get(ReleaseJob, self.job_id)
        if (
            project.worker_owner != self.id
            or not future(project.worker_until)
            or not job
            or job.lease_owner != self.id
            or not future(job.lease_until)
        ):
            raise LeaseLost
        return project, job

    async def renew_while_running(self, work):
        while True:
            await asyncio.sleep(20)
            try:
                if not await self.heartbeat():
                    work.cancel()
                    return
            except Exception:
                work.cancel()
                raise

    async def run_once(self) -> bool:
        if not await self.heartbeat():
            return False
        await self.expire()
        job = await self.claim()
        if job is None:
            return False
        self.job_id = job.id
        work = asyncio.create_task(self.process(job))
        renewal = asyncio.create_task(self.renew_while_running(work))
        try:
            await work
        finally:
            self.job_id = None
            renewal.cancel()
            with suppress(asyncio.CancelledError):
                await renewal
        return True

    async def process(self, job):
        pending = None
        failed = None
        result = None
        try:
            if job.kind == "review":
                await self.refresh_review(job.reference)
            elif job.kind == "verify":
                result = await self.verify_release(job.reference)
            elif job.kind == "ci":
                result = await self.read_ci(job.reference)
            else:
                await self.deploy(job.reference)
        except ProviderPending as exc:
            pending = str(exc)
        except ProviderFailure as exc:
            failed = str(exc)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            pending = "provider_response_unavailable"
            LOG.warning(
                "release_provider_response_unavailable", job=job.id, error_type=type(exc).__name__
            )
        async with SessionFactory() as db, db.begin():
            _, current = await self.locked(db)
            if job.kind == "review":
                delivery = await db.get(Delivery, job.reference)
                if pending and current.attempts >= 12:
                    failed, pending = pending, None
                delivery.status = "retrying" if pending else "failed" if failed else "processed"
            elif job.kind in {"verify", "ci"}:
                if pending:
                    failed, pending = pending, None
                current.result = result
            elif pending:
                operation = await db.get(Deployment, job.reference)
                if not future(operation.deadline) and not operation.deploy_submitted_at:
                    failed, pending = "release_deadline_elapsed", None
                    await self.complete_operation(db, operation, "failed", error=failed)
                elif not future(operation.deadline) or pending not in {
                    "build_running",
                    "render_deploy_pending",
                    "service_probe_pending",
                    "release_step",
                }:
                    if operation.status != "reconciling" or operation.error != pending:
                        record(db, operation, "reconciling", reason=pending)
                    operation.status = "reconciling"
                    operation.error = pending
            current.error = (pending or failed or "")[:300] or None
            current.state = "queued" if pending else "failed" if failed else "done"
            current.lease_owner = current.lease_until = None
            if pending:
                delay = 0 if self.providers.fake else min(60, 2 ** min(6, current.attempts))
                current.run_after = utcnow() + timedelta(seconds=delay)

    async def read_ci(self, review_id):
        async with SessionFactory() as db:
            snapshot = await db.get(ReviewSnapshot, review_id)
            if not snapshot or not snapshot.current or not snapshot.eligible:
                raise ProviderFailure("revision_changed")
            project = await db.get(Project, snapshot.project_id)
        return (await self.providers.ci(project, snapshot.head_sha)).read()

    async def verify_release(self, preview_id):
        async with SessionFactory() as db:
            operation = await db.get(Deployment, preview_id)
        if not operation or operation.action != "preview":
            raise ProviderFailure("preview_unverified")
        try:
            async with SessionFactory() as db:
                project = await db.get(Project, operation.project_id)
            await self.validate_source(operation, project)
        except HTTPException as exc:
            raise ProviderFailure(exc.detail["code"]) from exc
        result = await self.read_ci(operation.review_id)
        if result["state"] == "passed":
            await self.verify_preview(preview_id)
        return result

    async def verify_preview(self, preview_id):
        async with SessionFactory() as db:
            operation = await db.get(Deployment, preview_id)
            project = await db.get(Project, operation.project_id)
            env = await db.get(Environment, (project.id, "preview"))
            if env.live_id != operation.id or env.active_id or not future(env.expires_at):
                raise ProviderFailure("preview_unverified")
        try:
            verified = await self.providers.verify_live_preview(project, env, operation)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise ProviderPending("preview_verification_unavailable") from exc
        if not verified:
            raise ProviderFailure("preview_unverified")

    async def refresh_review(self, delivery_id):
        async with SessionFactory() as db:
            delivery = await db.get(Delivery, delivery_id)
            project = await db.get(Project, delivery.project_id)
        revision = await self.providers.revision(project, delivery.number)
        latest = await self.providers.revision(project, delivery.number)
        if not same_revision(revision, latest):
            raise ProviderPending("revision_changed_during_evidence_fetch")
        async with SessionFactory() as db, db.begin():
            await self.locked(db)
            snapshots = list(
                (
                    await db.scalars(
                        select(ReviewSnapshot).where(
                            ReviewSnapshot.project_id == project.id,
                            ReviewSnapshot.number == delivery.number,
                        )
                    )
                ).all()
            )
            match = None
            for snapshot in snapshots:
                current = revision.open and (snapshot.base_sha, snapshot.head_sha) == (
                    revision.base,
                    revision.head,
                )
                if snapshot.current and (not current or not revision.eligible):
                    await self.invalidate_preview(db, snapshot.review_id)
                snapshot.current = current
                snapshot.lifecycle = revision.lifecycle
                if current:
                    snapshot.eligible = revision.eligible
                    match = snapshot
            if not revision.open:
                return
            if match is None:
                data = pull_request_from_webhook(
                    {
                        "repository": {"full_name": project.repository},
                        "pull_request": revision.payload,
                    },
                    "",
                )
                pull = PullRequest(**data.model_dump())
                db.add(pull)
                await db.flush()
                review = ReviewSession(pull_request_id=pull.id)
                db.add(review)
                await db.flush()
                match = ReviewSnapshot(
                    review_id=review.id,
                    project_id=project.id,
                    number=delivery.number,
                    base_sha=revision.base,
                    head_sha=revision.head,
                    eligible=revision.eligible,
                    lifecycle=revision.lifecycle,
                )
                db.add(match)
            review = await db.get(ReviewSession, match.review_id)
            if review.status in {ReviewStatus.queued, ReviewStatus.running}:
                review.status = ReviewStatus.awaiting_approval
                review.summary = "Release gate tracks CI, preview and digest approval."
                review.completed_at = utcnow()

    async def invalidate_preview(self, db, review_id):
        preview = await db.get(Environment, (PROJECT_ID, "preview"))
        if preview.owner_id == review_id:
            preview.expires_at = utcnow()
            operation = await db.get(Deployment, preview.active_id or preview.live_id)
            if operation:
                record(db, operation, "release_eligibility_revoked")

    async def expire(self):
        async with SessionFactory() as db, db.begin():
            await lock_project(db, PROJECT_ID)
            env = await db.get(Environment, (PROJECT_ID, "preview"))
            if env.active_id or not env.owner_id or not env.expires_at or future(env.expires_at):
                return
            operation = await db.get(Deployment, env.live_id) if env.live_id else None
            if operation and operation.status == "ready":
                operation.status = "expired"
                record(db, operation, "expired")
            recent = await db.get(Deployment, env.latest_id) if env.latest_id else None
            if recent and recent.action == "cleanup":
                # A confirmed failure may be retried as a new, audited operation after cooldown.
                if recent.status != "failed" or future(
                    recent.updated_at.replace(tzinfo=UTC) + timedelta(minutes=1)
                ):
                    return
            sha = PLACEHOLDER if self.providers.fake else self.settings.placeholder_sha
            digest = fake_digest(sha) if self.providers.fake else self.settings.placeholder_digest
            await reserve(
                db,
                self.settings,
                env,
                action="cleanup",
                actor=0,
                review_id=env.owner_id,
                head_sha=sha,
                digest=digest,
            )

    async def validate_source(self, operation, project):
        if operation.action not in {"preview", "promote"}:
            return
        async with SessionFactory() as db:
            snapshot = await db.get(ReviewSnapshot, operation.review_id)
            check_snapshot(snapshot)
        if not self.providers.fake:
            revision = await self.providers.revision(project, snapshot.number)
            if (
                not revision.open
                or not revision.eligible
                or (revision.base, revision.head) != (snapshot.base_sha, snapshot.head_sha)
            ):
                raise HTTPException(409, detail={"code": "revision_changed"})

    async def deploy(self, deployment_id):
        async with SessionFactory() as db:
            operation = await db.get(Deployment, deployment_id)
            project = await db.get(Project, operation.project_id)
            env = await db.get(Environment, (project.id, operation.environment))
        if env.active_id != operation.id:
            return
        try:
            if not future(operation.deadline) and not operation.deploy_submitted_at:
                raise ProviderFailure("release_deadline_elapsed")
            if operation.provider_id:
                await self.observe_deploy(project, env, operation)
            elif operation.deploy_submitted_at:
                provider_id = await self.providers.find_deploy(project, env, operation)
                if not provider_id:
                    raise ProviderPending("render_submission_unconfirmed")
                await self.set_operation(operation.id, "deploying", provider_id=provider_id)
                raise ProviderPending("release_step")
            elif operation.action == "preview" and not operation.digest:
                await self.advance_build(project, operation)
            else:
                await self.send_deploy(project, env, operation)
        except HTTPException as exc:
            await self.finish(operation.id, "superseded", error=exc.detail["code"])
        except ProviderFailure as exc:
            fallback = await self.verify_fallback(project, env, operation)
            await self.finish(operation.id, "failed", error=str(exc), fallback=fallback)

    async def set_operation(self, deployment_id, status, **fields):
        async with SessionFactory() as db, db.begin():
            await self.locked(db)
            operation = await db.get(Deployment, deployment_id)
            if operation.status != status:
                record(db, operation, status)
            operation.status = status
            operation.error = None
            for name, value in fields.items():
                setattr(operation, name, value)

    async def advance_build(self, project, operation):
        if operation.build_run:
            digest = await self.providers.build_digest(project, operation)
            await self.set_operation(operation.id, "validating", digest=digest)
        elif operation.build_submitted_at:
            run = await self.providers.find_run(project, operation)
            if not run:
                raise ProviderPending("build_submission_unconfirmed")
            await self.set_operation(operation.id, "building", build_run=run)
        else:
            if not future(operation.deadline):
                raise ProviderFailure("release_deadline_elapsed_before_build")
            await self.validate_source(operation, project)
            await self.set_operation(operation.id, "building", build_submitted_at=utcnow())
            run = await self.providers.dispatch(project, operation)
            if run:
                await self.set_operation(operation.id, "building", build_run=run)
        raise ProviderPending("release_step")

    async def send_deploy(self, project, env, operation):
        if not future(operation.deadline):
            raise ProviderFailure("release_deadline_elapsed_before_deploy")
        ci = await self.providers.ci(project, operation.head_sha) if operation.action == "promote" else None
        if ci and ci.state == "unavailable":
            raise ProviderPending("github_ci_unavailable")
        await self.validate_source(operation, project)
        if operation.action == "promote":
            async with SessionFactory() as db:
                approval = await db.get(ReleaseApproval, operation.approval_id)
            try:
                await self.verify_preview(approval.preview_id)
            except ProviderFailure as exc:
                raise HTTPException(409, detail={"code": str(exc)}) from exc
        if operation.action == "restore" and not self.providers.fake:
            await self.providers.verify_registry(project.image, operation.digest)
        async with SessionFactory() as db, db.begin():
            await self.locked(db)
            latest = await db.get(Deployment, operation.id)
            target = await db.get(Environment, (project.id, env.name))
            if target.active_id != latest.id or latest.deploy_submitted_at:
                raise LeaseLost
            if operation.action == "promote":
                approval = await db.get(ReleaseApproval, operation.approval_id)
                snapshot = await promotion_gate(db, approval)
                require_ci(ci, snapshot.head_sha, fake=self.providers.fake)
                record(db, latest, "required_ci_verified", ci=ci.read())
                record(db, latest, "live_preview_verified", preview_id=approval.preview_id,
                       digest=approval.digest, revision=approval.head_sha)
            if operation.action == "preview":
                check_snapshot(await db.get(ReviewSnapshot, operation.review_id))
                if target.expires_at and not future(target.expires_at):
                    raise HTTPException(409, detail={"code": "preview_expired"})
            latest.deploy_submitted_at = utcnow()
            latest.status = "deploying"
            record(db, latest, "render_submission_started")
        provider_id = await self.providers.submit_render(project, env, operation)
        await self.set_operation(operation.id, "deploying", provider_id=provider_id)
        raise ProviderPending("release_step")

    async def observe_deploy(self, project, env, operation):
        state = await self.providers.observe(project, env, operation)
        if operation.provider_status != state.status:
            async with SessionFactory() as db, db.begin():
                await self.locked(db)
                latest = await db.get(Deployment, operation.id)
                latest.provider_status = state.status
                record(db, latest, "provider_status", status=state.status)
            operation.provider_status = state.status
        if state.status in RENDER_FAILURES:
            raise ProviderFailure(f"render_{state.status}")
        if state.status in RENDER_PENDING:
            raise ProviderPending("render_deploy_pending")
        if state.status != "live":
            raise ProviderPending("render_status_unknown")
        if state.digest != operation.digest:
            if operation.action == "preview" and not future(operation.deadline):
                raise ProviderFailure("preview_digest_mismatch")
            raise ProviderPending("render_digest_mismatch")
        if operation.status not in {"verifying", "reconciling"}:
            await self.set_operation(operation.id, "verifying")
        try:
            healthy = await self.providers.probe(env, operation.head_sha)
        except httpx.HTTPError:
            healthy = False
        if not healthy:
            if operation.action == "preview" and not future(operation.deadline):
                raise ProviderFailure("preview_verification_deadline_elapsed")
            raise ProviderPending("service_probe_pending")
        changed = False
        try:
            await self.validate_source(operation, project)
        except HTTPException:
            changed = True
        except httpx.HTTPError:
            async with SessionFactory() as db, db.begin():
                await self.locked(db)
                latest = await db.get(Deployment, operation.id)
                record(db, latest, "post_submission_revision_unconfirmed")
        await self.finish(
            operation.id, "ready" if operation.action == "preview" else "succeeded", changed=changed
        )

    async def verify_fallback(self, project, env, operation):
        if env.name != "staging" or not operation.previous_id:
            return False
        async with SessionFactory() as db:
            previous = await db.get(Deployment, operation.previous_id)
        try:
            state = await self.providers.observe(project, env, previous)
            return (
                state.status == "live"
                and state.digest == previous.digest
                and await self.providers.probe(env, previous.head_sha)
            )
        except (httpx.HTTPError, ValueError, KeyError):
            return False

    async def finish(self, deployment_id, status, *, error=None, fallback=None, changed=False):
        async with SessionFactory() as db, db.begin():
            await self.locked(db)
            operation = await db.get(Deployment, deployment_id)
            await self.complete_operation(
                db, operation, status, error=error, fallback=fallback, changed=changed,
            )

    async def complete_operation(self, db, operation, status, *, error=None, fallback=None, changed=False):
        env = await db.get(Environment, (operation.project_id, operation.environment))
        operation.status, operation.error = status, error
        operation.fallback_verified = fallback
        if changed:
            record(db, operation, "revision_changed_after_submission")
        record(db, operation, status, error=error, fallback_verified=fallback)
        env.active_id = None
        if status in {"ready", "succeeded"}:
            if env.name == "staging" and env.live_id:
                prior = await db.get(Deployment, env.live_id)
                if prior and prior.digest != operation.digest:
                    env.previous_id = prior.id
            env.live_id = operation.id
            if status == "ready":
                expires = utcnow() + timedelta(minutes=self.settings.preview_ttl_minutes)
                env.expires_at = utcnow() if changed or env.expires_at else expires
            if operation.action == "cleanup":
                env.owner_id = env.expires_at = None
        elif operation.action == "preview":
            if operation.provider_id:
                env.expires_at = utcnow()
            elif not env.expires_at:
                env.owner_id = None
