"""Gate `summary` job regression tests for sync PR #272.

Run 51152576022 (attempt 2, job 157987675615) failed `summary` at "Enforce Gate success"
with "Gate reported failure: Python CI result: failure." The generated delivery seal job
passed and the PR body carried a sealed record for head 353082d. The failing input was
`python ci / python 3.13` (one failed test), not the delivery seal.

The workflow-path tests below run the same commands as the "Summarize results" step in
`.github/workflows/pr-00-gate.yml` (`gate_apply_resolved_pr_event.py`, then
`gate_summary.py`) with a #272-shaped event payload, and read the step outputs from
GITHUB_OUTPUT.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytestmark = pytest.mark.xdist_group(name="gate_summary_repo_tree")

REPO_ROOT = Path(__file__).resolve().parents[2]
_GATE_SUMMARY_PATH = REPO_ROOT / ".github" / "scripts" / "gate_summary.py"
_PRE_276_OR_FALLBACK = re.compile(
    r'delivery_seal_reason\s*=\s*delivery_seal_reason\s+or\s+"generated delivery seal job failed"'
)


def _assert_checkout_gate_summary_has_workflows_6003_seal_guard() -> None:
    """The named CI seal case must use the synced checkout script, not a pre-sync ``or`` fallback."""
    source = _GATE_SUMMARY_PATH.read_text(encoding="utf-8")
    assert "if not delivery_seal_required or delivery_seal_valid:" in source, (
        "checkout gate_summary.py missing Workflows#6003 seal-job override; "
        "apply Maint 68 delivery from stranske/Workflows#6014"
    )
    assert not _PRE_276_OR_FALLBACK.search(
        source
    ), "gate_summary.py still uses delivery_seal_reason or ...; see stranske/Workflows#6003"


def _load_gate_summary():
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location("gate_summary", _GATE_SUMMARY_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gate_summary = _load_gate_summary()
SummaryContext = gate_summary.SummaryContext
build_context = gate_summary.build_context
summarize = gate_summary.summarize


_SCRIPTS_DIR = REPO_ROOT / ".github" / "scripts"
_REPO = "stranske/Doc-Lineage"
_PR_272_HEAD = "353082d34c9e7b1930aeb012237520ef6c8260ad"


@pytest.fixture
def gate_artifacts_root(tmp_path: Path) -> Path:
    root = tmp_path / "gate_artifacts"
    root.mkdir()
    return root


def _pr_272_snapshot(*, sealed_head_sha: str = _PR_272_HEAD) -> dict:
    """Return the fields of the #272 PR snapshot that the summary step reads."""
    lease_expires_at = (datetime.now(UTC) + timedelta(days=3)).isoformat().replace("+00:00", "Z")
    record = {
        "schema": "sync-pr-delivery-record/v1",
        "repository": _REPO,
        "delivery_state": "sealed",
        "sealed_head_sha": sealed_head_sha,
        "head_observed_sha": _PR_272_HEAD,
        "lease_expires_at": lease_expires_at,
        "terminal_disposition": "",
    }
    return {
        "number": 272,
        "body": "## Sync Summary\n\n<!-- sync-pr-delivery-record:v1 " + json.dumps(record) + " -->",
        "head": {
            "ref": "sync/workflows-delivery",
            "sha": _PR_272_HEAD,
            "repo": {"full_name": _REPO},
        },
        "base": {"ref": "main", "repo": {"full_name": _REPO}},
    }


