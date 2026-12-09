"""Synced scripts/tools keep non-pep8 names; src/ and tests/ still enforce N816."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from tests.test_repo_hygiene import _exclusive_repo_tree_mutation

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = REPO_ROOT / "pyproject.toml"
SNIPPET = "_jsonValu_ERRORS = (ValueError,)\n"
IGNORE_SNIPPET = '"scripts/**/*.py" = ["N806", "N816"]\n"tools/**/*.py" = ["N806", "N816"]\n'
_PER_FILE_IGNORE_BLOCK = (
    "[tool.ruff.lint.per-file-ignores]\n"
    '# scripts/ and tools/ are synced from stranske/Workflows, which does not enable "N".\n'
    + IGNORE_SNIPPET
    + "\n"
)


def _check(stdin_filename: str) -> subprocess.CompletedProcess[str]:
    ruff = shutil.which("ruff")
    assert ruff is not None
    return subprocess.run(
        [ruff, "check", "--stdin-filename", stdin_filename, "-"],
        input=SNIPPET,
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )


@pytest.mark.parametrize("stdin_filename", ["scripts/example.py", "tools/example.py"])
def test_synced_scripts_ignore_n816(stdin_filename: str) -> None:
    with _exclusive_repo_tree_mutation():
        result = _check(stdin_filename)
        assert result.returncode == 0, result.stdout + result.stderr


def test_src_still_enforces_n816() -> None:
    result = _check("src/doc_lineage/example.py")
    assert result.returncode != 0
    assert "N816" in result.stdout


def test_pyproject_ignores_n816_for_synced_scripts_and_tools() -> None:
    with _exclusive_repo_tree_mutation():
        text = PYPROJECT.read_text(encoding="utf-8")
        assert IGNORE_SNIPPET in text


def test_synced_trees_pass_n816_at_source_without_per_file_ignores(tmp_path: Path) -> None:
    """Restored tuple names fix Gate lint-ruff; ignores are policy, not the only guard."""
    with _exclusive_repo_tree_mutation():
        text = PYPROJECT.read_text(encoding="utf-8")
        assert _PER_FILE_IGNORE_BLOCK in text
        stripped = text.replace(_PER_FILE_IGNORE_BLOCK, "", 1)
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    (cfg_dir / "pyproject.toml").write_text(stripped, encoding="utf-8")
    ruff = shutil.which("ruff")
    assert ruff is not None
    result = subprocess.run(
        [
            ruff,
            "check",
            "--config",
            str(cfg_dir / "pyproject.toml"),
            "--extend-exclude",
            ".workflows-lib",
            "scripts",
            "tools",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_sync_pr_240_mixed_case_without_ignore_fails_n816() -> None:
    """Reproduce sync PR #240: N816 on scripts/ without consumer ignores."""
    ruff = shutil.which("ruff")
    assert ruff is not None
    result = subprocess.run(
        [
            ruff,
            "check",
            "--isolated",
            "--select",
            "N816",
            "--stdin-filename",
            "scripts/example.py",
            "-",
        ],
        input=SNIPPET,
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )
    assert result.returncode != 0
    assert "N816" in result.stdout
