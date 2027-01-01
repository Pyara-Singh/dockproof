"""Network adapters for exact GitHub builds and image-backed Render deploys."""

import asyncio
import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from dockproof.ci import CIResult, github_ci, simulated_ci
from dockproof.releases import DIGEST, SHA

GITHUB = "https://api.github.com"
RENDER = "https://api.render.com/v1"
API_VERSION = "2026-03-10"
RENDER_FAILURES = {"build_failed", "update_failed", "pre_deploy_failed", "canceled", "cancelled"}
RENDER_PENDING = {
    "created",
    "queued",
    "build_in_progress",
    "pre_deploy_in_progress",
    "update_in_progress",
}


class ProviderPending(Exception):
    """A known or ambiguous operation can still converge."""


class ProviderFailure(Exception):
    """The provider or its evidence established a terminal failure."""


@dataclass(frozen=True)
class Revision:
    base: str
    head: str
    open: bool
    eligible: bool
    payload: dict

    @property
    def lifecycle(self) -> str:
        if self.payload.get("merged"):
            return "merged"
        if not self.open:
            return "closed"
        return "draft" if self.payload.get("draft") else "open"


@dataclass(frozen=True)
class Observation:
    status: str
    digest: str | None


def same_revision(left: Revision, right: Revision) -> bool:
    return (left.base, left.head, left.lifecycle, left.eligible) == (
        right.base,
        right.head,
        right.lifecycle,
        right.eligible,
    )


def fake_digest(sha: str) -> str:
    return "sha256:" + hashlib.sha256(sha.encode()).hexdigest()


def release_run_titles(deployment_id: str) -> set[str]:
    return {f"DockProof release {deployment_id}", f"PR2 release {deployment_id}"}


