"""Optional live verification for sync PR #279 Gate matrix (post Maint 68 / Workflows#6003)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

import pytest

_REPO = "stranske/Doc-Lineage"
_SYNC_PR_NUMBER = 279
_REQUIRED_GATE_CHECKS = (
    "python ci / python 3.13",
    "python ci / python 3.14",
    "summary",
)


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


def _check_run_record(payload: object, check_name: str) -> dict[str, object] | None:
    if not isinstance(payload, dict):
        return None
    check_runs = payload.get("check_runs")
    if not isinstance(check_runs, list):
        return None
    for item in check_runs:
        if isinstance(item, dict) and item.get("name") == check_name:
            return item
    return None


@pytest.mark.skipif(
    os.environ.get("DOC_LINEAGE_VERIFY_SYNC_PR_279_GATE") != "1",
    reason="set DOC_LINEAGE_VERIFY_SYNC_PR_279_GATE=1 to verify live PR #279 Gate matrix",
)
def test_sync_pr_279_named_gate_checks_pass_on_github() -> None:
    """After Workflows#6003 refresh, sync PR #279 must expose green python-ci and summary checks."""
    pr_payload = _github_api_get(f"/repos/{_REPO}/pulls/{_SYNC_PR_NUMBER}")
    assert isinstance(pr_payload, dict)
    head = pr_payload.get("head")
    assert isinstance(head, dict)
    head_sha = str(head.get("sha") or "")
    assert head_sha, "sync PR #279 head SHA missing from GitHub API"

    checks_payload = _github_api_get(f"/repos/{_REPO}/commits/{head_sha}/check-runs?per_page=100")
    failures: list[str] = []
    for check_name in _REQUIRED_GATE_CHECKS:
        record = _check_run_record(checks_payload, check_name)
        if record is None:
            failures.append(f"{check_name!r} not found on head {head_sha[:7]}")
            continue
        conclusion = str(record.get("conclusion") or "")
        if conclusion != "success":
            detail = record.get("details_url") or record.get("html_url") or ""
            failures.append(f"{check_name!r} is {conclusion!r} ({detail})")
    assert not failures, (
        "sync PR #279 Gate matrix not green after Maint 68 / Workflows#6003; "
        f"cite `gh run view <run-id> -R {_REPO}` on issue #280: " + "; ".join(failures)
    )
