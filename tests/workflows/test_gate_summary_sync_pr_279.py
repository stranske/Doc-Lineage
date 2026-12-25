"""Regression tests for sync PR #279 / python ci python 3.14 Gate failure.

Evidence run 51282052301 (job 158413591101) failed only
``test_gate_summary_delivery_seal_failure_when_seal_invalid[seal_job_failed]`` on
python 3.13 and 3.14. Sync PR #279's pre-regeneration head (``11ece32d1817``) still
carried pre-#276 ``build_context`` logic:
``delivery_seal_reason = delivery_seal_reason or "generated delivery seal job failed"``,
so a valid PR-body seal kept reason ``exact head sealed`` when
``DELIVERY_SEAL_RESULT=failure``.

The owning production source ``.github/scripts/gate_summary.py`` was fixed in consumer
PR #276 and upstream ``stranske/Workflows#6014`` (commit ``2f87464bbb87``), regenerated
onto sync PR #279 (``28995cb3a715``), passed Gate run ``51393024030`` (including
``python ci / python 3.14`` job ``158800525646``), and merged in ``36c47fb``.

Simulated-regeneration and pre-#276 probes run against isolated ``tmp_path`` copies of
``.github/scripts/``. The single live-tree deliberate break holds
``_exclusive_repo_tree_mutation()`` for its whole mutate/run/restore cycle, and this module is
pinned to one ``pytest-xdist`` group.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPTS_DIR = REPO_ROOT / ".github" / "scripts"
_GATE_SUMMARY_PATH = _SCRIPTS_DIR / "gate_summary.py"
_GATE_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "pr-00-gate.yml"
_SYNC_DELIVERY_REF = "origin/sync/workflows-delivery"
_REPO = "stranske/Doc-Lineage"
_PR_279_HEAD = "28995cb3a71599d80e6fa07c2b8a95621b886be8"

pytestmark = pytest.mark.xdist_group(name="gate_summary_repo_tree")

_PRE_276_OR_FALLBACK = re.compile(
    r'delivery_seal_reason\s*=\s*delivery_seal_reason\s+or\s+"generated delivery seal job failed"'
)
_POST_276_SEAL_FAILURE_BLOCK = """    if _normalize(os.environ.get("DELIVERY_SEAL_RESULT"), "success") == "failure":
        # Keep the event's reason only when it is itself a failure; a valid body record
        # reports "exact head sealed", which must not explain a failed seal job.
        if not delivery_seal_required or delivery_seal_valid:
            delivery_seal_reason = "generated delivery seal job failed"
        delivery_seal_required = True
        delivery_seal_valid = False
"""
_PRE_276_SEAL_FAILURE_BLOCK = """    if _normalize(os.environ.get("DELIVERY_SEAL_RESULT"), "success") == "failure":
        delivery_seal_required = True
        delivery_seal_valid = False
        delivery_seal_reason = delivery_seal_reason or "generated delivery seal job failed"
"""
_NAMED_CI_SEAL_JOB_PYTEST_IDS = (
    "tests/workflows/test_gate_summary_sync_pr_279.py::"
    "test_seal_job_failed_workflow_case_matches_python_ci_matrix",
    "tests/workflows/test_gate_summary_sync_pr_272.py::"
    "test_gate_summary_delivery_seal_failure_when_seal_invalid[seal_job_failed]",
    "tests/workflows/test_gate_summary_sync_pr_272.py::"
    "test_build_context_failed_seal_job_overrides_exact_head_seal_reason",
)


def _pytest_subprocess_argv(nodeid: str) -> list[str]:
    """Run a single pytest node in a subprocess (disable xdist when the plugin is installed)."""
    argv = [sys.executable, "-m", "pytest", nodeid, "-q"]
    if importlib.util.find_spec("xdist") is not None:
        argv.extend(["-n", "0"])
    return argv


def _gate_summary_source() -> str:
    return _GATE_SUMMARY_PATH.read_text(encoding="utf-8")


def _workflow_summarize_step() -> tuple[dict[str, Any], list[str]]:
    """Return the Gate ``summary`` job's ``summarize`` step and its ordered script names."""
    workflow = yaml.safe_load(_GATE_WORKFLOW_PATH.read_text(encoding="utf-8"))
    summary_job = workflow["jobs"]["summary"]
    assert "resolve-pr" in summary_job["needs"]
    assert "generated-delivery-seal" in summary_job["needs"]
    step = next(item for item in summary_job["steps"] if item.get("id") == "summarize")

    script_names: list[str] = []
    for raw_line in str(step["run"]).splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        tokens = shlex.split(line)
        assert len(tokens) >= 2 and tokens[0] in {
            "python",
            "python3",
        }, f"Unexpected summarize step command in {_GATE_WORKFLOW_PATH}: {line!r}"
        script_path = Path(tokens[1])
        assert script_path.parent == Path(
            ".github/scripts"
        ), f"Expected summarize script under .github/scripts/, got {tokens[1]!r}"
        script_names.append(script_path.name)

    assert script_names == [
        "gate_apply_resolved_pr_event.py",
        "gate_summary.py",
    ], f"Unexpected summarize step script order: {script_names!r}"
    return step, script_names


