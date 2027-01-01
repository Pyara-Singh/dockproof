"""Standalone review evidence, used by the local demo and non-managed webhooks."""

import json

import httpx
import structlog

from dockproof.ci import github_ci, simulated_ci
from dockproof.config import Settings
from dockproof.database import SessionFactory
from dockproof.github import GitHubClient, format_review_comment
from dockproof.models import Decision, TaskStatus
from dockproof.repository import (
    complete_review,
    fail_review,
    get_review,
    mark_review_running,
    prepare_tasks,
    save_agent_result,
)
from dockproof.schemas import AgentResult
from dockproof.storage import build_artifact_store

LOG = structlog.get_logger(__name__)
FIXTURES = {"secure-fix": "passed", "incomplete-fix": "missing", "risky-change": "failed"}


class ReviewOrchestrator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.artifacts = build_artifact_store(settings)

    async def run(self, review_id: str) -> None:
        try:
            async with SessionFactory() as db:
                review = await get_review(db, review_id)
                if review is None:
                    return
                await mark_review_running(db, review)
                pull = review.pull_request
                scenario = pull.head_ref.removeprefix("demo/")
                if pull.repository in {"DockProof/demo", "PR_Agent/demo"} and scenario in FIXTURES:
                    result = simulated_ci(pull.head_sha, FIXTURES[scenario])
                else:
                    async with httpx.AsyncClient(timeout=8) as client:
                        result = await github_ci(
                            self.settings, client, pull.repository, pull.head_sha,
                            token=self.settings.github_token,
                        )

                decision, task_status, summary = {
                    "passed": (Decision.pass_review, TaskStatus.passed, "Required CI passed."),
                    "failed": (Decision.blocked, TaskStatus.failed, "Required CI failed."),
                }.get(result.state, (Decision.needs_work, TaskStatus.failed, "Required CI is not verified."))
                evidence = result.read()
                tasks = await prepare_tasks(db, review, [("ci", "Required GitHub CI")])
                await save_agent_result(db, tasks["ci"], AgentResult(
                    role="ci", title="Required GitHub CI", status=task_status,
                    summary=summary, evidence=evidence,
                ))
                artifact = await self.artifacts.put_text(
                    f"reviews/{review_id}/ci-evidence.json", json.dumps(evidence, indent=2),
                    "application/json",
                )
                await complete_review(
                    db, review, decision=decision, summary=summary, alignment_score=None,
                    risk_score=None, artifact_uri=artifact,
                )
                repository, number = pull.repository, pull.number
            if self.settings.github_comments_enabled and not result.simulated:
                await self.comment(repository, number, evidence)
        except Exception:
            LOG.exception("review_failed", review_id=review_id)
            async with SessionFactory() as db:
                review = await get_review(db, review_id)
                if review is not None:
                    await fail_review(db, review, "GitHub CI evidence could not be recorded.")

    async def comment(self, repository: str, number: int, evidence: dict) -> None:
        try:
            await GitHubClient(self.settings).post_comment(
                repository, number, format_review_comment(evidence),
            )
        except httpx.HTTPError:
            LOG.warning("github_ci_comment_failed", repository=repository, number=number)
