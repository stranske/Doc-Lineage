"""Gate `summary` job regression tests for sync PR #272 failure mode.

Sync PR #272 was a delivery PR on a stable sync branch that failed in the summary job.
These tests verify the gate_summary.py logic that handles delivery-sealed PRs.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_GATE_SUMMARY_PATH = REPO_ROOT / ".github" / "scripts" / "gate_summary.py"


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
summarize = gate_summary.summarize


@pytest.fixture
def gate_artifacts_root(tmp_path: Path) -> Path:
    root = tmp_path / "gate_artifacts"
    root.mkdir()
    return root


def test_gate_summary_delivery_seal_failure_when_seal_invalid(gate_artifacts_root: Path) -> None:
    """Regression test: summary job fails when delivery_seal_required=True and seal is invalid.

    This reproduces the failure mode from sync PR #272 where a delivery PR on a stable
    sync branch had an invalid or missing delivery seal, causing the summary to fail.
    """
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
