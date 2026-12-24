"""The scaffold rename is load-bearing: CI installs the distribution by name and imports the package.

A leftover template name is not a cosmetic defect. It means the installed distribution and the
imported module disagree, which surfaces later as an import error in a workflow rather than here.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from collections.abc import Callable
from email.parser import BytesParser
from email.policy import default
from typing import Any


def test_distribution_and_package_names_are_not_the_template_placeholder() -> None:
    data = tomllib.loads(pathlib.Path("pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["name"] == "doc-lineage"
    assert importlib.metadata.metadata("doc-lineage")["Name"] == "doc-lineage"
    assert "doc-lineage" in importlib.metadata.packages_distributions()["doc_lineage"]
    assert not pathlib.Path("src/my_project").exists()


def test_package_imports_and_exposes_a_version() -> None:
    mod = importlib.import_module("doc_lineage")
    assert mod.__version__


_TRANSIENT_COPYTREE_PATTERNS: tuple[str, ...] = (
    ".git",
    ".gitnexus",
    ".venv",
    "build",
    "dist",
    "*.egg-info",
    "__pycache__",
    "*.pyc",
    "*.pyo",
    "*.pyc.*",
    "*.pyo.*",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".coverage",
    ".coverage.*",
    "node_modules",
    ".workflows-lib",
    "gate_artifacts",
)


def _wheel_copytree_ignore() -> Callable[[Any, list[str]], set[str]]:
    return shutil.ignore_patterns(*_TRANSIENT_COPYTREE_PATTERNS)


def _sdist_copytree_ignore() -> Callable[[Any, list[str]], set[str]]:
    return shutil.ignore_patterns(*_TRANSIENT_COPYTREE_PATTERNS)


def test_package_copytree_filters_exclude_coverage_artifacts(tmp_path: pathlib.Path) -> None:
    """Both wheel and sdist packaging paths must ignore transient worker and cache files."""
    for label, ignore in (
        ("wheel", _wheel_copytree_ignore()),
        ("sdist", _sdist_copytree_ignore()),
    ):
        workspace = tmp_path / f"{label}-workspace"
        workspace.mkdir()
        (workspace / "pyproject.toml").write_text('[project]\nname = "probe"\n', encoding="utf-8")
        (workspace / ".coverage").write_text("worker", encoding="utf-8")
        (workspace / ".coverage.worker").write_text("worker", encoding="utf-8")
        (workspace / "__pycache__").mkdir()
        (workspace / "__pycache__" / "probe.cpython-314.pyc").write_bytes(b"bytecode")
        (workspace / "probe.pyc").write_bytes(b"bytecode")
        (workspace / "probe.pyo").write_bytes(b"bytecode")
        (workspace / "probe.cpython-314.pyc.12345").write_bytes(b"atomic-temp")
        (workspace / "probe.cpython-314.pyo.12345").write_bytes(b"atomic-temp")
        for transient_dir in (
            ".mypy_cache",
            ".ruff_cache",
            ".pytest_cache",
            ".gitnexus",
            "node_modules",
            ".workflows-lib",
            "gate_artifacts",
        ):
            (workspace / transient_dir).mkdir()
            (workspace / transient_dir / "state.tmp").write_text("transient", encoding="utf-8")

        source = tmp_path / f"{label}-source"
        shutil.copytree(workspace, source, ignore=ignore)
        assert not (source / ".coverage").exists()
        assert not (source / ".coverage.worker").exists()
        assert not (source / "__pycache__").exists()
        assert not (source / "probe.pyc").exists()
        assert not (source / "probe.pyo").exists()
        assert not (source / "probe.cpython-314.pyc.12345").exists()
        assert not (source / "probe.cpython-314.pyo.12345").exists()
        for transient_dir in (
            ".mypy_cache",
            ".ruff_cache",
            ".pytest_cache",
            ".gitnexus",
            "node_modules",
            ".workflows-lib",
            "gate_artifacts",
        ):
            assert not (source / transient_dir).exists()
        assert (source / "pyproject.toml").exists()


def test_built_wheel_publishes_doc_lineage_project_urls(tmp_path: pathlib.Path) -> None:
    source = tmp_path / "source"
    shutil.copytree(
        pathlib.Path(__file__).resolve().parents[1],
        source,
        ignore=_wheel_copytree_ignore(),
    )
    (source / "dist").mkdir()
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from setuptools.build_meta import build_wheel; build_wheel('dist')",
        ],
        cwd=source,
        check=True,
        capture_output=True,
        text=True,
    )

    [wheel] = (source / "dist").glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        [metadata_name] = (
            name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
        )
        metadata = BytesParser(policy=default).parsebytes(archive.read(metadata_name))

    canonical_url = "https://github.com/stranske/Doc-Lineage"
    assert sorted(metadata.get_all("Project-URL", [])) == [
        f"Homepage, {canonical_url}",
        f"Repository, {canonical_url}",
    ]


def test_sdist_includes_fact_key_map_fixture_with_export_tests(tmp_path: pathlib.Path) -> None:
    fixture_path = pathlib.PurePosixPath("tests/fixtures/fact_key_map/tracked_variables.json")
    expected_paths = {
        pathlib.PurePosixPath("tests/export/test_fact_key_map.py"),
        pathlib.PurePosixPath("tests/export/test_fact_key_map_cli.py"),
        fixture_path,
        pathlib.PurePosixPath("tests/fixtures/synthetic_lpa.pdf"),
    }
    source = tmp_path / "source"
    shutil.copytree(
        pathlib.Path(__file__).resolve().parents[1],
        source,
        ignore=_sdist_copytree_ignore(),
    )
    output = source / "dist"
    output.mkdir()
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from setuptools.build_meta import build_sdist; build_sdist('dist')",
        ],
        cwd=source,
        check=True,
        capture_output=True,
        text=True,
    )

    archives = list(output.glob("*.tar.gz"))
    assert len(archives) == 1
    with tarfile.open(archives[0], "r:gz") as archive:
        members = {
            pathlib.PurePosixPath(*pathlib.PurePosixPath(member.name).parts[1:]): member
            for member in archive.getmembers()
        }
        assert expected_paths <= members.keys()

        archived_fixture = archive.extractfile(members[fixture_path])
        assert archived_fixture is not None
        assert archived_fixture.read() == (source / fixture_path).read_bytes()

        extracted = tmp_path / "extracted"
        archive.extractall(extracted, filter="data")

    [sdist_root] = extracted.iterdir()
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/export/test_fact_key_map.py",
            "tests/export/test_fact_key_map_cli.py",
            "-q",
            "-m",
            "not slow",
        ],
        cwd=sdist_root,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "28 passed" in completed.stdout
