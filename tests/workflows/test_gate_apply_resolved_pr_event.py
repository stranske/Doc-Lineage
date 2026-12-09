"""Gate summarize must refresh GITHUB_EVENT_PATH from resolve-pr in the same run action."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "pr-00-gate.yml"
APPLY_SCRIPT = REPO_ROOT / ".github" / "scripts" / "gate_apply_resolved_pr_event.py"


@pytest.mark.parametrize(
    ("change", "expected_exit"),
    [
        ("fresh", 0),
        ("head", 1),
        ("repo", 1),
        ("number", 1),
        ("malformed", 1),
    ],
)
def test_summarize_run_refreshes_event_before_gate_summary(
    tmp_path: Path, change: str, expected_exit: int
) -> None:
    workflow = yaml.safe_load(GATE_WORKFLOW.read_text(encoding="utf-8"))
    job = workflow["jobs"]["summary"]
    assert "resolve-pr" in job["needs"]
    assert job["env"]["GATE_PR_JSON"] == "${{ needs.resolve-pr.outputs.pull_request }}"
    summarize = next(step for step in job["steps"] if step.get("id") == "summarize")
    run_lines = summarize["run"].splitlines()
    apply_idx = next(
        i for i, line in enumerate(run_lines) if "gate_apply_resolved_pr_event.py" in line
    )
    summary_idx = next(i for i, line in enumerate(run_lines) if "gate_summary.py" in line)
    assert apply_idx < summary_idx

    sha = "a" * 40
    pr = {
        "number": 7,
        "head": {
            "sha": sha,
            "repo": {"full_name": "stranske/Doc-Lineage"},
        },
        "body": "sealed-sync-body",
    }
    event_path = tmp_path / "event.json"
    event_path.write_text(
        json.dumps({"pull_request": dict(pr, body="stale-body")}),
        encoding="utf-8",
    )
    if change == "head":
        pr["head"]["sha"] = "c" * 40
    elif change == "repo":
        pr["head"]["repo"]["full_name"] = "stranske/foreign"
    elif change == "number":
        pr["number"] = 8
    raw = "{" if change == "malformed" else json.dumps(pr)

    result = subprocess.run(
        [sys.executable, str(APPLY_SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "GITHUB_EVENT_PATH": str(event_path), "GATE_PR_JSON": raw},
    )
    assert result.returncode == expected_exit, result.stderr or result.stdout
    if expected_exit == 0:
        event = json.loads(event_path.read_text(encoding="utf-8"))
        assert event["pull_request"] == pr
        assert event["number"] == 7
