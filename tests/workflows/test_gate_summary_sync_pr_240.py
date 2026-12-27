"""Gate `summary` job state tracks Python CI lint-ruff (sync PR #240 failure mode)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_GATE_SUMMARY_PATH = REPO_ROOT / ".github" / "scripts" / "gate_summary.py"


def _load_gate_summary():
    spec = importlib.util.spec_from_file_location("gate_summary", _GATE_SUMMARY_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gate_summary = _load_gate_summary()
SummaryContext = gate_summary.SummaryContext
summarize = gate_summary.summarize


def _write_python_summary_json(artifacts_root: Path, lint_outcome: str) -> None:
    job_dir = artifacts_root / "downloads" / "python-3.13"
    job_dir.mkdir(parents=True)
    payload = {
        "python_version": "3.13",
        "job_name": "python-3.13",
        "checks": {
            "lint": {"outcome": lint_outcome},
            "type_check": {"outcome": "success"},
            "tests": {"outcome": "success"},
            "coverage_minimum": {"outcome": "success"},
        },
    }
    (job_dir / "summary.json").write_text(json.dumps(payload), encoding="utf-8")


@pytest.fixture
def gate_artifacts_root(tmp_path: Path) -> Path:
    root = tmp_path / "gate_artifacts"
    root.mkdir()
    return root


def test_gate_summary_job_fails_when_python_ci_reports_failure_like_n816_lint_ruff(
    gate_artifacts_root: Path,
) -> None:
    """Sync PR #240 turned lint-ruff red; Gate `summary` must not report success."""
    _write_python_summary_json(gate_artifacts_root, "failure")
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
    )
    result = summarize(context)
    assert result.state == "failure"
    assert result.description.startswith("Python CI result:")


def test_sync_pr_240_post_rebase_ruff_clean_yields_gate_summary_success(
    gate_artifacts_root: Path,
) -> None:
    """Local preflight: Gate lint-ruff clean on this branch => Gate `summary` success."""
    from tests.test_repo_hygiene import (
        _assert_ruff_lint_matches_gate_scope,
        _exclusive_repo_tree_mutation,
    )

    with _exclusive_repo_tree_mutation():
        _assert_ruff_lint_matches_gate_scope()
    _write_python_summary_json(gate_artifacts_root, "success")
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
    )
    result = summarize(context)
    assert result.state == "success"
    assert result.description == "All Gate checks succeeded."


def test_gate_summary_job_succeeds_when_lint_ruff_clean_after_consumer_fix(
    gate_artifacts_root: Path,
) -> None:
    """Post-rebase sync PR #240 should match this green path once tuple names are restored."""
    _write_python_summary_json(gate_artifacts_root, "success")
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
    )
    result = summarize(context)
    assert result.state == "success"
    assert result.description == "All Gate checks succeeded."


def test_after_merge_sync_pr_240_regenerated_gate_summary_preflight(
    gate_artifacts_root: Path,
    tmp_path: Path,
) -> None:
    """Local preflight for merge task: regenerated sync PR #240 keeps lint-ruff and summary green."""
    from tests.test_repo_hygiene import (
        test_sync_pr_240_post_merge_regeneration_target_is_consumer_fix_branch,
        test_sync_pr_240_post_rebase_gate_lint_ruff_preflight,
        test_sync_pr_240_simulated_regeneration_clears_delivery_n816,
        test_sync_pr_240_simulated_regeneration_passes_gate_ruff_scope,
    )
    from tests.workflows.test_ruff_synced_scripts_config import (
        test_synced_trees_pass_n816_at_source_without_per_file_ignores,
    )

    test_sync_pr_240_post_rebase_gate_lint_ruff_preflight()
    test_sync_pr_240_post_merge_regeneration_target_is_consumer_fix_branch()
    test_sync_pr_240_simulated_regeneration_clears_delivery_n816()
    test_sync_pr_240_simulated_regeneration_passes_gate_ruff_scope()
    test_synced_trees_pass_n816_at_source_without_per_file_ignores(tmp_path)

    _write_python_summary_json(gate_artifacts_root, "success")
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
    )
    result = summarize(context)
    assert result.state == "success"
    assert result.description == "All Gate checks succeeded."


def test_sync_pr_240_regeneration_target_allows_non_corrupt_upstream_sync_updates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Later maint-68 sync PRs may update synced scripts while keeping restored tuple names."""
    from tests import test_repo_hygiene

    def fake_git_show_text(ref: str, relative_path: str) -> str:
        assert ref == test_repo_hygiene._SYNC_PR_240_DELIVERY_REF
        text = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
        if relative_path == "scripts/runner_lib/core.py":
            return text + "\n# Upstream sync update keeping _RECORD_DECODE_ERRORS intact.\n"
        return text

    monkeypatch.setattr(test_repo_hygiene, "_sync_pr_240_delivery_ref_available", lambda: True)
    monkeypatch.setattr(test_repo_hygiene, "_git_show_text", fake_git_show_text)

    test_repo_hygiene.test_sync_pr_240_post_merge_regeneration_target_is_consumer_fix_branch()


def test_sync_pr_240_regeneration_target_rejects_missing_restored_tuple_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regenerated delivery files must still retain the restored exception-tuple constant name."""
    from tests import test_repo_hygiene

    def fake_git_show_text(ref: str, relative_path: str) -> str:
        assert ref == test_repo_hygiene._SYNC_PR_240_DELIVERY_REF
        text = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
        if relative_path == "scripts/runner_lib/core.py":
            return text.replace("_RECORD_DECODE_ERRORS", "_RENAMED_DECODE_ERRORS")
        return text

    monkeypatch.setattr(test_repo_hygiene, "_sync_pr_240_delivery_ref_available", lambda: True)
    monkeypatch.setattr(test_repo_hygiene, "_git_show_text", fake_git_show_text)

    with pytest.raises(AssertionError, match="_RECORD_DECODE_ERRORS"):
        test_repo_hygiene.test_sync_pr_240_post_merge_regeneration_target_is_consumer_fix_branch()
