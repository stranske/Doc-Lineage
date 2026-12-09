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


def _run_apply_script(
    event_path: Path, raw: str | None, *, include_event_path: bool = True
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if include_event_path:
        env["GITHUB_EVENT_PATH"] = str(event_path)
    else:
        env.pop("GITHUB_EVENT_PATH", None)
    if raw is None:
        env.pop("GATE_PR_JSON", None)
    else:
        env["GATE_PR_JSON"] = raw
    return subprocess.run(
        [sys.executable, str(APPLY_SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


@pytest.mark.parametrize("raw", ["", "null"])
def test_apply_script_noops_without_resolved_pr(tmp_path: Path, raw: str) -> None:
    event_path = tmp_path / "event.json"
    original = json.dumps({"pull_request": {"number": 7}})
    event_path.write_text(original, encoding="utf-8")

    result = _run_apply_script(event_path, raw)

    assert result.returncode == 0, result.stderr
    assert event_path.read_text(encoding="utf-8") == original


@pytest.mark.parametrize(
    "raw",
    [
        json.dumps([1, 2]),
        json.dumps({"head": {"sha": "a" * 40}}),
        json.dumps({"number": "7"}),
        json.dumps({"number": True}),
    ],
)
def test_apply_script_rejects_resolved_pr_without_number(tmp_path: Path, raw: str) -> None:
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps({"pull_request": {"number": 7}}), encoding="utf-8")

    result = _run_apply_script(event_path, raw)

    assert result.returncode == 1
    assert "missing a PR number" in result.stderr
    assert "Traceback" not in result.stderr


def test_apply_script_rejects_non_object_event(tmp_path: Path) -> None:
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps([1, 2]), encoding="utf-8")

    result = _run_apply_script(event_path, json.dumps({"number": 7}))

    assert result.returncode == 1
    assert "not a JSON object" in result.stderr
    assert "Traceback" not in result.stderr


def test_apply_script_requires_event_path(tmp_path: Path) -> None:
    result = _run_apply_script(tmp_path / "event.json", "{}", include_event_path=False)

    assert result.returncode == 1
    assert "GITHUB_EVENT_PATH is required" in result.stderr
    assert "Traceback" not in result.stderr


def test_apply_script_reports_missing_event_file(tmp_path: Path) -> None:
    result = _run_apply_script(tmp_path / "missing.json", json.dumps({"number": 7}))

    assert result.returncode == 1
    assert "unreadable" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("change", ["head", "repo", "number", "malformed"])
def test_apply_script_leaves_event_unchanged_on_failure(tmp_path: Path, change: str) -> None:
    sha = "a" * 40
    pr = {
        "number": 7,
        "head": {"sha": sha, "repo": {"full_name": "stranske/Doc-Lineage"}},
        "body": "sealed-sync-body",
    }
    event_path = tmp_path / "event.json"
    original = json.dumps({"pull_request": dict(pr, body="stale-body")})
    event_path.write_text(original, encoding="utf-8")
    if change == "head":
        pr["head"]["sha"] = "c" * 40
    elif change == "repo":
        pr["head"]["repo"]["full_name"] = "stranske/foreign"
    elif change == "number":
        pr["number"] = 8
    raw = "{" if change == "malformed" else json.dumps(pr)

    result = _run_apply_script(event_path, raw)

    assert result.returncode == 1, result.stderr or result.stdout
    assert "Traceback" not in result.stderr
    assert event_path.read_text(encoding="utf-8") == original


def test_apply_script_applies_when_event_has_no_pull_request(tmp_path: Path) -> None:
    # A re-run or dispatch-shaped event may carry no pull_request binding yet;
    # the resolved snapshot is then applied without an identity comparison.
    pr = {
        "number": 7,
        "head": {"sha": "a" * 40, "repo": {"full_name": "stranske/Doc-Lineage"}},
    }
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps({"action": "workflow_dispatch"}), encoding="utf-8")

    result = _run_apply_script(event_path, json.dumps(pr))

    assert result.returncode == 0, result.stderr
    event = json.loads(event_path.read_text(encoding="utf-8"))
    assert event["pull_request"] == pr
    assert event["number"] == 7


def test_apply_script_rejects_malformed_event_json(tmp_path: Path) -> None:
    event_path = tmp_path / "event.json"
    event_path.write_text("{", encoding="utf-8")

    result = _run_apply_script(event_path, json.dumps({"number": 7}))

    assert result.returncode == 1
    assert "Traceback" not in result.stderr
    assert event_path.read_text(encoding="utf-8") == "{"
