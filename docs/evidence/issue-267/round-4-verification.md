# Issue #267 — keepalive round 4/12 (2026-12-19)

Branch: `muse/issue-267` (PR [#268](https://github.com/stranske/Doc-Lineage/pull/268)). Carry-forward of closed PR #239 lockfile refresh.

## T1 — merge `main`

- `git fetch origin main && git merge origin/main` on `muse/issue-267`: **Already up to date** (merge-base `b73864b` = current `origin/main`).
- `requirements.lock` on this head is **byte-identical** to `origin/renovate/lock-file-maintenance-weekly-lock-file-maintenance:requirements.lock`.

## T2 / A1 — install and checks

- Fresh-venv `pip install -r requirements.lock` **not run here**: Cursor sandbox blocks `pip install` into `/tmp` venv (`Permission denied: permissions configuration`). Prior round recorded exit 0 on a host without that restriction.
- **CI proxy (same head `f22cb4d`)**: workflow_dispatch [CI run 50514833259](https://github.com/stranske/Doc-Lineage/actions/runs/50514833259) **success** — `Install dependencies` from lockfile, **Black**, **mypy**, **pytest with coverage** (3.13 and 3.14 matrix).
- Local sanity (ambient interpreter, not lockfile-isolated): `black --check .` exit 0; ambient `mypy src/doc_lineage` reports 2 unused-ignore errors (CI mypy on lockfile env passed).

## T3 — httpx2/httpcore2 / python-redlines-docxodus compatibility

- No `doc_lineage/` or `tests/` changes on this branch; **no incompatibility observed**. Full pytest in CI run 50514833259 passed on refreshed lock (`httpx2`/`httpcore2` 2.18.1, `python-redlines-docxodus` 3.1.1).

## T4 / A2 / A3 — push and GitHub status

- Dispatch requires **this** PR (#268), not reopening #239. `origin/muse/issue-267` at `f22cb4d` is pushed; Gate **SUCCESS** on PR #268.
- `gh run list --branch muse/issue-267 --repo stranske/Doc-Lineage`: latest **CI** run **success** (50514833259) on `f22cb4d`.
- Literal checklist branch `renovate/lock-file-maintenance-weekly-lock-file-maintenance`: latest completed runs **success**; `gh pr view 239 --json mergeable,baseRefName` → **MERGEABLE**, `main`, state **CLOSED** (unmerged).

## Scope note

Tasks T4/A2/A3 name PR #239 and the Renovate branch; #239 is closed and superseded by #268. Merge target for delivery is #268.