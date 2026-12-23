"""Optional live verification that sync-core no longer files a finding for sync PR #279."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

import pytest

_REPO = "stranske/Doc-Lineage"
_SYNC_PR_NUMBER = 279
_FINDING_TITLE_SNIPPETS = (
    f"sync PR stranske/Doc-Lineage#{_SYNC_PR_NUMBER}",
    f"Doc-Lineage#{_SYNC_PR_NUMBER}",
)
_PYTHON_CI_FINDING_MARKERS = (
    "python ci",
    "python 3.14",
    "seal_job_failed",
    "exact head sealed",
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
            pytest.skip(f"GitHub API unauthorized for live sync-core check: {exc.code}")
        raise


def _open_finding_issues() -> list[dict[str, object]]:
    query = urllib.parse.quote(
        f'repo:{_REPO} is:issue is:open in:title "sync PR" {_SYNC_PR_NUMBER}'
    )
    payload = _github_api_get(f"/search/issues?q={query}&per_page=20")
    if not isinstance(payload, dict):
        return []
    items = payload.get("items")
    if not isinstance(items, list):
        return []
    findings: list[dict[str, object]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").lower()
        if not any(snippet.lower() in title for snippet in _FINDING_TITLE_SNIPPETS):
            continue
        if any(marker in title for marker in _PYTHON_CI_FINDING_MARKERS):
            findings.append(item)
    return findings


@pytest.mark.skipif(
    os.environ.get("DOC_LINEAGE_VERIFY_SYNC_PR_279_SYNC_CORE") != "1",
    reason="set DOC_LINEAGE_VERIFY_SYNC_PR_279_SYNC_CORE=1 to verify live sync-core clearance",
)
def test_sync_pr_279_no_open_sync_core_python_ci_finding_issue() -> None:
    """After Workflows#6003 refresh and green Gate, sync-core must not file a #279 python-ci finding."""
    findings = _open_finding_issues()
    assert not findings, (
        "Expected no open sync-core finding issues for sync PR #279 python ci / seal regression; "
        f"found: {[item.get('html_url') for item in findings]}"
    )
