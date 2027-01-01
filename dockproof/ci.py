"""GitHub CI evidence for one exact commit."""

import re
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

import httpx

from dockproof.config import Settings

GITHUB_API = "https://api.github.com"
CI_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10"}
GITHUB_ACTIONS_APP_ID = 15368
SHA = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True)
class Check:
    name: str
    state: str
    url: str | None = None
    run_id: int | None = None


@dataclass(frozen=True)
class CIResult:
    head_sha: str
    state: str
    checks: tuple[Check, ...] = ()
    simulated: bool = False

    def read(self) -> dict:
        return asdict(self)

    @classmethod
    def from_record(cls, data: dict) -> "CIResult":
        return cls(data["head_sha"], data["state"],
                   tuple(Check(**check) for check in data["checks"]), data["simulated"])


def simulated_ci(head_sha: str, state: str = "passed") -> CIResult:
    return CIResult(head_sha, state, (Check("dockproof-ci", state),), simulated=True)


def parse_check(payload: dict, name: str, head_sha: str) -> Check:
    matching = [
        run for run in payload["check_runs"]
        if run.get("name") == name
        and run.get("head_sha") == head_sha
        and (run.get("app") or {}).get("id") == GITHUB_ACTIONS_APP_ID
    ]
    # A colliding job name is ambiguous. Use a unique required job name.
    if len(matching) != 1 or payload["total_count"] > len(payload["check_runs"]):
        return Check(name, "ambiguous" if matching else "missing")
    run = matching[0]
    conclusion = run.get("conclusion")
    state = (
        "pending" if run.get("status") != "completed" else
        "passed" if conclusion == "success" else "failed"
    )
    url = urlsplit(run.get("details_url") or "")
    link = url.geturl() if url.scheme == "https" and url.netloc == "github.com" else None
    return Check(name, state, link, run["id"])


async def github_ci(
    settings: Settings,
    client: httpx.AsyncClient,
    repository: str,
    head_sha: str,
    *,
    token: str = "",
) -> CIResult:
    names = settings.required_checks
    if not names:
        return CIResult(head_sha, "unconfigured")
    if not SHA.fullmatch(head_sha) or not re.fullmatch(r"[\w.-]+/[\w.-]+", repository):
        return CIResult(head_sha, "unavailable")
    headers = {**CI_HEADERS, "Authorization": f"Bearer {token}"} if token else CI_HEADERS
    checks = []
    try:
        for name in names:
            response = await client.get(
                f"{GITHUB_API}/repos/{repository}/commits/{head_sha}/check-runs",
                headers=headers,
                params={"check_name": name, "app_id": GITHUB_ACTIONS_APP_ID,
                        "filter": "latest", "per_page": 100},
            )
            response.raise_for_status()
            checks.append(parse_check(response.json(), name, head_sha))
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return CIResult(head_sha, "unavailable")
    states = {check.state for check in checks}
    state = next((item for item in ("failed", "ambiguous", "missing", "pending") if item in states), "passed")
    return CIResult(head_sha, state, tuple(checks))