def _run_summarize_step(
    tmp_path: Path,
    artifacts_root: Path,
    *,
    snapshot: dict,
    python_result: str,
    delivery_seal_result: str = "success",
) -> dict[str, str]:
    """Run the pr-00-gate.yml "Summarize results" commands and return GITHUB_OUTPUT."""
    event_path = tmp_path / "event.json"
    # The webhook copy lacks the record; only the resolve step brings it in, as on #272.
    original = dict(snapshot, body="")
    event_path.write_text(json.dumps({"pull_request": original}), encoding="utf-8")
    output_path = tmp_path / "github_output"
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GITHUB_", "GATE_", "DELIVERY_", "PYTHON_", "DOC"))
    }
    env.update(
        {
            "GITHUB_EVENT_PATH": str(event_path),
            "GITHUB_OUTPUT": str(output_path),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "step_summary.md"),
            "GATE_PR_JSON": json.dumps(snapshot),
            "GATE_ARTIFACTS_ROOT": str(artifacts_root),
            "DOC_ONLY": "false",
            "RUN_CORE": "true",
            "REASON": "",
            "PYTHON_RESULT": python_result,
            "DOCS_GUARD_RESULT": "success",
            "PYTHON_REQUIRED": "true",
            "DOCKER_RESULT": "skipped",
            "TEST_QUALITY_RESULT": "success",
            "DELIVERY_SEAL_RESULT": delivery_seal_result,
            "DOCKER_CHANGED": "false",
            "COVERAGE_ENABLED": "true",
        }
    )
    for script in ("gate_apply_resolved_pr_event.py", "gate_summary.py"):
        completed = subprocess.run(
            [sys.executable, str(_SCRIPTS_DIR / script)],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, f"{script} failed: {completed.stderr}"
    outputs: dict[str, str] = {}
    for line in output_path.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        outputs[key] = value
    return outputs


def _assert_seal_failure_description(description: str, reason: str) -> None:
    assert description == f"Generated delivery is not sealed: {reason}.", (
        "On a sync PR, investigate the synced gate_summary.py in stranske/Workflows. "
        "If seal_job_failed reports 'exact head sealed', see the regression fix in "
        "stranske/Workflows#6003."
    )


def test_gate_summary_seal_failure_diagnostic_points_to_upstream_fix() -> None:
    with pytest.raises(AssertionError) as failure:
        _assert_seal_failure_description(
            "Generated delivery is not sealed: exact head sealed.",
            "generated delivery seal job failed",
        )

    assert (
        "If seal_job_failed reports 'exact head sealed', see the regression fix in "
        "stranske/Workflows#6003."
    ) in str(failure.value)


def test_build_context_failed_seal_job_overrides_exact_head_seal_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed seal job must not surface the PR body's valid 'exact head sealed' reason."""
    snapshot = _pr_272_snapshot()
    event_path = tmp_path / "event.json"
    event_path.write_text(
        json.dumps({"pull_request": snapshot}),
        encoding="utf-8",
    )
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setenv("GATE_ARTIFACTS_ROOT", str(artifacts))
    monkeypatch.setenv("DELIVERY_SEAL_RESULT", "failure")
    monkeypatch.setenv("DOC_ONLY", "false")
    monkeypatch.setenv("RUN_CORE", "true")
    monkeypatch.setenv("PYTHON_RESULT", "success")

    context = gate_summary.build_context()

    assert context.delivery_seal_required
    assert not context.delivery_seal_valid
    assert context.delivery_seal_reason == "generated delivery seal job failed"


@pytest.mark.parametrize(
    ("sealed_head_sha", "delivery_seal_result", "reason"),
    [
        ("0" * 40, "success", "sealed head does not match the PR head"),
        (_PR_272_HEAD, "failure", "generated delivery seal job failed"),
        ("0" * 40, "failure", "sealed head does not match the PR head"),
    ],
    ids=["body_seal_mismatch", "seal_job_failed", "body_seal_mismatch_and_job_failed"],
)
def test_gate_summary_delivery_seal_failure_when_seal_invalid(
    tmp_path: Path,
    gate_artifacts_root: Path,
    sealed_head_sha: str,
    delivery_seal_result: str,
    reason: str,
) -> None:
    """The workflow step holds a stable delivery whose seal is invalid, naming the cause.

    A failed seal job must not be explained by a valid body record's "exact head sealed".
    If the body record also fails validation, keep its specific failure reason.
    """
    if reason == "generated delivery seal job failed":
        _assert_checkout_gate_summary_has_workflows_6003_seal_guard()
    outputs = _run_summarize_step(
        tmp_path,
        gate_artifacts_root,
        snapshot=_pr_272_snapshot(sealed_head_sha=sealed_head_sha),
        python_result="success",
        delivery_seal_result=delivery_seal_result,
    )

    assert outputs["state"] == "failure"
    _assert_seal_failure_description(outputs["description"], reason)


def _build_context_from_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    snapshot: dict,
    delivery_seal_result: str,
) -> SummaryContext:
    event_path = tmp_path / "build-context-event.json"
    event_path.write_text(json.dumps({"pull_request": snapshot}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setenv("DELIVERY_SEAL_RESULT", delivery_seal_result)
    monkeypatch.setenv("GATE_ARTIFACTS_ROOT", str(tmp_path / "gate_artifacts"))
    monkeypatch.setenv("DOC_ONLY", "false")
    monkeypatch.setenv("RUN_CORE", "true")
    monkeypatch.setenv("PYTHON_RESULT", "success")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    return build_context()


@pytest.mark.parametrize(
    ("sealed_head_sha", "delivery_seal_result", "valid", "reason"),
    [
        (_PR_272_HEAD, "success", True, "exact head sealed"),
        (_PR_272_HEAD, "failure", False, "generated delivery seal job failed"),
        ("0" * 40, "success", False, "sealed head does not match the PR head"),
        ("0" * 40, "failure", False, "sealed head does not match the PR head"),
    ],
    ids=["sealed", "seal_job_failed", "body_seal_mismatch", "mismatch_and_job_failed"],
)
def test_build_context_seal_job_failure_does_not_mask_valid_seal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sealed_head_sha: str,
    delivery_seal_result: str,
    valid: bool,
    reason: str,
) -> None:
    """build_context names the seal job, not ``exact head sealed``, when that job fails.

    This pins the Workflows#6003 fix at the unit level: reverting it makes the
    ``seal_job_failed`` case report the valid body record's reason instead.
    A body record that is itself invalid keeps its more specific reason.
    """
    context = _build_context_from_snapshot(
        tmp_path,
        monkeypatch,
        snapshot=_pr_272_snapshot(sealed_head_sha=sealed_head_sha),
        delivery_seal_result=delivery_seal_result,
    )

    assert context.delivery_seal_required is True
    assert context.delivery_seal_valid is valid
    assert context.delivery_seal_reason == reason


def test_build_context_seal_job_failure_keeps_missing_record_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = _pr_272_snapshot()
    snapshot["body"] = ""
    context = _build_context_from_snapshot(
        tmp_path,
        monkeypatch,
        snapshot=snapshot,
        delivery_seal_result="failure",
    )

    assert context.delivery_seal_required is True
    assert context.delivery_seal_valid is False
    assert context.delivery_seal_reason == "missing delivery record"


def test_gate_summary_stable_delivery_without_resolved_event_holds_gate(
    tmp_path: Path, gate_artifacts_root: Path
) -> None:
    """Webhook payloads omit the delivery record; summary must hold until resolve runs."""
    snapshot = _pr_272_snapshot()
    event_path = tmp_path / "event.json"
    event_path.write_text(
        json.dumps(
            {
                "pull_request": {
                    "number": snapshot["number"],
                    "body": "",
                    "head": snapshot["head"],
                    "base": snapshot["base"],
                }
            }
        ),
        encoding="utf-8",
    )
    output_path = tmp_path / "github_output"
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GITHUB_", "GATE_", "DELIVERY_", "PYTHON_", "DOC"))
    }
    env.update(
        {
            "GITHUB_EVENT_PATH": str(event_path),
            "GITHUB_OUTPUT": str(output_path),
            "GATE_ARTIFACTS_ROOT": str(gate_artifacts_root),
            "DOC_ONLY": "false",
            "RUN_CORE": "true",
            "PYTHON_RESULT": "success",
            "DELIVERY_SEAL_RESULT": "success",
            "DOCKER_CHANGED": "false",
        }
    )
    completed = subprocess.run(
        [sys.executable, str(_GATE_SUMMARY_PATH)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    outputs = {
        line.partition("=")[0]: line.partition("=")[2]
        for line in output_path.read_text(encoding="utf-8").splitlines()
        if "=" in line
    }
    assert outputs["state"] == "failure"
    assert outputs["description"] == "Generated delivery is not sealed: missing delivery record."


def test_gate_summary_workflow_path_sealed_pr_272_passes_when_python_ci_passes(
    tmp_path: Path, gate_artifacts_root: Path
) -> None:
    """The #272 sealed record is accepted; a green Python CI gives a green summary."""
    outputs = _run_summarize_step(
        tmp_path,
        gate_artifacts_root,
        snapshot=_pr_272_snapshot(),
        python_result="success",
    )

    assert outputs["state"] == "success"
    assert outputs["description"] == "All Gate checks succeeded."


def test_gate_summary_workflow_path_reproduces_pr_272_failure(
    tmp_path: Path, gate_artifacts_root: Path
) -> None:
    """Reproduce run 51152576022 attempt 2: sealed delivery, Python CI failed.

    The job log printed "Gate reported failure:  Python CI result: failure." The summary
    must report that failure and must not attribute it to the delivery seal.
    """
    outputs = _run_summarize_step(
        tmp_path,
        gate_artifacts_root,
        snapshot=_pr_272_snapshot(),
        python_result="failure",
    )

    assert outputs["state"] == "failure"
    assert outputs["description"] == "Python CI result: failure."


def test_gate_summary_delivery_seal_failure_from_synthetic_context(
    gate_artifacts_root: Path,
) -> None:
    """summarize() renders the delivery hold for an invalid seal."""
    context = SummaryContext(
        doc_only=False,
        run_core=True,
        reason="",
        python_result="success",
        docker_result="skipped",
        docker_changed=False,
        artifacts_root=gate_artifacts_root,
        summary_path=None,
        output_path=None,
        delivery_seal_required=True,
        delivery_seal_valid=False,
        delivery_seal_reason="missing delivery record",
    )
    result = summarize(context)

    assert result.state == "failure"
    assert "Generated delivery is not sealed" in result.description
    assert "missing delivery record" in result.description
    assert "Generated delivery hold" in result.lines[1]
    assert "Maint 71 must complete bounded review settlement" in result.lines[2]


def test_gate_summary_delivery_seal_success_when_seal_valid(gate_artifacts_root: Path) -> None:
    """Gate summary succeeds when delivery_seal_required=True and seal is valid."""
    context = SummaryContext(
        doc_only=False,
        run_core=True,
        reason="",
        python_result="success",
        docker_result="skipped",
        docker_changed=False,
        artifacts_root=gate_artifacts_root,
        summary_path=None,
        output_path=None,
        delivery_seal_required=True,
        delivery_seal_valid=True,
        delivery_seal_reason="exact head sealed",
    )
    result = summarize(context)

    # With no summary.json records and all other checks passing, should succeed
    assert result.state == "success"
    assert result.description == "All Gate checks succeeded."


def test_gate_summary_with_summary_json_artifacts(gate_artifacts_root: Path) -> None:
    """Regression test: summary job processes summary.json artifacts correctly.

    This tests the path where the summary job downloads summary.json artifacts
    from previous jobs and aggregates them.
    """
    # Create mock summary.json artifacts in the expected structure
    downloads_dir = gate_artifacts_root / "downloads" / "python-ci" / "3.11"
    downloads_dir.mkdir(parents=True)

    summary_json = {
        "python_version": "3.11",
        "job_name": "python-ci/3.11",
        "checks": {
            "lint": {"outcome": "success"},
            "type_check": {"outcome": "success"},
            "tests": {"outcome": "success"},
            "coverage_minimum": {"outcome": "success"},
        },
        "coverage": {"percent": 95.5},
    }
    (downloads_dir / "summary.json").write_text(json.dumps(summary_json))

    context = SummaryContext(
        doc_only=False,
        run_core=True,
        reason="",
        python_result="success",
        docker_result="skipped",
        docker_changed=False,
        artifacts_root=gate_artifacts_root,
        summary_path=None,
        output_path=None,
        delivery_seal_required=False,
        delivery_seal_valid=True,
        delivery_seal_reason="",
    )
    result = summarize(context)

    assert result.state == "success"
    assert "3.11" in result.lines[3]  # Data row with runtime
    assert "95.50%" in result.lines[3]  # Coverage percent in data row


def test_gate_summary_failure_with_failed_python_ci(gate_artifacts_root: Path) -> None:
    """Gate summary reports failure when python_result is failure."""
    context = SummaryContext(
        doc_only=False,
        run_core=True,
        reason="",
        python_result="failure",
        docker_result="skipped",
        docker_changed=False,
        artifacts_root=gate_artifacts_root,
        summary_path=None,
        output_path=None,
        delivery_seal_required=False,
        delivery_seal_valid=True,
        delivery_seal_reason="",
    )
    result = summarize(context)

    assert result.state == "failure"
    assert "Python CI result: failure" in result.description


def test_interop_producer_config_is_valid() -> None:
    """Producer config must be valid JSON with expected structure."""
    producer_path = REPO_ROOT / "interop" / "producer.json"
    assert producer_path.is_file(), f"Producer config not found: {producer_path}"

    data = json.loads(producer_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "Producer config must be a JSON object"
    assert data.get("schema_version") == "interop-producer/v1", "Invalid schema version"
    assert "repo" in data, "Missing repo field"
    assert "reference_run" in data, "Missing reference_run field"
    assert "expected_pages" in data, "Missing expected_pages field"


def test_expected_pages_json_is_valid() -> None:
    """Expected pages must be valid JSON with expected structure."""
    producer = json.loads((REPO_ROOT / "interop" / "producer.json").read_text(encoding="utf-8"))
    expected_pages_path = REPO_ROOT / producer["expected_pages"]
    assert expected_pages_path.is_file(), f"Expected pages not found: {expected_pages_path}"

    data = json.loads(expected_pages_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "Expected pages must be a JSON object"
    assert data.get("schema_version") == "interop-expected-pages/v1", "Invalid schema version"
    assert "facts" in data, "Missing facts field"
    facts = data["facts"]
    assert isinstance(facts, list), "Facts must be a list"
    assert len(facts) > 0, "Expected at least one fact"

    for fact in facts:
        assert isinstance(fact, dict), "Each fact must be a dict"
        assert "ontology_key" in fact, "Missing ontology_key"
        assert isinstance(fact["ontology_key"], str), "ontology_key must be a string"
        # Each fact must have either page_index or computed_from
        has_page = "page_index" in fact
        has_computed = "computed_from" in fact
        assert has_page or has_computed, "Each fact must have page_index or computed_from"
        assert not (has_page and has_computed), "Cannot have both page_index and computed_from"
