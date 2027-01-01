import asyncio
import hashlib
import hmac
import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from dockproof.api import app
from dockproof.ci import CIResult, simulated_ci
from dockproof.config import get_settings
from dockproof.database import SessionFactory
from dockproof.models import utcnow
from dockproof.release_models import Deployment, Environment, Project, ReleaseJob, ReviewSnapshot
from dockproof.release_providers import (
    Observation,
    ProviderFailure,
    ProviderPending,
    Providers,
    Revision,
    render_image_matches,
    validate_artifact,
)
from dockproof.release_worker import ReleaseWorker
from dockproof.routes.deployments import worker_check

API = "/api/v1"
ORIGIN = "http://localhost:3000"


def test_release_artifact_and_resolved_render_digest():
    digest = "sha256:" + "e" * 64
    base = {
        "github_repository_id": 12,
        "deployment_id": "sample",
        "head_sha": "a" * 40,
        "image_digest": digest,
    }

    def artifact(**changes):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("release.json", json.dumps({**base, **changes}))
        return output.getvalue()

    assert validate_artifact(artifact(), 12, "sample", "a" * 40) == digest
    for change in (
        {"deployment_id": "other"},
        {"github_repository_id": 11},
        {"head_sha": "b" * 40},
        {"image_digest": "latest"},
    ):
        with pytest.raises(ProviderFailure):
            validate_artifact(artifact(**change), 12, "sample", "a" * 40)
    image = "ghcr.io/user/demo"
    assert render_image_matches(
        {"image": {"ref": f"{image}@{digest}", "sha": digest}}, image, digest
    )
    assert not render_image_matches({"image": {"ref": f"{image}@{digest}"}}, image, digest)


