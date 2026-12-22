"""Gate `summary` job state tracks interop validation (sync PR #272 failure mode)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_INTEROP_SELF_CHECK = REPO_ROOT / "scripts" / "interop_self_check.py"
_PRODUCER_JSON = REPO_ROOT / "interop" / "producer.json"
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


def test_gate_summary_job_succeeds_when_interop_self_check_passes() -> None:
    """Sync PR #272 interop validation must pass to keep Gate summary green."""
    result = subprocess.run(
        [sys.executable, str(_INTEROP_SELF_CHECK), "--producer", str(_PRODUCER_JSON)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"interop_self_check.py failed:\n{result.stdout}\n{result.stderr}"
    assert "level: 2" in result.stdout, "Expected interop level 2 in output"


def test_gate_summary_job_succeeds_with_interop_validation(gate_artifacts_root: Path) -> None:
    """Gate summary succeeds when interop self-check passes (sync PR #272)."""
    import tempfile

    # Run interop self-check to verify it passes
    interop_result = subprocess.run(
        [sys.executable, str(_INTEROP_SELF_CHECK), "--producer", str(_PRODUCER_JSON)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert interop_result.returncode == 0, f"interop_self_check.py failed:\n{interop_result.stdout}\n{interop_result.stderr}"

    # Gate summary should succeed when all checks pass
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


def test_interop_producer_config_is_valid() -> None:
    """Producer config must be valid JSON with expected structure."""
    producer_path = _PRODUCER_JSON
    assert producer_path.is_file(), f"Producer config not found: {producer_path}"

    data = json.loads(producer_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "Producer config must be a JSON object"
    assert data.get("schema_version") == "interop-producer/v1", "Invalid schema version"
    assert "repo" in data, "Missing repo field"
    assert "reference_run" in data, "Missing reference_run field"
    assert "expected_pages" in data, "Missing expected_pages field"


def test_expected_pages_json_is_valid() -> None:
    """Expected pages must be valid JSON with expected structure."""
    producer = json.loads(_PRODUCER_JSON.read_text(encoding="utf-8"))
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


@pytest.fixture
def gate_artifacts_root(tmp_path: Path) -> Path:
    root = tmp_path / "gate_artifacts"
    root.mkdir()
    return root
