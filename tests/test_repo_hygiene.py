"""Repository-level checks for generated and deliberately vendored trees."""

import argparse
import io
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX dev hosts only
    fcntl = None

from doc_lineage.cli import build_parser

REPO_ROOT = Path(__file__).resolve().parents[1]
STALE_ENGINE_SENTENCE = "remains to be implemented"
STATUS_PREFIX = "**Status:**"
# Pre-#115 status claim used by the deliberate-break gate.
STALE_STATUS_PARAGRAPH = (
    "**Status:** created 2026-09-04 as part of the Research Program 2026-09 "
    "(see `stranske/Ready` → `research-program/`). Scope, architecture and first "
    "issues arrive from research briefs R1 (legal-document decomposition) and R2 "
    "(consultant-report diffing). The initial legal clause vocabulary and Python "
    "loader are available; the document processing engine remains to be implemented."
)


@contextmanager
def _exclusive_repo_tree_mutation() -> Iterator[None]:
    """Serialize deliberate-break tests across pytest-xdist workers on one host."""
    if fcntl is None:
        yield
        return
    lock_name = (
        "doc-lineage-repo-mutation-"
        + str(REPO_ROOT.resolve()).replace("/", "_").strip("_")
        + ".lock"
    )
    lock_path = Path(tempfile.gettempdir()) / lock_name
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def test_generated_dirs_untracked_and_vendored_preserved() -> None:
    root_modules = _git("ls-files", "node_modules")
    assert root_modules.returncode == 0
    assert not root_modules.stdout.strip(), "root node_modules must not be tracked"

    vendored_modules = _git(
        "ls-files",
        "--error-unmatch",
        "--",
        ".github/scripts/node_modules/minimatch/package.json",
    )
    assert vendored_modules.returncode == 0
    assert vendored_modules.stdout.strip(), "vendored minimatch tree must remain tracked"

    root_ignore = _git("check-ignore", "-q", "node_modules/probe.js")
    assert root_ignore.returncode == 0, "root node_modules must be ignored"

    vendored_ignore = _git(
        "check-ignore",
        "-q",
        "--no-index",
        ".github/scripts/node_modules/minimatch/package.json",
    )
    assert vendored_ignore.returncode == 1, "vendored minimatch tree must not be ignored"


def _cli_subcommand_names() -> set[str]:
    parser = build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return set(action.choices)
    raise AssertionError("build_parser() has no subcommands")


def _readme_status_paragraph(readme: str) -> str:
    """Return the Status block from **Status:** through the line before the next ## heading."""
    lines = readme.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith(STATUS_PREFIX)), None)
    if start is None:
        raise AssertionError("README.md missing **Status:** paragraph")
    end = start + 1
    while end < len(lines) and not lines[end].startswith("## "):
        end += 1
    return "\n".join(lines[start:end]).rstrip()


def test_readme_mentions_every_cli_subcommand() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    status = _readme_status_paragraph(readme)
    assert STALE_ENGINE_SENTENCE not in status
    assert STALE_ENGINE_SENTENCE not in readme
    assert "shipped" in status
    assert "partial" in status
    assert "](" in status, "README status paragraph must include markdown links"
    for name in sorted(_cli_subcommand_names()):
        assert (
            name in status
        ), f"README status paragraph must mention doc-lineage subcommand `{name}`"


def _prose_only_status_paragraph() -> str:
    """Valid-input control twin: every CLI name present, but no per-capability status/links."""
    names = ", ".join(f"`{name}`" for name in sorted(_cli_subcommand_names()))
    return (
        "**Status:** created 2026-09-04 as part of the Research Program 2026-09 "
        "(see `stranske/Ready` → `research-program/`). Scope and architecture follow "
        "research briefs R1 and R2. The offline engine under `src/doc_lineage/` covers "
        f"{names}. Gaps are described in later sections."
    )


def _assert_status_break_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replacement: str
) -> None:
    original = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    status = _readme_status_paragraph(original)
    broken = original.replace(status, replacement, 1)
    assert broken != original

    candidate = tmp_path / "README.md"
    candidate.write_text(broken, encoding="utf-8")
    monkeypatch.setattr(f"{__name__}.REPO_ROOT", tmp_path)

    with pytest.raises(AssertionError):
        test_readme_mentions_every_cli_subcommand()


