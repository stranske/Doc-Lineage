"""Optional live verification for sync PR #279 ``python ci / python 3.14`` (post-regeneration)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

import pytest

_REPO = "stranske/Doc-Lineage"
_SYNC_PR_NUMBER = 279
_NAMED_PYTHON_CI_CHECK = "python ci / python 3.14"


def _github_api_get(path: str) -> object:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        pytest.skip("GITHUB_TOKEN is not set")
    request = urllib.request.Request(
        f"https://api.github.com{path}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            pytest.skip(f"GitHub API unauthorized for live gate check: {exc.code}")
        raise


def _check_run_conclusion(payload: object, check_name: str) -> str | None:
    if not isinstance(payload, dict):
        return None
    check_runs = payload.get("check_runs")
    if not isinstance(check_runs, list):
        return None
    for item in check_runs:
        if isinstance(item, dict) and item.get("name") == check_name:
            conclusion = item.get("conclusion")
            return str(conclusion) if conclusion is not None else None
    return None


@pytest.mark.skipif(
    os.environ.get("DOC_LINEAGE_VERIFY_SYNC_PR_279_GATE") != "1",
    reason="set DOC_LINEAGE_VERIFY_SYNC_PR_279_GATE=1 to verify live PR #279 python ci / 3.14",
)
def test_sync_pr_279_named_python_ci_check_passes_on_github() -> None:
    """After Workflows#6003 refresh, sync PR #279 must expose green ``python ci / python 3.14``."""
    pr_payload = _github_api_get(f"/repos/{_REPO}/pulls/{_SYNC_PR_NUMBER}")
    assert isinstance(pr_payload, dict)
    head = pr_payload.get("head")
    assert isinstance(head, dict)
    head_sha = str(head.get("sha") or "")
    assert head_sha, "sync PR #279 head SHA missing from GitHub API"

    checks_payload = _github_api_get(f"/repos/{_REPO}/commits/{head_sha}/check-runs?per_page=100")
    conclusion = _check_run_conclusion(checks_payload, _NAMED_PYTHON_CI_CHECK)
    assert conclusion is not None, (
        f"Check {_NAMED_PYTHON_CI_CHECK!r} not found on sync PR #279 ({head_sha[:7]}); "
        "Gate may not have reached python-ci yet"
    )
    assert conclusion == "success", (
        f"Check {_NAMED_PYTHON_CI_CHECK!r} on sync PR #279 is {conclusion!r}, "
        "expected success after consumer #276 merge and delivery regeneration (Workflows#6003)"
    )
