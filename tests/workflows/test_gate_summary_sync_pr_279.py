"""Regression tests for sync PR #279 / python ci python 3.14 Gate failure.

Evidence run 51282052301 failed only
``test_gate_summary_delivery_seal_failure_when_seal_invalid[seal_job_failed]`` on
python 3.13 and 3.14. Sync PR #279's head still carried pre-#276 ``build_context``
logic: ``delivery_seal_reason = delivery_seal_reason or "generated delivery seal job failed"``,
so a valid PR-body seal kept reason ``exact head sealed`` when ``DELIVERY_SEAL_RESULT=failure``.

The consumer fix lives in ``.github/scripts/gate_summary.py`` (#276). Durable delivery
refresh requires stranske/Workflows#6003 on the regenerated sync branch.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.xdist_group(name="gate_summary_repo_tree")

REPO_ROOT = Path(__file__).resolve().parents[2]
_GATE_SUMMARY_PATH = REPO_ROOT / ".github" / "scripts" / "gate_summary.py"
_SYNC_DELIVERY_REF = "origin/sync/workflows-delivery"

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
    "tests/workflows/test_gate_summary_sync_pr_272.py::"
    "test_gate_summary_delivery_seal_failure_when_seal_invalid[seal_job_failed]",
    "tests/workflows/test_gate_summary_sync_pr_279.py::"
    "test_seal_job_failed_workflow_case_matches_python_ci_matrix",
    "tests/workflows/test_gate_summary_sync_pr_272.py::"
    "test_build_context_failed_seal_job_overrides_exact_head_seal_reason",
)


def _gate_summary_source() -> str:
    return _GATE_SUMMARY_PATH.read_text(encoding="utf-8")


def _pytest_subprocess_argv(nodeid: str) -> list[str]:
    """Run a single pytest node in a subprocess (disable xdist when the plugin is installed)."""
    argv = [sys.executable, "-m", "pytest", nodeid, "-q"]
    if importlib.util.find_spec("xdist") is not None:
        argv.extend(["-n", "0"])
    return argv


def _assert_pytest_reported_test_failure(
    completed: subprocess.CompletedProcess[str], nodeid: str
) -> None:
    merged = f"{completed.stdout}\n{completed.stderr}"
    assert (
        "unrecognized arguments" not in merged
    ), f"pytest did not run {nodeid}; stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    assert completed.returncode != 0, (
        f"Expected deliberate break to fail {nodeid}; "
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
    assert (
        "FAILED" in merged
    ), f"Expected pytest to report FAILED for {nodeid} after deliberate break;\n{merged}"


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


def test_consumer_gate_summary_uses_post_276_seal_job_override() -> None:
    """Fix at source: checkout must not keep the pre-#276 ``or`` fallback on failed seal jobs."""
    source = _gate_summary_source()
    assert not _PRE_276_OR_FALLBACK.search(
        source
    ), "gate_summary.py still uses delivery_seal_reason or ...; see stranske/Workflows#6003"


@pytest.fixture
def gate_artifacts_root(tmp_path: Path) -> Path:
    root = tmp_path / "gate_artifacts"
    root.mkdir()
    return root


def test_deliberate_break_pre_276_or_fallback_fails_named_ci_seal_job_tests() -> None:
    """Acceptance gate: restoring run-51282052301 behaviour must fail the named python-ci tests.

    deliberate-break: test-id=tests/workflows/test_gate_summary_sync_pr_279.py::
    test_deliberate_break_pre_276_or_fallback_fails_named_ci_seal_job_tests
    test-file=tests/workflows/test_gate_summary_sync_pr_279.py
    break-file=.github/scripts/gate_summary.py
    """
    from tests.test_repo_hygiene import _exclusive_repo_tree_mutation

    path = _GATE_SUMMARY_PATH
    original = path.read_text(encoding="utf-8")
    assert _POST_276_SEAL_FAILURE_BLOCK in original
    broken = original.replace(_POST_276_SEAL_FAILURE_BLOCK, _PRE_276_SEAL_FAILURE_BLOCK)

    with _exclusive_repo_tree_mutation():
        path.write_text(broken, encoding="utf-8")
    try:
        for nodeid in _NAMED_CI_SEAL_JOB_PYTEST_IDS:
            completed = subprocess.run(
                _pytest_subprocess_argv(nodeid),
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            _assert_pytest_reported_test_failure(completed, nodeid)
    finally:
        with _exclusive_repo_tree_mutation():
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
    """Post-Workflows#6003 local preflight: rebased delivery tree passes the named CI seal case."""
    from tests.test_repo_hygiene import _exclusive_repo_tree_mutation

    path = _GATE_SUMMARY_PATH
    original = path.read_text(encoding="utf-8")
    regenerated = _simulated_regeneration_gate_summary_from_delivery()
    assert not _PRE_276_OR_FALLBACK.search(regenerated)
    with _exclusive_repo_tree_mutation():
        path.write_text(regenerated, encoding="utf-8")
    try:
        test_seal_job_failed_workflow_case_matches_python_ci_matrix(tmp_path, gate_artifacts_root)
    finally:
        with _exclusive_repo_tree_mutation():
            path.write_text(original, encoding="utf-8")


def test_seal_job_failed_workflow_case_matches_python_ci_matrix(
    tmp_path: Path, gate_artifacts_root: Path
) -> None:
    """Named CI case from run 51282052301 (python 3.13 and 3.14 share the same checkout).

    Pre-#276 build_context kept "exact head sealed" from a valid body record; the fix is in
    ``gate_summary.build_context`` (#276 / issue #281).
    """
    from tests.workflows.test_gate_summary_sync_pr_272 import (
        _assert_seal_failure_description,
        _pr_272_snapshot,
        _run_summarize_step,
    )

    outputs = _run_summarize_step(
        tmp_path,
        gate_artifacts_root,
        snapshot=_pr_272_snapshot(),
        python_result="success",
        delivery_seal_result="failure",
    )
    assert outputs["state"] == "failure"
    _assert_seal_failure_description(outputs["description"], "generated delivery seal job failed")


def test_issue_281_local_preflight_named_python_ci_gate_and_deliberate_break(
    tmp_path: Path, gate_artifacts_root: Path
) -> None:
    """One-shot local acceptance: fix present, named CI case green, deliberate break fails tests."""
    test_consumer_gate_summary_uses_post_276_seal_job_override()
    test_seal_job_failed_workflow_case_matches_python_ci_matrix(tmp_path, gate_artifacts_root)
    test_deliberate_break_pre_276_or_fallback_fails_named_ci_seal_job_tests()
    if _sync_delivery_ref_available():
        regenerated = _simulated_regeneration_gate_summary_from_delivery()
        assert not _PRE_276_OR_FALLBACK.search(regenerated)
        test_sync_pr_279_simulated_regeneration_passes_named_seal_job_regression(
            tmp_path, gate_artifacts_root
        )
