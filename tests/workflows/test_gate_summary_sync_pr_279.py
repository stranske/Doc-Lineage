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
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_GATE_SUMMARY_PATH = REPO_ROOT / ".github" / "scripts" / "gate_summary.py"
_SYNC_DELIVERY_REF = "origin/sync/workflows-delivery"

_PRE_276_OR_FALLBACK = re.compile(
    r'delivery_seal_reason\s*=\s*delivery_seal_reason\s+or\s+"generated delivery seal job failed"'
)
_POST_276_OVERRIDE_GUARD = (
    "Keep the event's reason only when it is itself a failure; a valid body record"
)


def _gate_summary_source() -> str:
    return _GATE_SUMMARY_PATH.read_text(encoding="utf-8")


def _sync_delivery_ref_available() -> bool:
    completed = subprocess.run(
        ["git", "rev-parse", "--verify", f"{_SYNC_DELIVERY_REF}^{{commit}}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.returncode == 0


def _load_gate_summary():
    spec = importlib.util.spec_from_file_location("gate_summary", _GATE_SUMMARY_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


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
    assert (
        _POST_276_OVERRIDE_GUARD in source
    ), "Expected #276 build_context override comment in gate_summary.py"
    assert not _PRE_276_OR_FALLBACK.search(
        source
    ), "gate_summary.py still uses delivery_seal_reason or ...; see stranske/Workflows#6003"


@pytest.fixture
def gate_artifacts_root(tmp_path: Path) -> Path:
    root = tmp_path / "gate_artifacts"
    root.mkdir()
    return root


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


def test_pre_276_context_matches_seal_job_failed_ci_assertion(gate_artifacts_root: Path) -> None:
    """Run 51282052301 failed because Gate described a failed seal job as 'exact head sealed'."""
    gate_summary = _load_gate_summary()

    context = gate_summary.SummaryContext(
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
        delivery_seal_reason="exact head sealed",
    )
    result = gate_summary.summarize(context)

    assert result.state == "failure"
    assert result.description == "Generated delivery is not sealed: exact head sealed."


def test_build_context_post_276_names_failed_seal_job_on_valid_body_record(
    tmp_path: Path, gate_artifacts_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#276 build_context fix: checkout must override a valid body seal when the job failed."""
    from tests.workflows.test_gate_summary_sync_pr_272 import _pr_272_snapshot

    gate_summary = _load_gate_summary()
    snapshot = _pr_272_snapshot()
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps({"pull_request": snapshot}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setenv("GATE_ARTIFACTS_ROOT", str(gate_artifacts_root))
    monkeypatch.setenv("DELIVERY_SEAL_RESULT", "failure")
    monkeypatch.setenv("DOC_ONLY", "false")
    monkeypatch.setenv("RUN_CORE", "true")
    monkeypatch.setenv("PYTHON_RESULT", "success")

    context = gate_summary.build_context()

    assert context.delivery_seal_required
    assert not context.delivery_seal_valid
    assert context.delivery_seal_reason == "generated delivery seal job failed"


@pytest.mark.skipif(
    not _sync_delivery_ref_available(),
    reason="sync/workflows-delivery ref not fetched",
)
def test_sync_delivery_head_still_carries_pre_276_gate_summary() -> None:
    """Documents why python ci on open sync PR #279 stays red until Workflows #6003 lands."""
    synced = _git_show_gate_summary(_SYNC_DELIVERY_REF)
    assert _PRE_276_OR_FALLBACK.search(synced), (
        "Delivery head no longer has pre-#276 gate_summary; regenerate sync PR #279 and "
        "drop this assertion once maint-68 refresh includes Workflows#6003."
    )


def test_seal_job_failed_workflow_case_matches_python_ci_matrix(
    tmp_path: Path, gate_artifacts_root: Path
) -> None:
    """Named CI case from run 51282052301 (python 3.13 and 3.14 share the same checkout)."""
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