def test_fake_release_pipeline_and_reconciliation(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "release_provider", "fake")
    monkeypatch.setattr(settings, "github_webhook_secret", "test-webhook-secret")
    with TestClient(app) as client:
        environments_url = f"{API}/projects/demo/environments"
        assert client.get(f"{API}/system/status").json() == {
            "api": "online",
            "database": "online",
            "release_worker": "offline",
        }
        assert client.get(environments_url).status_code == 401
        assert client.post(f"{API}/auth/local", follow_redirects=False).status_code == 403
        assert (
            client.post(
                f"{API}/auth/local", headers={"Origin": ORIGIN}, follow_redirects=False
            ).status_code
            == 303
        )
        csrf = client.get(f"{API}/auth/session").json()["csrf"]

        def post(path, payload=None, key=None):
            headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
            if key:
                headers["Idempotency-Key"] = key
            return client.post(API + path, json=payload, headers=headers)

        def operation(id):
            return client.get(f"{API}/deployments/{id}").json()

        def env(name):
            return next(
                target
                for target in client.get(environments_url).json()["items"]
                if target["name"] == name
            )

        def make_review(variant):
            result = post(f"/projects/demo/demo-review?variant={variant}")
            assert result.status_code == 202, result.text
            id = result.json()["review_id"]
            review = client.get(f"{API}/reviews/{id}").json()
            assert review["managed"]
            assert not review["tasks"]
            assert post(f"/reviews/{id}/decision", {"decision": "approve"}).json()["detail"]["code"] == "digest_approval_required"
            return id, {field: review["pull_request"][field] for field in ("base_sha", "head_sha")}

        async def drain(adapter=None, *, once=False, restart=False):
            async with httpx.AsyncClient() as transport:
                worker = ReleaseWorker(
                    settings,
                    adapter or Providers(settings, transport),
                    worker_id="test-worker-2" if restart else "test-worker",
                )
                for _ in range(20):
                    if not await worker.run_once() or once:
                        break

        async def expire():
            async with SessionFactory() as db, db.begin():
                target = await db.get(Environment, ("demo", "preview"))
                target.expires_at = utcnow() - timedelta(seconds=1)

        async def simulate_dead_worker(deployment_id):
            past = utcnow() - timedelta(seconds=1)
            async with SessionFactory() as db, db.begin():
                project = await db.get(Project, "demo")
                project.worker_until = past
                job = await db.scalar(
                    select(ReleaseJob).where(ReleaseJob.reference == deployment_id)
                )
                job.state, job.lease_owner, job.lease_until = "running", "dead", past

        baseline, assertions = make_review("baseline")
        update, update_assertions = make_review("update")
        preview_url = f"/reviews/{baseline}/preview"
        assert (
            client.post(
                API + preview_url,
                json=assertions,
                headers={"Idempotency-Key": "no-csrf", "Origin": ORIGIN},
            ).status_code
            == 403
        )
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = [
                task.result()
                for task in [
                    pool.submit(post, preview_url, assertions, "same-click"),
                    pool.submit(post, preview_url, assertions, "same-click"),
                ]
            ]
        assert [response.status_code for response in responses] == [202, 202]
        first = responses[0].json()["deployment_id"]
        assert responses[1].json()["deployment_id"] == first
        assert (
            post(preview_url, update_assertions, "same-click").json()["detail"]["code"]
            == "idempotency_conflict"
        )
        assert (
            post(f"/reviews/{update}/preview", update_assertions, "busy").json()["detail"]["code"]
            == "preview_busy"
        )

        slot = client.get(f"{API}/reviews/{update}/release").json()["preview_slot"]
        assert slot["busy"] and slot["owner_review_id"] == baseline
        assert client.get(f"{API}/reviews/invalid/release").status_code == 404

        # Bad signatures fail before parsing. Valid redeliveries enqueue one job.
        body = json.dumps(
            {"action": "synchronize", "number": 123, "repository": {"id": 1}}
        ).encode()
        signature = "sha256=" + hmac.new(b"test-webhook-secret", body, hashlib.sha256).hexdigest()
        delivery_headers = {"x-github-delivery": "test-delivery", "x-github-event": "pull_request"}
        assert (
            client.post(
                f"{API}/webhooks/github", content=body, headers=delivery_headers
            ).status_code
            == 401
        )
        monkeypatch.setattr(settings, "release_provider", "render")
        monkeypatch.setattr(settings, "release_repository_id", 1)
        delivery_headers["x-hub-signature-256"] = signature
        assert (
            client.post(f"{API}/webhooks/github", content=body, headers=delivery_headers).json()[
                "duplicate"
            ]
            is False
        )
        assert (
            client.post(f"{API}/webhooks/github", content=body, headers=delivery_headers).json()[
                "duplicate"
            ]
            is True
        )
        delivery_headers["x-github-delivery"] = "late-delivery"
        stale_body = json.dumps(
            {
                "action": "synchronize",
                "number": 123,
                "repository": {"id": 1},
                "pull_request": {"head": {"sha": "c" * 40}},
            }
        ).encode()
        delivery_headers["x-hub-signature-256"] = (
            "sha256="
            + hmac.new(
                b"test-webhook-secret",
                stale_body,
                hashlib.sha256,
            ).hexdigest()
        )
        assert (
            client.post(
                f"{API}/webhooks/github", content=stale_body, headers=delivery_headers
            ).status_code
            == 202
        )
        monkeypatch.setattr(settings, "release_provider", "fake")

        class SimulatedProvider(Providers):
            submissions = 0
            missing_version = True
            wrong_digest = True

            async def revision(self, _project, number):
                assert number == 123
                return Revision(
                    base="a" * 40,
                    head="b" * 40,
                    open=True,
                    eligible=False,
                    payload={
                        "number": number,
                        "base": {"sha": "a" * 40},
                        "head": {"sha": "b" * 40},
                    },
                )

            async def submit_render(self, project, target, deploy):
                self.submissions += 1
                raise httpx.ReadTimeout("response dropped")

            async def observe(self, project, target, deploy):
                if self.wrong_digest:
                    return Observation("live", "sha256:" + "f" * 64)
                return await super().observe(project, target, deploy)

            async def probe(self, target, expected):
                return not self.missing_version

        adapter = SimulatedProvider(settings, None)
        client.portal.call(drain, adapter)

        async def snapshots():
            async with SessionFactory() as db:
                return (
                    await db.scalars(select(ReviewSnapshot).where(ReviewSnapshot.number == 123))
                ).all()

        refreshed = client.portal.call(snapshots)
        assert [(row.head_sha, row.current) for row in refreshed] == [("b" * 40, True)]
        assert operation(first)["status"] == "reconciling"
        assert operation(first)["error"]["code"] == "render_digest_mismatch"
        assert adapter.submissions == 1
        adapter.wrong_digest = False
        client.portal.call(drain, adapter)
        assert operation(first)["status"] != "ready"
        assert adapter.submissions == 1
        adapter.missing_version = False
        client.portal.call(drain, adapter)
        assert operation(first)["status"] == "ready"
        digest = operation(first)["digest"]
        async def check_through_worker():
            async def verify():
                async with SessionFactory() as db:
                    return await worker_check(db, await db.get(Project, "demo"), "verify", first)

            request = asyncio.create_task(verify())
            try:
                async with asyncio.timeout(5):
                    while not request.done():
                        await asyncio.sleep(0.1)
                        await drain(once=True)
                return await request
            finally:
                if not request.done():
                    request.cancel()

        worker_evidence = client.portal.call(check_through_worker)
        assert worker_evidence.state == "passed"
        assert worker_evidence.head_sha == assertions["head_sha"]
        assert worker_evidence.checks[0].name == "dockproof-ci"
        approval_url = f"/deployments/{first}/approval"
        assert post(approval_url, {**assertions, "digest": "sha256:" + "0" * 64}).status_code == 409
        original_ci = Providers.ci

        async def failed_ci(self, project, sha):
            return simulated_ci(sha, "failed")

        async def wrong_commit_ci(self, project, sha):
            return simulated_ci("e" * 40)

        async def unavailable_ci(self, project, sha):
            return CIResult(sha, "unavailable", simulated=True)

        for ci_method, status, code in (
            (failed_ci, 409, "required_ci_failed"),
            (wrong_commit_ci, 409, "revision_changed"),
            (unavailable_ci, 503, "github_ci_unavailable"),
        ):
            monkeypatch.setattr(Providers, "ci", ci_method)
            rejected = post(approval_url, {**assertions, "digest": digest})
            assert rejected.status_code == status, rejected.text
            assert rejected.json()["detail"]["code"] == code
        monkeypatch.setattr(Providers, "ci", original_ci)
        original_probe = Providers.probe

        async def unhealthy_preview(self, target, sha):
            return target.name != "preview"

        monkeypatch.setattr(Providers, "probe", unhealthy_preview)
        rejected = post(approval_url, {**assertions, "digest": digest})
        assert rejected.json()["detail"]["code"] == "preview_unverified"
        monkeypatch.setattr(Providers, "probe", original_probe)
        approved = post(approval_url, {**assertions, "digest": digest})
        assert approved.status_code == 201, approved.text
        promote_url = f"/approvals/{approved.json()['id']}/promote"
        monkeypatch.setattr(Providers, "probe", unhealthy_preview)
        assert post(promote_url, key="unhealthy").json()["detail"]["code"] == "preview_unverified"
        monkeypatch.setattr(Providers, "probe", original_probe)
        monkeypatch.setattr(Providers, "ci", failed_ci)
        blocked = post(promote_url, key="ci-failed")
        assert blocked.json()["detail"]["code"] == "required_ci_failed"
        monkeypatch.setattr(Providers, "ci", original_ci)
        queued = post(promote_url, key="recheck-ci-at-worker")
        assert queued.status_code == 202, queued.text
        monkeypatch.setattr(Providers, "ci", failed_ci)
        client.portal.call(drain)
        abandoned = operation(queued.json()["deployment_id"])
        assert abandoned["error"]["code"] == "required_ci_failed"
        assert env("staging")["live"] is None
        monkeypatch.setattr(Providers, "ci", original_ci)
        queued = post(promote_url, key="recheck-preview-at-worker")
        assert queued.status_code == 202, queued.text
        monkeypatch.setattr(Providers, "probe", unhealthy_preview)
        client.portal.call(drain)
        assert operation(queued.json()["deployment_id"])["error"]["code"] == "preview_unverified"
        assert env("staging")["live"] is None
        monkeypatch.setattr(Providers, "probe", original_probe)
        promotion = post(promote_url, key="baseline-promote")
        assert promotion.status_code == 202, promotion.text
        live = promotion.json()["deployment_id"]
        client.portal.call(drain)
        assert env("staging")["live"]["id"] == live
        assert operation(live)["digest"] == digest

        client.portal.call(expire)
        client.portal.call(drain)
        assert operation(first)["status"] == "expired"
        assert env("preview")["live"]["action"] == "cleanup"
        assert env("preview")["owner_review_id"] is None
        assert post(promote_url, key="expired").json() == {"deployment_id": live}
        expired = post(approval_url, {**assertions, "digest": digest})
        assert expired.json()["detail"]["code"] == "preview_expired"

        def queue_promotion(id, revisions, key, run=True):
            queued = post(f"/reviews/{id}/preview", revisions, key + "-preview")
            assert queued.status_code == 202, queued.text
            preview = queued.json()["deployment_id"]
            client.portal.call(drain, None)
            approval = post(
                f"/deployments/{preview}/approval",
                {**revisions, "digest": operation(preview)["digest"]},
            )
            assert approval.status_code == 201, approval.text
            response = post(f"/approvals/{approval.json()['id']}/promote", key=key)
            assert response.status_code == 202, response.text
            if run:
                client.portal.call(drain)
            return response.json()["deployment_id"]

        candidate = queue_promotion(update, update_assertions, "update")
        assert operation(candidate)["status"] == "succeeded"
        assert env("staging")["previous_live_id"] == live
        candidate_approval = client.get(f"{API}/reviews/{update}/release").json()["approval"]["id"]
        repeat = post(f"/approvals/{candidate_approval}/promote", key="duplicate-new-key")
        assert repeat.json() == {"deployment_id": candidate}
        client.portal.call(drain)
        assert env("staging")["previous_live_id"] == live
        client.portal.call(expire)
        client.portal.call(drain)

        class PendingBuild(Providers):
            async def build_digest(self, project, operation):
                raise ProviderPending("build_running")

        attempt = post(f"/reviews/{update}/preview", update_assertions, "timeout-preview")
        attempt_id = attempt.json()["deployment_id"]
        pending_builder = PendingBuild(settings, None)
        client.portal.call(drain, pending_builder)
        assert operation(attempt_id)["status"] == "building"

        async def expire_build():
            async with SessionFactory() as db, db.begin():
                row = await db.get(Deployment, attempt_id)
                row.deadline = utcnow() - timedelta(seconds=1)

        client.portal.call(expire_build)
        client.portal.call(drain, pending_builder)
        assert operation(attempt_id)["status"] == "failed"
        assert operation(attempt_id)["error"]["code"] == "release_deadline_elapsed"
        assert env("preview")["owner_review_id"] is None

        bad, bad_assertions = make_review("staging-failure")
        failed = queue_promotion(bad, bad_assertions, "failure")
        assert operation(failed)["status"] == "failed"
        assert operation(failed)["fallback_verified"]
        assert env("staging")["live"]["id"] == candidate
        failed_release = client.get(f"{API}/reviews/{bad}/release").json()
        assert failed_release["promotion_id"] == failed
        assert failed_release["promotion_status"] == "failed"
        assert failed_release["promotion_error"] == "render_update_failed"
        assert client.get(f"{API}/system/status").json()["release_worker"] == "online"
        assert env("staging")["restore_target"] == {
            "id": live,
            "head_sha": assertions["head_sha"],
            "digest": digest,
        }

        stale = post(
            "/projects/demo/staging/restore",
            {"live_deployment_id": live},
            "stale-restore",
        )
        assert stale.json()["detail"]["code"] == "staging_version_changed"
        wrong_target = post(
            "/projects/demo/staging/restore",
            {"live_deployment_id": candidate, "restore_deployment_id": candidate},
            "stale-target",
        )
        assert wrong_target.status_code == 409
        assert wrong_target.json()["detail"]["code"] == "restore_target_changed"
        restore = post(
            "/projects/demo/staging/restore",
            {"live_deployment_id": candidate, "restore_deployment_id": live},
            "restore",
        )
        assert restore.status_code == 202, restore.text
        restored_id = restore.json()["deployment_id"]
        client.portal.call(simulate_dead_worker, restored_id)

        async def restart_worker():
            await drain(restart=True)

        client.portal.call(restart_worker)
        assert env("staging")["live"]["id"] == restored_id
        assert operation(restored_id)["digest"] == digest

        approval = client.get(f"{API}/reviews/{bad}/release").json()["approval"]
        response = post(f"/approvals/{approval['id']}/promote", key="inflight-stale")
        assert response.status_code == 202
        stale_id = response.json()["deployment_id"]
        retrying_release = client.get(f"{API}/reviews/{bad}/release").json()
        assert retrying_release["promotion_id"] == stale_id
        assert retrying_release["promotion_status"] == "queued"
        assert retrying_release["promotion_error"] is None

        async def change_revision():
            async with SessionFactory() as db, db.begin():
                snapshot = await db.get(ReviewSnapshot, bad)
                snapshot.current = False

        client.portal.call(change_revision)
        client.portal.call(restart_worker)
        assert operation(stale_id)["status"] == "superseded"
        assert operation(stale_id)["provider_status"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("health", "version", "expected"), [
    ({"ok": True}, {"revision": "a" * 40}, True),
    ({"ok": False}, {"revision": "a" * 40}, False),
    ({"ok": 1}, {"revision": "a" * 40}, False),
    ([], {"revision": "a" * 40}, False),
    ({"ok": True}, [], False),
    ({"ok": True}, {"revision": "b" * 40}, False),
])
async def test_public_probe_requires_explicit_health_and_an_exact_revision(health, version, expected):
    def handle(request):
        data = health if request.url.path == "/healthz" else version
        return httpx.Response(200, json=data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        settings = get_settings().model_copy(update={"release_provider": "render"})
        provider = Providers(settings, client)
        assert await provider.probe(SimpleNamespace(url="https://demo.invalid"), "a" * 40) is expected