def test_deliberate_break_stale_readme_status_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pre-#115 unimplemented-engine paragraph must fail the status hygiene gate."""
    assert STALE_ENGINE_SENTENCE in STALE_STATUS_PARAGRAPH
    _assert_status_break_fails(tmp_path, monkeypatch, STALE_STATUS_PARAGRAPH)


def test_deliberate_break_prose_only_status_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI names alone are not enough: shipped/partial markers and markdown links are required."""
    prose = _prose_only_status_paragraph()
    assert STALE_ENGINE_SENTENCE not in prose
    for name in _cli_subcommand_names():
        assert name in prose
    assert "shipped" not in prose
    assert "partial" not in prose
    assert "](" not in prose
    _assert_status_break_fails(tmp_path, monkeypatch, prose)


# Pre-correction README sentence used by the DOCX-by-ID deliberate-break gate.
STALE_DOCX_BY_ID_SENTENCE = (
    "it does not classify text differences, confirm supersession or complete native\n"
    "DOCX export by ID. Issue #15 remains pending that separate acceptance."
)
NO_DOCX_LIMIT = "section pairing produces no docx output"
DOCX_BY_ID_DOCS = {
    "README.md": "](#comparison-records)",
    "docs/section-pairing.md": "](../README.md#comparison-records)",
}


def _sentences(text: str) -> list[str]:
    flat = re.sub(r"\s+", " ", text)
    return re.split(r"(?<=[.!?])\s+", flat)


def test_docx_by_id_not_described_as_pending() -> None:
    """Export by comparison ID shipped; docs must not call it pending (issue #15)."""
    for relative, link in DOCX_BY_ID_DOCS.items():
        text = (REPO_ROOT / relative).read_text(encoding="utf-8")
        lowered = text.lower()
        flat = re.sub(r"\s+", " ", lowered)
        assert (
            "issue #15 remains pending" not in flat
        ), f"{relative} contains stale 'issue #15 remains pending' claim"
        assert (
            "issue #15 completion remain pending" not in flat
        ), f"{relative} contains stale 'issue #15 completion remain pending' claim"
        for sentence in _sentences(lowered):
            assert not (
                "#15" in sentence and "pending" in sentence
            ), f"{relative} describes issue #15 as pending: {sentence!r}"
        assert NO_DOCX_LIMIT in flat, f"{relative} must state section pairing yields no DOCX"
        assert link in text, f"{relative} must link to the Comparison records section"


def test_deliberate_break_docx_by_id_pending_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Restoring the old 'Issue #15 remains pending' sentence must fail the gate."""
    original = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    broken = original.replace(
        "Section pairing produces no DOCX output.",
        f"Section pairing produces no DOCX output. {STALE_DOCX_BY_ID_SENTENCE}",
        1,
    )
    assert broken != original

    (tmp_path / "docs").mkdir()
    (tmp_path / "README.md").write_text(broken, encoding="utf-8")
    (tmp_path / "docs" / "section-pairing.md").write_text(
        (REPO_ROOT / "docs" / "section-pairing.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setattr(f"{__name__}.REPO_ROOT", tmp_path)

    with pytest.raises(AssertionError, match=r"issue #15.*pending"):
        test_docx_by_id_not_described_as_pending()


def _assert_ruff_lint_matches_gate_scope(repo_root: Path | None = None) -> None:
    """Gate lint-ruff checks the repository tree, not only src/tests."""
    root = repo_root or REPO_ROOT
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--extend-exclude",
            ".workflows-lib",
            ".",
        ],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_ruff_lint_matches_gate_scope() -> None:
    with _exclusive_repo_tree_mutation():
        _assert_ruff_lint_matches_gate_scope()


# Sync PR #240 root cause (owner: this consumer repo, not Gate summary infra):
# Gate lint-ruff runs `ruff check .`, so synced `scripts/` and `tools/` are in scope.
# Sync delivery left mixedCase module-level exception tuples (ruff N816), which failed
# lint-ruff and made the Gate `summary` job report failure. Durable fix lives here in
# `pyproject.toml` per-file-ignores for synced trees plus restored constant names.

_SYNCED_SCRIPT_N816_IGNORE_SNIPPET = (
    "[tool.ruff.lint.per-file-ignores]\n"
    '# scripts/ and tools/ are synced from stranske/Workflows, which does not enable "N".\n'
    '"scripts/**/*.py" = ["N806", "N816"]\n'
    '"tools/**/*.py" = ["N806", "N816"]\n\n'
)


def test_sync_pr_240_gate_summary_failure_owner_is_consumer_repo() -> None:
    """Sync-core owner: consumer pyproject ruff policy, not Workflows Gate summary infra."""
    with _exclusive_repo_tree_mutation():
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert _SYNCED_SCRIPT_N816_IGNORE_SNIPPET.strip() in pyproject
        _assert_ruff_lint_matches_gate_scope()


def _deliberate_break_exception_tuple_name_triggers_gate_ruff(
    tmp_path: Path, relative_path: str, fixed_name: str, corrupted_name: str
) -> None:
    # Other xdist workers read the checkout's pyproject.toml during these probes.
    config = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert _SYNCED_SCRIPT_N816_IGNORE_SNIPPET in config
    (tmp_path / "pyproject.toml").write_text(
        config.replace(_SYNCED_SCRIPT_N816_IGNORE_SNIPPET, "", 1), encoding="utf-8"
    )
    original = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
    broken = original.replace(fixed_name, corrupted_name)
    assert broken != original, f"{fixed_name!r} not present in {relative_path}"
    path = tmp_path / relative_path
    path.parent.mkdir(parents=True)
    path.write_text(broken, encoding="utf-8")
    with pytest.raises(AssertionError, match=f"N816.*{re.escape(corrupted_name)}"):
        _assert_ruff_lint_matches_gate_scope(tmp_path)


# Sync PR #240 N816 sites restored on this branch; regenerate must keep these names so
# lint-ruff (and Gate summary) stay green after rebase onto main.
_SYNC_WORKFLOWS_DELIVERY_BRANCH = "sync/workflows-delivery"
_SYNC_PR_240_DELIVERY_REF = f"origin/{_SYNC_WORKFLOWS_DELIVERY_BRANCH}"


def _sync_workflows_delivery_ref_available() -> bool:
    return _git("rev-parse", "--verify", f"{_SYNC_PR_240_DELIVERY_REF}^{{commit}}").returncode == 0


def ensure_sync_workflows_delivery_ref() -> bool:
    """Best-effort fetch so workflow tests can simulate post-maint-68 delivery refresh."""
    if _sync_workflows_delivery_ref_available():
        return True
    fetch = _git(
        "fetch",
        "origin",
        f"{_SYNC_WORKFLOWS_DELIVERY_BRANCH}:refs/remotes/origin/{_SYNC_WORKFLOWS_DELIVERY_BRANCH}",
        "--depth=1",
    )
    if fetch.returncode != 0:
        return False
    return _sync_workflows_delivery_ref_available()


def _sync_pr_240_delivery_ref_available() -> bool:
    return ensure_sync_workflows_delivery_ref()


def _git_show_text(ref: str, relative_path: str) -> str:
    completed = _git("show", f"{ref}:{relative_path}")
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


_SYNC_PR_240_EXCEPTION_TUPLE_FIXES: tuple[tuple[str, str, str], ...] = (
    (
        "scripts/check_deliberate_break.py",
        "_SUBPROCESS_IMPORT_OS_ERRORS",
        "_subpsubpImpoOSEr_ERRORS",
    ),
    (
        "scripts/langchain/issue_pr_context.py",
        "_BASE64_DECODE_ERRORS",
        "_binaUnicUnicValu_ERRORS",
    ),
    (
        "scripts/ledger_validate.py",
        "_SUBPROCESS_ERRORS",
        "_subpsubp_ERRORS",
    ),
    (
        "scripts/runner_lib/core.py",
        "_RECORD_DECODE_ERRORS",
        "_binaUnicValujson_ERRORS",
    ),
    (
        "scripts/sync_status_file_ignores.py",
        "_BASE64_VALUE_ERRORS",
        "_binaValu_ERRORS",
    ),
    (
        "scripts/sync_test_dependencies.py",
        "_CONFIG_READ_ERRORS",
        "_confOSErUnic_ERRORS",
    ),
    (
        "tools/llm_provider.py",
        "_JSON_VALUE_ERRORS",
        "_jsonValu_ERRORS",
    ),
)


def _extract_delivery_archive(ref: str, dest: Path) -> None:
    """Unpack ``scripts/`` and ``tools/`` from *ref* into *dest*."""
    archive = subprocess.run(
        ["git", "archive", ref, "scripts", "tools"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
    )
    assert archive.returncode == 0, archive.stderr.decode()
    with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:") as tar:
        tar.extractall(dest, filter="data")


def _assert_delivered_tree_passes_ruff(root: Path, *, check_n816: bool = False) -> None:
    """Lint an unpacked delivery ``scripts/`` and ``tools/`` tree as delivered."""
    shutil.copy2(REPO_ROOT / "pyproject.toml", root / "pyproject.toml")
    if check_n816:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "ruff",
                "check",
                "--isolated",
                "--select",
                "N816",
                str(root / "scripts"),
                str(root / "tools"),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
    _assert_ruff_lint_matches_gate_scope(root)


def test_sync_pr_240_post_rebase_gate_lint_ruff_preflight() -> None:
    """Rebased sync PR #240 depends on restored tuple names plus gate-scope ruff clean."""
    with _exclusive_repo_tree_mutation():
        for relative_path, fixed_name, corrupted_name in _SYNC_PR_240_EXCEPTION_TUPLE_FIXES:
            text = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
            assert fixed_name in text, f"{relative_path} missing restored {fixed_name!r}"
            assert corrupted_name not in text, f"{relative_path} still has sync corruption"
        _assert_ruff_lint_matches_gate_scope()


@pytest.mark.parametrize(
    ("relative_path", "fixed_name", "corrupted_name"),
    list(_SYNC_PR_240_EXCEPTION_TUPLE_FIXES),
    ids=[
        "check_deliberate_break",
        "issue_pr_context",
        "ledger_validate",
        "runner_lib_core",
        "sync_status_file_ignores",
        "sync_test_dependencies",
        "llm_provider",
    ],
)
def test_sync_pr_240_open_delivery_head_still_has_tuple_corruption(
    relative_path: str,
    fixed_name: str,
    corrupted_name: str,
) -> None:
    """Open sync PR #240 still fails Gate lint-ruff until merge regenerates delivery."""
    if not _sync_pr_240_delivery_ref_available():
        pytest.skip(f"{_SYNC_PR_240_DELIVERY_REF} not available in this checkout")
    delivery_text = _git_show_text(_SYNC_PR_240_DELIVERY_REF, relative_path)
    if corrupted_name not in delivery_text:
        pytest.skip(
            f"{relative_path} on {_SYNC_PR_240_DELIVERY_REF} already regenerated; "
            "close post-merge preflight for sync PR #240 when Gate is green"
        )
    assert fixed_name not in delivery_text


def test_sync_pr_240_post_merge_regeneration_target_is_consumer_fix_branch() -> None:
    """Regenerated sync preserves restored tuple names even when later sync PRs update files."""
    if not _sync_pr_240_delivery_ref_available():
        pytest.skip(f"{_SYNC_PR_240_DELIVERY_REF} not available in this checkout")
    for relative_path, fixed_name, corrupted_name in _SYNC_PR_240_EXCEPTION_TUPLE_FIXES:
        delivery_text = _git_show_text(_SYNC_PR_240_DELIVERY_REF, relative_path)
        consumer_text = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
        assert fixed_name in consumer_text
        assert corrupted_name not in consumer_text
        if corrupted_name in delivery_text:
            assert fixed_name not in delivery_text
            assert (
                delivery_text != consumer_text
            ), f"{relative_path} still corrupt but matches consumer fix; re-verify Gate on PR #240"
        else:
            # origin/sync/workflows-delivery is reused across subsequent maint-68 sync PRs,
            # so regenerated files may carry newer upstream edits while keeping the restored
            # exception-tuple constant name and staying free of the PR #240 corruption.
            assert (
                fixed_name in delivery_text
            ), f"{relative_path} on {_SYNC_PR_240_DELIVERY_REF} missing restored {fixed_name!r}"


def test_sync_pr_240_simulated_regeneration_clears_delivery_n816() -> None:
    """Unpacked delivery ``scripts/`` and ``tools/`` pass N816 and Gate lint-ruff directly."""
    if not _sync_pr_240_delivery_ref_available():
        pytest.skip(f"{_SYNC_PR_240_DELIVERY_REF} not available in this checkout")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _extract_delivery_archive(_SYNC_PR_240_DELIVERY_REF, root)
        _assert_delivered_tree_passes_ruff(root, check_n816=True)


def test_sync_pr_240_simulated_regeneration_passes_gate_ruff_scope() -> None:
    """Unpacked delivery ``scripts/`` and ``tools/`` match Gate lint-ruff policy directly."""
    if not _sync_pr_240_delivery_ref_available():
        pytest.skip(f"{_SYNC_PR_240_DELIVERY_REF} not available in this checkout")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _extract_delivery_archive(_SYNC_PR_240_DELIVERY_REF, root)
        _assert_delivered_tree_passes_ruff(root)


def test_a_lint_fault_in_the_delivered_tree_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A lint fault in unpacked delivered scripts must fail the delivery lint tests."""
    real_extract = _extract_delivery_archive
    monkeypatch.setattr(f"{__name__}._sync_pr_240_delivery_ref_available", lambda: True)

    def _extract_clean_head(ref: str, dest: Path) -> None:
        assert ref == _SYNC_PR_240_DELIVERY_REF
        real_extract("HEAD", dest)

    monkeypatch.setattr(f"{__name__}._extract_delivery_archive", _extract_clean_head)
    test_sync_pr_240_simulated_regeneration_passes_gate_ruff_scope()
    test_sync_pr_240_simulated_regeneration_clears_delivery_n816()

    def _extract_with_f401_fault(ref: str, dest: Path) -> None:
        assert ref == _SYNC_PR_240_DELIVERY_REF
        real_extract("HEAD", dest)
        target = dest / "scripts" / "ledger_validate.py"
        original = target.read_text(encoding="utf-8")
        target.write_text(
            original + "\nimport os as _unused_delivery_lint_fault_probe\n",
            encoding="utf-8",
        )

    monkeypatch.setattr(f"{__name__}._extract_delivery_archive", _extract_with_f401_fault)
    with pytest.raises(AssertionError) as gate_exc:
        test_sync_pr_240_simulated_regeneration_passes_gate_ruff_scope()
    assert "F401" in str(gate_exc.value)
    assert "ledger_validate.py" in str(gate_exc.value)

    with pytest.raises(AssertionError) as n816_gate_exc:
        test_sync_pr_240_simulated_regeneration_clears_delivery_n816()
    assert "F401" in str(n816_gate_exc.value)
    assert "ledger_validate.py" in str(n816_gate_exc.value)

    def _extract_with_n816_fault(ref: str, dest: Path) -> None:
        assert ref == _SYNC_PR_240_DELIVERY_REF
        real_extract("HEAD", dest)
        target = dest / "scripts" / "ledger_validate.py"
        original = target.read_text(encoding="utf-8")
        broken = original.replace("_SUBPROCESS_ERRORS", "_subpsubp_ERRORS")
        assert broken != original
        target.write_text(broken, encoding="utf-8")

    monkeypatch.setattr(f"{__name__}._extract_delivery_archive", _extract_with_n816_fault)
    with pytest.raises(AssertionError) as n816_exc:
        test_sync_pr_240_simulated_regeneration_clears_delivery_n816()
    assert "N816" in str(n816_exc.value)
    assert "_subpsubp_ERRORS" in str(n816_exc.value)


def test_deliberate_break_corrupted_exception_tuple_name_fails_ruff(tmp_path: Path) -> None:
    """Sync regressions that mangle tuple names must fail the Gate lint step."""
    relative_path, fixed_name, corrupted_name = _SYNC_PR_240_EXCEPTION_TUPLE_FIXES[0]
    _deliberate_break_exception_tuple_name_triggers_gate_ruff(
        tmp_path, relative_path, fixed_name, corrupted_name
    )


@pytest.mark.parametrize(
    ("relative_path", "fixed_name", "corrupted_name"),
    list(_SYNC_PR_240_EXCEPTION_TUPLE_FIXES[1:]),
    ids=[
        "issue_pr_context",
        "ledger_validate",
        "runner_lib_core",
        "sync_status_file_ignores",
        "sync_test_dependencies",
        "llm_provider",
    ],
)
def test_sync_pr_240_n816_exception_tuple_corruption_fails_ruff(
    tmp_path: Path, relative_path: str, fixed_name: str, corrupted_name: str
) -> None:
    """Each N816 violation shipped on sync PR #240 must fail Gate-equivalent ruff."""
    _deliberate_break_exception_tuple_name_triggers_gate_ruff(
        tmp_path, relative_path, fixed_name, corrupted_name
    )
