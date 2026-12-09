"""Synced scripts/tools keep non-pep8 names; src/ and tests/ still enforce N816."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SNIPPET = "_jsonValu_ERRORS = (ValueError,)\n"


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
    result = _check(stdin_filename)
    assert result.returncode == 0, result.stdout + result.stderr


def test_src_still_enforces_n816() -> None:
    result = _check("src/doc_lineage/example.py")
    assert result.returncode != 0
    assert "N816" in result.stdout
