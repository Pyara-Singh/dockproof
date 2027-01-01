from fastapi.testclient import TestClient

from dockproof.api import app
from dockproof.config import get_settings
from dockproof.database import SessionFactory
from dockproof.models import HumanDecision, ReviewSession, ReviewStatus


def test_health() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_policy_status_does_not_expose_credentials() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/system/policies")
    assert response.status_code == 200
    data = response.json()
    assert data["review"]["human_approval_required"] is True
    assert "github_token" not in str(data).lower()


def test_hosted_policies_report_local_features_disabled(monkeypatch) -> None:
    with TestClient(app) as client:
        settings = get_settings()
        monkeypatch.setattr(settings, "app_mode", "hosted")
        monkeypatch.setattr(settings, "coding_agent_enabled", True)
        monkeypatch.setattr(settings, "coding_auto_push", True)
        monkeypatch.setattr(settings, "sandbox_backend", "local")
        monkeypatch.setattr(settings, "allow_local_execution", True)
        data = client.get("/api/v1/system/policies").json()
        assert data["app_mode"] == "hosted"
        assert data["coding_agent"]["enabled"] is False
        assert data["coding_agent"]["remote_push_enabled"] is False
        assert data["execution"]["backend"] == "disabled"
        assert data["execution"]["local_execution_enabled"] is False


def test_secure_demo_produces_evidence_and_accepts_human_decision() -> None:
    with TestClient(app) as client:
        created = client.post("/api/v1/reviews/demo", json={"scenario": "secure-fix"})
        assert created.status_code == 202
        review_id = created.json()["id"]

        response = client.get(f"/api/v1/reviews/{review_id}")
        review = response.json()
        assert review["status"] == "awaiting_approval"
        assert review["overall_decision"] == "pass"
        assert [task["agent_role"] for task in review["tasks"]] == ["ci"]
        assert review["tasks"][0]["evidence"]["head_sha"] == review["pull_request"]["head_sha"]
        assert review["tasks"][0]["evidence"]["simulated"]
        assert review["artifact_uri"]

        decision = client.post(
            f"/api/v1/reviews/{review_id}/decision",
            json={"decision": "approve", "reviewer": "test-reviewer", "note": "Evidence checked"},
        )
        assert decision.status_code == 200
        assert decision.json()["status"] == "approved"
        assert decision.json()["approval"]["reviewer"] == "test-reviewer"


def test_security_regression_is_blocked() -> None:
    with TestClient(app) as client:
        created = client.post("/api/v1/reviews/demo", json={"scenario": "risky-change"})
        review_id = created.json()["id"]
        url = f"/api/v1/reviews/{review_id}"
        review = client.get(url).json()
        approval = client.post(f"{url}/decision", json={"decision": "approve"})
        assert approval.status_code == 409
        assert approval.json()["detail"]["code"] == "review_blocked"
        assert client.get(url).json()["approval"] is None
        rejected = client.post(f"{url}/decision", json={"decision": "reject"})
        assert rejected.status_code == 200
        assert rejected.json()["status"] == "rejected"
    assert review["overall_decision"] == "blocked"
    ci, = review["tasks"]
    assert ci["status"] == "failed"
    assert ci["evidence"]["state"] == "failed"


def test_legacy_blocked_approval_is_ineffective() -> None:
    async def record_old_approval(review_id: str) -> None:
        async with SessionFactory() as db, db.begin():
            review = await db.get(ReviewSession, review_id)
            review.status = ReviewStatus.approved
            db.add(HumanDecision(session_id=review_id, decision="approve"))

    with TestClient(app) as client:
        created = client.post("/api/v1/reviews/demo", json={"scenario": "risky-change"})
        review_id = created.json()["id"]
        client.portal.call(record_old_approval, review_id)
        url = f"/api/v1/reviews/{review_id}"
        review = client.get(url).json()
        assert review["status"] == "awaiting_approval"
        assert review["overall_decision"] == "blocked"
        assert review["approval_invalidated"] is True
        assert review["approval"] is None
        assert client.post(f"{url}/decision", json={"decision": "reject"}).status_code == 200


def test_incomplete_fix_needs_work() -> None:
    with TestClient(app) as client:
        created = client.post("/api/v1/reviews/demo", json={"scenario": "incomplete-fix"})
        review = client.get(f"/api/v1/reviews/{created.json()['id']}").json()
    assert review["overall_decision"] == "needs_work"
    assert any(task["status"] == "failed" for task in review["tasks"])


def test_review_search_and_readiness():
    with TestClient(app) as client:
        assert client.get("/api/v1/ready").json() == {"status": "ready"}
        created = client.post("/api/v1/reviews/demo", json={"scenario": "secure-fix"}).json()
        result = client.get("/api/v1/reviews", params={"q": "#184", "limit": 1}).json()
        assert result["total"] >= 1
        assert len(result["items"]) == 1
        assert result["items"][0]["pull_request"]["number"] == 184
        assert client.get(f"/api/v1/reviews/{created['id']}").status_code == 200
        assert client.get("/api/v1/reviews/does-not-exist").status_code == 404
        assert client.get("/api/v1/reviews", params={"q": "No matching review"}).json()["total"] == 0


def test_oauth_return_paths_stay_on_the_dashboard():
    from dockproof.routes.auth import dashboard_return

    review = "/?review=" + "a" * 36
    for path in ("/", "/repositories", "/releases", review):
        assert dashboard_return(path) == path
    for path in ("//example.org", "/\\example.org", "https://example.org", "/api/v1"):
        assert dashboard_return(path) == "/"
