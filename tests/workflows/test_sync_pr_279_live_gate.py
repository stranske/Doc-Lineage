"""Optional live verification for sync PR #279 Gate matrix (post Maint 68 / Workflows#6003)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

import pytest

_REPO = "stranske/Doc-Lineage"
_SYNC_PR_NUMBER = 279
# Merge head for sync PR #279 after Maint 68 applied Workflows#6003 `gate_summary.py`.
_SYNC_PR_279_MERGE_HEAD_SHA = "28995cb3a71599d80e6fa07c2b8a95621b886be8"
# Gate workflow run where python 3.13, python 3.14, and summary all succeeded (cite on #280).
_SYNC_PR_279_RECORDED_GATE_RUN_ID = 51_393_024_030
_REQUIRED_GATE_CHECKS = (
    "python ci / python 3.13",
    "python ci / python 3.14",
    "summary",
)


def _github_api_get_public(path: str) -> object:
    request = urllib.request.Request(
        f"https://api.github.com{path}",
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            pytest.skip(f"GitHub API rate-limited for public gate run check: {exc.code}")
        raise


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


def _job_conclusions_by_name(payload: object) -> dict[str, str]:
    if not isinstance(payload, dict):
        return {}
    jobs = payload.get("jobs")
    if not isinstance(jobs, list):
        return {}
    conclusions: dict[str, str] = {}
    for item in jobs:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        conclusion = item.get("conclusion")
        if isinstance(name, str) and conclusion is not None:
            conclusions[name] = str(conclusion)
    return conclusions


@pytest.mark.skipif(
    os.environ.get("DOC_LINEAGE_VERIFY_SYNC_PR_279_GATE") != "1",
    reason="set DOC_LINEAGE_VERIFY_SYNC_PR_279_GATE=1 to verify recorded PR #279 Gate run",
)
def test_sync_pr_279_recorded_gate_run_view_has_green_matrix() -> None:
    """Pin Maint 68 evidence: ``gh run view 51393024030 -R stranske/Doc-Lineage`` green matrix."""
    run_payload = _github_api_get_public(
        f"/repos/{_REPO}/actions/runs/{_SYNC_PR_279_RECORDED_GATE_RUN_ID}"
    )
    assert isinstance(run_payload, dict)
    assert str(run_payload.get("conclusion") or "") == "success"
    assert str(run_payload.get("head_sha") or "") == _SYNC_PR_279_MERGE_HEAD_SHA

    jobs_payload = _github_api_get_public(
        f"/repos/{_REPO}/actions/runs/{_SYNC_PR_279_RECORDED_GATE_RUN_ID}/jobs?per_page=100"
    )
    by_name = _job_conclusions_by_name(jobs_payload)
    missing: list[str] = []
    bad: list[str] = []
    for check_name in _REQUIRED_GATE_CHECKS:
        conclusion = by_name.get(check_name)
        if conclusion is None:
            missing.append(check_name)
        elif conclusion != "success":
            bad.append(f"{check_name!r}={conclusion!r}")
    assert not missing and not bad, (
        "Recorded sync PR #279 Gate run "
        f"{_SYNC_PR_279_RECORDED_GATE_RUN_ID} missing green jobs; "
        f"missing={missing!r} bad={bad!r}; cite "
        f"`gh run view {_SYNC_PR_279_RECORDED_GATE_RUN_ID} -R {_REPO}` on issue #280"
    )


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
