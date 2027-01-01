from dockproof.ci import Check, CIResult
from dockproof.github import format_review_comment


def test_evidence_comment_identifies_exact_commit_and_ci_run():
    head = "a" * 40
    url = "https://github.com/owner/demo/actions/runs/1"
    result = CIResult(head, "failed", (Check("dockproof-ci", "failed", url),))
    comment = format_review_comment(result.read())

    assert head in comment
    assert "Required CI: **failed**" in comment
    assert f"[dockproof-ci]({url})" in comment
