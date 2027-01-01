import httpx
import pytest

from dockproof.ci import GITHUB_ACTIONS_APP_ID, github_ci
from dockproof.config import Settings

SHA = "a" * 40


@pytest.mark.asyncio
@pytest.mark.parametrize(("changes", "state"), [
    ({}, "passed"),
    ({"head_sha": "b" * 40}, "missing"),
    ({"app": {"id": 1}}, "missing"),
    ({"status": "in_progress", "conclusion": None}, "pending"),
    ({"conclusion": "skipped"}, "failed"),
    ({"conclusion": "neutral"}, "failed"),
    ({"conclusion": "failure"}, "failed"),
    ({"conclusion": "cancelled"}, "failed"),
])
async def test_ci_requires_a_successful_actions_run_on_the_exact_sha(changes, state):
    def handle(request):
        assert request.url.path == f"/repos/owner/demo/commits/{SHA}/check-runs"
        assert request.url.params["app_id"] == str(GITHUB_ACTIONS_APP_ID)
        assert request.url.params["check_name"] == "dockproof-ci"
        return httpx.Response(200, json={"total_count": 1, "check_runs": [{
            "id": 1, "head_sha": SHA, "app": {"id": GITHUB_ACTIONS_APP_ID},
            "name": "dockproof-ci", "status": "completed", "conclusion": "success",
            "details_url": "https://github.com/owner/demo/actions/runs/123", **changes,
        }]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await github_ci(Settings(release_required_checks="dockproof-ci"), client, "owner/demo", SHA)
    assert result.head_sha == SHA
    assert result.state == state


@pytest.mark.asyncio
async def test_ci_needs_every_configured_check_and_fails_closed_on_rate_limits():
    def handle(request):
        name = request.url.params["check_name"]
        if name == "restricted":
            return httpx.Response(429)
        if name == "missing":
            return httpx.Response(200, json={"total_count": 0, "check_runs": []})
        return httpx.Response(200, json={"total_count": 1, "check_runs": [{
            "id": 1, "name": name, "head_sha": SHA, "app": {"id": GITHUB_ACTIONS_APP_ID},
            "status": "completed", "conclusion": "success",
        }]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        for names, expected in (
            ("passed,missing", "missing"),
            ("passed,restricted", "unavailable"),
            ("", "unconfigured"),
        ):
            settings = Settings(release_required_checks=names)
            assert (await github_ci(settings, client, "owner/demo", SHA)).state == expected
