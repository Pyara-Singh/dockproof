"""Durable state for a registered release project."""

from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from dockproof.database import Base
from dockproof.models import utcnow


def new_id() -> str:
    return str(uuid4())


class Project(Base):
    __tablename__ = "release_projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    repository_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    repository: Mapped[str] = mapped_column(String(255))
    branch: Mapped[str] = mapped_column(String(255))
    workflow: Mapped[str] = mapped_column(String(255))
    image: Mapped[str] = mapped_column(String(255))
    revision: Mapped[int] = mapped_column(Integer, default=0)
    worker_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_owner: Mapped[str | None] = mapped_column(String(36))
    worker_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewSnapshot(Base):
    __tablename__ = "release_review_snapshots"
    __table_args__ = (
        UniqueConstraint("project_id", "number", "base_sha", "head_sha"),
        Index("ix_release_current_pr", "project_id", "number", "current"),
    )

    review_id: Mapped[str] = mapped_column(ForeignKey("review_sessions.id"), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("release_projects.id"))
    number: Mapped[int] = mapped_column(Integer)
    base_sha: Mapped[str] = mapped_column(String(40))
    head_sha: Mapped[str] = mapped_column(String(40))
    current: Mapped[bool] = mapped_column(Boolean, default=True)
    eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    lifecycle: Mapped[str | None] = mapped_column(String(12))


class Delivery(Base):
    __tablename__ = "release_deliveries"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("release_projects.id"))
    number: Mapped[int] = mapped_column(Integer)
    event: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(25), default="queued")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Environment(Base):
    __tablename__ = "release_environments"

    project_id: Mapped[str] = mapped_column(ForeignKey("release_projects.id"), primary_key=True)
    name: Mapped[str] = mapped_column(String(10), primary_key=True)
    service_id: Mapped[str] = mapped_column(String(255))
    url: Mapped[str] = mapped_column(String(500))
    active_id: Mapped[str | None] = mapped_column(String(36))
    latest_id: Mapped[str | None] = mapped_column(String(36))
    live_id: Mapped[str | None] = mapped_column(String(36))
    previous_id: Mapped[str | None] = mapped_column(String(36))
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("review_sessions.id"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Deployment(Base):
    __tablename__ = "release_deployments"
    __table_args__ = (
        UniqueConstraint("project_id", "actor", "action", "request_key"),
        Index("ix_release_deployment_history", "project_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("release_projects.id"))
    environment: Mapped[str] = mapped_column(String(10))
    action: Mapped[str] = mapped_column(String(12))
    review_id: Mapped[str | None] = mapped_column(ForeignKey("review_sessions.id"))
    approval_id: Mapped[str | None] = mapped_column(String(36))
    previous_id: Mapped[str | None] = mapped_column(String(36))
    actor: Mapped[int] = mapped_column(BigInteger)
    request_key: Mapped[str | None] = mapped_column(String(120))
    fingerprint: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(25), default="queued")
    head_sha: Mapped[str] = mapped_column(String(40))
    digest: Mapped[str | None] = mapped_column(String(71))
    build_run: Mapped[str | None] = mapped_column(String(40))
    build_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deploy_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_id: Mapped[str | None] = mapped_column(String(255))
    provider_status: Mapped[str | None] = mapped_column(String(60))
    error: Mapped[str | None] = mapped_column(String(300))
    fallback_verified: Mapped[bool | None] = mapped_column(Boolean)
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class ReleaseApproval(Base):
    __tablename__ = "release_approvals"
    __table_args__ = (UniqueConstraint("preview_id", "actor"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("release_projects.id"))
    review_id: Mapped[str] = mapped_column(ForeignKey("review_sessions.id"))
    preview_id: Mapped[str] = mapped_column(ForeignKey("release_deployments.id"))
    base_sha: Mapped[str] = mapped_column(String(40))
    head_sha: Mapped[str] = mapped_column(String(40))
    digest: Mapped[str] = mapped_column(String(71))
    actor: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReleaseJob(Base):
    __tablename__ = "release_jobs"
    __table_args__ = (Index("ix_release_job_ready", "state", "run_after", "lease_until"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("release_projects.id"))
    kind: Mapped[str] = mapped_column(String(12))
    reference: Mapped[str] = mapped_column(String(100))
    dedupe_key: Mapped[str] = mapped_column(String(160), unique=True)
    state: Mapped[str] = mapped_column(String(15), default="queued")
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(300))
    result: Mapped[dict | None] = mapped_column(JSON)


class DeploymentEvent(Base):
    __tablename__ = "release_events"
    __table_args__ = (Index("ix_release_event_timeline", "deployment_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    deployment_id: Mapped[str] = mapped_column(ForeignKey("release_deployments.id"))
    actor: Mapped[int] = mapped_column(BigInteger, default=0)
    kind: Mapped[str] = mapped_column(String(40))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DashboardSession(Base):
    __tablename__ = "dashboard_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor: Mapped[int] = mapped_column(BigInteger)
    login: Mapped[str] = mapped_column(String(100))
    csrf: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