class Providers:
    def __init__(self, settings, client: httpx.AsyncClient, *, worker=False):
        self.settings = settings
        self.client = client
        self.fake = settings.release_provider == "fake"
        self.github = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION}
        self.render = {"Authorization": f"Bearer {settings.render_api_key}"} if worker else {}
        if worker and settings.github_token:
            self.github["Authorization"] = f"Bearer {settings.github_token}"

    async def get(self, url, *, headers=None, params=None):
        response = await self.client.get(url, headers=headers, params=params)
        response.raise_for_status()
        return response.json()

    async def revision(self, project, number: int) -> Revision:
        payload = await self.get(
            f"{GITHUB}/repos/{project.repository}/pulls/{number}", headers=self.github
        )
        base, head = payload["base"], payload["head"]
        base_sha, head_sha = base["sha"], head["sha"]
        if (
            base["repo"]["id"] != project.repository_id
            or not re.fullmatch(SHA, base_sha)
            or not re.fullmatch(SHA, head_sha)
        ):
            raise ProviderFailure("invalid_github_revision")
        eligible = (
            not payload.get("draft")
            and base["ref"] == project.branch
            and (head.get("repo") or {}).get("id") == project.repository_id
            and head["ref"].startswith(self.settings.release_head_prefix)
            and payload.get("author_association") in {"OWNER", "MEMBER", "COLLABORATOR"}
        )
        return Revision(base_sha, head_sha, payload["state"] == "open", eligible, payload)

    async def ci(self, project, head_sha: str) -> CIResult:
        if self.fake:
            return simulated_ci(head_sha)
        token = self.settings.github_token if "Authorization" in self.github else ""
        return await github_ci(self.settings, self.client, project.repository, head_sha, token=token)

    async def dispatch(self, project, operation) -> str | None:
        if self.fake:
            return "1"
        response = await self.client.post(
            f"{GITHUB}/repos/{project.repository}/actions/workflows/{project.workflow}/dispatches",
            headers=self.github,
            json={
                "ref": project.branch,
                "inputs": {
                    "deployment_id": operation.id,
                    "head_sha": operation.head_sha,
                },
            },
        )
        self.check_submission(response, "build_dispatch")
        return str(response.json()["workflow_run_id"]) if response.content else None

    async def find_run(self, project, operation) -> str | None:
        if self.fake:
            return "1"
        runs = await self.get(
            f"{GITHUB}/repos/{project.repository}/actions/workflows/{project.workflow}/runs",
            headers=self.github,
            params={"event": "workflow_dispatch", "branch": project.branch, "per_page": 50},
        )
        hits = [
            run
            for run in runs["workflow_runs"]
            if run.get("display_title") in release_run_titles(operation.id)
        ]
        return str(hits[0]["id"]) if len(hits) == 1 else None

    async def build_digest(self, project, operation) -> str:
        if self.fake:
            return fake_digest(operation.head_sha)
        run_root = f"{GITHUB}/repos/{project.repository}/actions/runs/{operation.build_run}"
        run = await self.get(run_root, headers=self.github)
        if (
            run.get("display_title") not in release_run_titles(operation.id)
            or run.get("head_branch") != project.branch
            or run.get("event") != "workflow_dispatch"
            or (run.get("repository") or {}).get("id") != project.repository_id
        ):
            raise ProviderFailure("workflow_run_mismatch")
        if run["status"] != "completed":
            raise ProviderPending("build_running")
        if run.get("conclusion") != "success":
            raise ProviderFailure("workflow_failed")
        artifacts = await self.get(run_root + "/artifacts", headers=self.github)
        artifacts = [
            artifact
            for artifact in artifacts["artifacts"]
            if artifact["name"] == "release" and not artifact["expired"]
        ]
        if len(artifacts) != 1 or artifacts[0]["size_in_bytes"] > 65536:
            raise ProviderFailure("release_artifact_missing_or_invalid")
        url = f"{GITHUB}/repos/{project.repository}/actions/artifacts/{artifacts[0]['id']}/zip"
        archive = bytearray()
        async with self.client.stream(
            "GET", url, headers=self.github, follow_redirects=True
        ) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes():
                archive.extend(chunk)
                if len(archive) > 65536:
                    raise ProviderFailure("release_artifact_too_large")
        digest = validate_artifact(
            bytes(archive), project.repository_id, operation.id, operation.head_sha
        )
        await self.verify_registry(project.image, digest)
        return digest

    async def verify_registry(self, image: str, digest: str):
        path = image.removeprefix("ghcr.io/")
        token = await self.get(
            "https://ghcr.io/token",
            params={
                "service": "ghcr.io",
                "scope": f"repository:{path}:pull",
            },
        )
        response = await self.client.head(
            f"https://ghcr.io/v2/{path}/manifests/{digest}",
            headers={
                "Authorization": f"Bearer {token['token']}",
                "Accept": "application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json",
            },
        )
        response.raise_for_status()
        if response.headers.get("Docker-Content-Digest") != digest:
            raise ProviderFailure("registry_digest_mismatch")

    @staticmethod
    def check_submission(response, action):
        if response.is_success:
            return
        if response.status_code in {400, 401, 403, 404, 422}:
            raise ProviderFailure(f"{action}_rejected_{response.status_code}")
        raise ProviderPending(f"{action}_response_uncertain")

    async def submit_render(self, project, env, operation) -> str:
        if self.fake:
            return operation.id
        response = await self.client.post(
            f"{RENDER}/services/{env.service_id}/deploys",
            headers=self.render,
            json={
                "imageUrl": f"{project.image}@{operation.digest}",
            },
        )
        self.check_submission(response, "render_deploy")
        return response.json()["id"]

    async def find_deploy(self, project, env, operation) -> str | None:
        if self.fake:
            return operation.id
        records = await self.get(
            f"{RENDER}/services/{env.service_id}/deploys", headers=self.render, params={"limit": 20}
        )
        submitted = operation.deploy_submitted_at.replace(tzinfo=UTC)
        matches = []
        for item in records:
            deploy = item["deploy"]
            created = datetime.fromisoformat(deploy["createdAt"].replace("Z", "+00:00"))
            delta = created - submitted
            trigger = deploy.get("trigger")
            if (
                trigger == "api"
                and -timedelta(seconds=5) <= delta <= timedelta(minutes=2)
                and render_image_matches(deploy, project.image, operation.digest)
            ):
                matches.append(deploy["id"])
        return matches[0] if len(matches) == 1 else None

    async def observe(self, project, env, operation) -> Observation:
        if self.fake:
            fail = (
                env.name == "staging"
                and operation.action == "promote"
                and operation.head_sha.endswith("2")
            )
            return Observation("update_failed" if fail else "live", operation.digest)
        deploy = await self.get(
            f"{RENDER}/services/{env.service_id}/deploys/{operation.provider_id}",
            headers=self.render,
        )
        if deploy.get("id") != operation.provider_id:
            raise ProviderPending("render_deploy_id_mismatch")
        matches = render_image_matches(deploy, project.image, operation.digest)
        return Observation(str(deploy["status"])[:60], operation.digest if matches else None)

    async def probe(self, env, expected: str) -> bool:
        if self.fake:
            return True
        health, version = await asyncio.gather(
            self.client.get(env.url + "/healthz", timeout=5),
            self.client.get(env.url + "/version", timeout=5),
        )
        if health.status_code != 200 or version.status_code != 200:
            return False
        try:
            readiness, revision = health.json(), version.json()
        except ValueError:
            return False
        return (
            isinstance(readiness, dict) and readiness.get("ok") is True
            and isinstance(revision, dict) and revision.get("revision") == expected
        )

    async def verify_live_preview(self, project, env, operation) -> bool:
        if not self.fake and not operation.provider_id:
            return False
        state = await self.observe(project, env, operation)
        return (
            state.status == "live" and state.digest == operation.digest
            and await self.probe(env, operation.head_sha)
        )


def render_image_matches(deploy: dict, image: str, digest: str) -> bool:
    data = deploy.get("image") or {}
    path = data.get("ref") or ""
    resolved = data.get("sha")
    # The API reports the resolved SHA separately on tagged image deploys.
    return path.split("@", 1)[0].split(":", 1)[0] == image and resolved == digest


def validate_artifact(raw: bytes, repository: int, deployment: str, sha: str) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            member = archive.getinfo("release.json")
            if len(archive.infolist()) != 1 or member.file_size > 8192:
                raise ValueError("Invalid release artifact size")
            data = json.loads(archive.read(member))
        digest = data["image_digest"]
        if (
            data["deployment_id"] == deployment
            and type(data["github_repository_id"]) is int
            and data["github_repository_id"] == repository
            and data["head_sha"] == sha
            and isinstance(digest, str)
            and re.fullmatch(DIGEST, digest)
        ):
            return digest
    except (ValueError, KeyError, TypeError, zipfile.BadZipFile):
        pass
    raise ProviderFailure("release_artifact_mismatch")