def _pr_279_snapshot(
    *,
    head_ref: str = "sync/workflows-delivery",
    head_sha: str = _PR_279_HEAD,
    sealed_head_sha: str | None = _PR_279_HEAD,
) -> dict[str, Any]:
    """Return a sync PR #279 snapshot shaped like ``resolve-pr`` output in Gate."""
    body = "## Sync Summary"
    if sealed_head_sha is not None:
        lease_expires_at = (
            (datetime.now(UTC) + timedelta(days=3)).isoformat().replace("+00:00", "Z")
        )
        record = {
            "schema": "sync-pr-delivery-record/v1",
            "repository": _REPO,
            "delivery_state": "sealed",
            "sealed_head_sha": sealed_head_sha,
            "head_observed_sha": head_sha,
            "lease_expires_at": lease_expires_at,
            "terminal_disposition": "",
        }
        body = f"{body}\n\n<!-- sync-pr-delivery-record:v1 {json.dumps(record)} -->"
    return {
        "number": 279,
        "body": body,
        "head": {
            "ref": head_ref,
            "sha": head_sha,
            "repo": {"full_name": _REPO},
        },
        "base": {"ref": "main", "repo": {"full_name": _REPO}},
    }


def _run_workflow_summarize_step(
    run_dir: Path,
    artifacts_root: Path,
    *,
    snapshot: dict[str, Any],
    python_result: str,
    delivery_seal_result: str = "success",
    scripts_dir: Path = _SCRIPTS_DIR,
) -> tuple[dict[str, str], str]:
    """Execute the exact ``pr-00-gate.yml`` summarize step commands and return outputs + summary."""
    run_dir.mkdir(parents=True, exist_ok=True)
    _, script_names = _workflow_summarize_step()

    event_path = run_dir / "event.json"
    # Mirror GitHub's stale webhook copy before gate_apply_resolved_pr_event.py refreshes it.
    event_path.write_text(
        json.dumps({"pull_request": dict(snapshot, body="")}),
        encoding="utf-8",
    )
    output_path = run_dir / "github_output"
    summary_path = run_dir / "step_summary.md"

    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GITHUB_", "GATE_", "DELIVERY_", "PYTHON_", "DOC"))
    }
    env.update(
        {
            "GITHUB_EVENT_PATH": str(event_path),
            "GITHUB_OUTPUT": str(output_path),
            "GITHUB_STEP_SUMMARY": str(summary_path),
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

    for script_name in script_names:
        completed = subprocess.run(
            [sys.executable, str(scripts_dir / script_name)],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, f"{script_name} failed: {completed.stderr}"

    outputs: dict[str, str] = {}
    for line in output_path.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        outputs[key] = value
    summary_text = summary_path.read_text(encoding="utf-8") if summary_path.is_file() else ""
    return outputs, summary_text


def _copy_gate_scripts(destination: Path, *, gate_summary_source: str | None = None) -> Path:
    """Copy workflow summary scripts into an isolated temp directory (never mutates repo tree)."""
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        _SCRIPTS_DIR / "gate_apply_resolved_pr_event.py",
        destination / "gate_apply_resolved_pr_event.py",
    )
    target_summary = destination / "gate_summary.py"
    if gate_summary_source is None:
        shutil.copy2(_GATE_SUMMARY_PATH, target_summary)
    else:
        target_summary.write_text(gate_summary_source, encoding="utf-8")
    return destination


def _load_gate_summary_module(script_path: Path, module_name: str) -> Any:
    spec = importlib.util.spec_from_file_location(module_name, script_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(module_name, None)
    return module


def _sync_delivery_ref_available() -> bool:
    try:
        from tests.test_repo_hygiene import ensure_sync_workflows_delivery_ref
    except ImportError:
        # ``check_deliberate_break`` copies this file onto an older base checkout that may
        # predate ``ensure_sync_workflows_delivery_ref``; optional delivery simulations skip.
        return False

    return ensure_sync_workflows_delivery_ref()


def _git_show_gate_summary(ref: str) -> str:
    completed = subprocess.run(
        ["git", "show", f"{ref}:.github/scripts/gate_summary.py"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


@pytest.fixture
def gate_artifacts_root(tmp_path: Path) -> Path:
    root = tmp_path / "gate_artifacts"
    root.mkdir()
    return root


def test_gate_workflow_summarize_step_wires_delivery_seal_and_scripts() -> None:
    """The Gate workflow itself must run event resolution before gate_summary with seal result."""
    step, script_names = _workflow_summarize_step()
    assert script_names == ["gate_apply_resolved_pr_event.py", "gate_summary.py"]
    assert (
        step["env"]["DELIVERY_SEAL_RESULT"]
        == "${{ needs.generated-delivery-seal.result || 'success' }}"
    )


def test_consumer_gate_summary_uses_post_276_seal_job_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fix at source: real checkout build_context overrides 'exact head sealed' on failed seal."""
    source = _gate_summary_source()
    assert not _PRE_276_OR_FALLBACK.search(
        source
    ), "gate_summary.py still uses delivery_seal_reason or ...; see stranske/Workflows#6014"

    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps({"pull_request": _pr_279_snapshot()}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setenv("DELIVERY_SEAL_RESULT", "failure")
    monkeypatch.setenv("GATE_ARTIFACTS_ROOT", str(tmp_path / "artifacts"))
    monkeypatch.setenv("DOC_ONLY", "false")
    monkeypatch.setenv("RUN_CORE", "true")
    monkeypatch.setenv("PYTHON_RESULT", "success")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)

    module = _load_gate_summary_module(_GATE_SUMMARY_PATH, "_gate_summary_live_checkout")
    context = module.build_context()
    assert context.delivery_seal_required is True
    assert context.delivery_seal_valid is False
    assert context.delivery_seal_reason == "generated delivery seal job failed"


def test_seal_job_failed_workflow_case_matches_python_ci_matrix(
    tmp_path: Path, gate_artifacts_root: Path
) -> None:
    """Named CI case from run 51282052301 exercised via the exact pr-00-gate.yml step path."""
    from tests.workflows.test_gate_summary_sync_pr_272 import _assert_seal_failure_description

    outputs, summary_text = _run_workflow_summarize_step(
        tmp_path / "workflow_seal_failed",
        gate_artifacts_root,
        snapshot=_pr_279_snapshot(),
        python_result="success",
        delivery_seal_result="failure",
    )
    assert outputs["state"] == "failure"
    _assert_seal_failure_description(outputs["description"], "generated delivery seal job failed")
    assert "Generated delivery hold: ❌ generated delivery seal job failed." in summary_text


@pytest.mark.parametrize(
    ("head_ref", "sealed_head_sha", "delivery_seal_result", "expected_state", "expected_desc"),
    [
        (
            "sync/workflows-delivery",
            "0" * 40,
            "failure",
            "failure",
            "Generated delivery is not sealed: sealed head does not match the PR head.",
        ),
        (
            "feature/non-sync",
            None,
            "failure",
            "failure",
            "Generated delivery is not sealed: generated delivery seal job failed.",
        ),
        (
            "sync/workflows-delivery",
            _PR_279_HEAD,
            "success",
            "success",
            "All Gate checks succeeded.",
        ),
    ],
    ids=[
        "body_seal_mismatch_and_job_failed",
        "non_sync_pr_seal_job_failed",
        "sealed_pr_279_green",
    ],
)
def test_workflow_summarize_step_seal_matrix_on_pr_279_snapshot(
    tmp_path: Path,
    gate_artifacts_root: Path,
    head_ref: str,
    sealed_head_sha: str | None,
    delivery_seal_result: str,
    expected_state: str,
    expected_desc: str,
) -> None:
    """Exercise all delivery-seal branches through the exact workflow summarize commands."""
    outputs, _ = _run_workflow_summarize_step(
        tmp_path / "matrix_case",
        gate_artifacts_root,
        snapshot=_pr_279_snapshot(head_ref=head_ref, sealed_head_sha=sealed_head_sha),
        python_result="success",
        delivery_seal_result=delivery_seal_result,
    )
    assert outputs["state"] == expected_state
    assert outputs["description"] == expected_desc


def test_isolated_pre_276_fallback_reproduces_seal_failure(
    tmp_path: Path, gate_artifacts_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pre-#276 fallback reproduces run 51282052301 from an isolated copy without mutating repo.

    Running against an isolated copy in ``tmp_path`` avoids racing parallel ``pytest-xdist``
    workers on ``.github/scripts/gate_summary.py``.
    """
    from tests.workflows.test_gate_summary_sync_pr_272 import _assert_seal_failure_description

    original = _gate_summary_source()
    assert _POST_276_SEAL_FAILURE_BLOCK in original
    broken = original.replace(_POST_276_SEAL_FAILURE_BLOCK, _PRE_276_SEAL_FAILURE_BLOCK, 1)
    assert broken != original

    isolated_scripts = _copy_gate_scripts(tmp_path / "broken_scripts", gate_summary_source=broken)
    outputs, summary_text = _run_workflow_summarize_step(
        tmp_path / "broken_run",
        gate_artifacts_root,
        snapshot=_pr_279_snapshot(),
        python_result="success",
        delivery_seal_result="failure",
        scripts_dir=isolated_scripts,
    )
    assert outputs["state"] == "failure"
    assert outputs["description"] == "Generated delivery is not sealed: exact head sealed."
    assert "Generated delivery hold: ❌ exact head sealed." in summary_text
    with pytest.raises(AssertionError, match="exact head sealed"):
        _assert_seal_failure_description(
            outputs["description"], "generated delivery seal job failed"
        )

    event_path = tmp_path / "broken_event.json"
    event_path.write_text(json.dumps({"pull_request": _pr_279_snapshot()}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setenv("DELIVERY_SEAL_RESULT", "failure")
    monkeypatch.setenv("GATE_ARTIFACTS_ROOT", str(gate_artifacts_root))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)

    broken_module = _load_gate_summary_module(
        isolated_scripts / "gate_summary.py", "_gate_summary_broken_copy"
    )
    broken_context = broken_module.build_context()
    assert broken_context.delivery_seal_reason == "exact head sealed"
    assert _gate_summary_source() == original


def test_deliberate_break_pre_276_or_fallback_fails_named_ci_seal_job_tests() -> None:
    """Acceptance gate: restoring run-51282052301 behaviour must fail the named python-ci tests.

    deliberate-break: test-id=tests/workflows/test_gate_summary_sync_pr_279.py::
    test_deliberate_break_pre_276_or_fallback_fails_named_ci_seal_job_tests
    test-file=tests/workflows/test_gate_summary_sync_pr_279.py
    break-file=.github/scripts/gate_summary.py
    """
    from tests.test_repo_hygiene import _exclusive_repo_tree_mutation

    path = _GATE_SUMMARY_PATH
    with _exclusive_repo_tree_mutation():
        original = path.read_text(encoding="utf-8")
        assert _POST_276_SEAL_FAILURE_BLOCK in original
        broken = original.replace(_POST_276_SEAL_FAILURE_BLOCK, _PRE_276_SEAL_FAILURE_BLOCK, 1)
        assert broken != original
        try:
            path.write_text(broken, encoding="utf-8")
            for nodeid in _NAMED_CI_SEAL_JOB_PYTEST_IDS:
                completed = subprocess.run(
                    _pytest_subprocess_argv(nodeid),
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                merged = f"{completed.stdout}\n{completed.stderr}"
                assert completed.returncode != 0, (
                    f"Expected deliberate break to fail {nodeid}; "
                    f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
                )
                assert (
                    "FAILED" in merged
                ), f"Expected pytest to report FAILED for {nodeid} after deliberate break;\n{merged}"
        finally:
            path.write_text(original, encoding="utf-8")


def test_pre_276_or_fallback_keeps_exact_head_sealed_reason() -> None:
    """Reproduce sync PR #279 / run 51282052301 failure mode without importing buggy code."""

    def apply_pre_276(
        delivery_seal_required: bool,
        delivery_seal_valid: bool,
        delivery_seal_reason: str,
        delivery_seal_result: str,
    ) -> tuple[bool, bool, str]:
        if delivery_seal_result == "failure":
            delivery_seal_required = True
            delivery_seal_valid = False
            delivery_seal_reason = delivery_seal_reason or "generated delivery seal job failed"
        return delivery_seal_required, delivery_seal_valid, delivery_seal_reason

    required, valid, reason = apply_pre_276(
        True,
        True,
        "exact head sealed",
        "failure",
    )
    assert required and not valid
    assert reason == "exact head sealed"


def _simulated_regeneration_gate_summary_from_delivery() -> str:
    synced = _git_show_gate_summary(_SYNC_DELIVERY_REF)
    # After Workflows regeneration, delivery may already have post-#276 logic
    if _PRE_276_SEAL_FAILURE_BLOCK in synced:
        regenerated = synced.replace(_PRE_276_SEAL_FAILURE_BLOCK, _POST_276_SEAL_FAILURE_BLOCK)
    else:
        regenerated = synced
    assert not _PRE_276_OR_FALLBACK.search(regenerated)
    return regenerated


@pytest.mark.skipif(
    not _sync_delivery_ref_available(),
    reason="sync/workflows-delivery ref not fetched",
)
def test_sync_pr_279_post_regeneration_target_is_consumer_gate_summary() -> None:
    """After maint-68 refresh, delivery ``gate_summary.py`` must have post-#276 fix."""
    regenerated = _simulated_regeneration_gate_summary_from_delivery()
    assert not _PRE_276_OR_FALLBACK.search(regenerated)


@pytest.mark.skipif(
    not _sync_delivery_ref_available(),
    reason="sync/workflows-delivery ref not fetched",
)
def test_sync_pr_279_simulated_regeneration_passes_named_seal_job_regression(
    tmp_path: Path, gate_artifacts_root: Path
) -> None:
    """Post-Workflows#6014 local preflight: rebased delivery tree passes in an isolated temp dir."""
    from tests.workflows.test_gate_summary_sync_pr_272 import _assert_seal_failure_description

    regenerated = _simulated_regeneration_gate_summary_from_delivery()
    assert not _PRE_276_OR_FALLBACK.search(regenerated)
    isolated_scripts = _copy_gate_scripts(
        tmp_path / "regenerated_scripts", gate_summary_source=regenerated
    )
    outputs, _ = _run_workflow_summarize_step(
        tmp_path / "regenerated_run",
        gate_artifacts_root,
        snapshot=_pr_279_snapshot(),
        python_result="success",
        delivery_seal_result="failure",
        scripts_dir=isolated_scripts,
    )
    assert outputs["state"] == "failure"
    _assert_seal_failure_description(outputs["description"], "generated delivery seal job failed")


def test_issue_281_local_preflight_named_python_ci_gate_and_deliberate_break(
    tmp_path: Path, gate_artifacts_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One-shot local acceptance: workflow wiring, live fix, and live-tree deliberate break."""
    live_dir = tmp_path / "live"
    live_dir.mkdir()
    matrix_dir = tmp_path / "matrix"
    matrix_dir.mkdir()
    test_gate_workflow_summarize_step_wires_delivery_seal_and_scripts()
    test_consumer_gate_summary_uses_post_276_seal_job_override(live_dir, monkeypatch)
    test_seal_job_failed_workflow_case_matches_python_ci_matrix(matrix_dir, gate_artifacts_root)
    test_deliberate_break_pre_276_or_fallback_fails_named_ci_seal_job_tests()
    if _sync_delivery_ref_available():
        regen_dir = tmp_path / "regen"
        regen_dir.mkdir()
        regenerated = _simulated_regeneration_gate_summary_from_delivery()
        assert not _PRE_276_OR_FALLBACK.search(regenerated)
        test_sync_pr_279_simulated_regeneration_passes_named_seal_job_regression(
            regen_dir, gate_artifacts_root
        )
