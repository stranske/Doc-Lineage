# Issue #246 verification evidence

Scope: verify regenerated PR #240 passes Gate `summary` and clears sync-core after PR #242 merged. No new gate/ruff code (per Non-Goals; #242 is sufficient).

## Verified on current main (bb6a266, includes #242)
- `pyproject.toml` has `[tool.ruff.lint.per-file-ignores]` N806/N816 for `scripts/**/*.py`, `tools/**/*.py`.
- `python -m ruff check scripts/check_deliberate_break.py scripts/ledger_validate.py tools/llm_provider.py` → All checks passed.
- PR #242 state: MERGED. Issue #241 state: CLOSED.

## PR #240 diagnosis
- Last pre-merge Gate run 48235539751: `python ci / lint-ruff` failed N816/N806 on 8 synced files; `summary` failed. Cause: PR #240 head (82c8f89) branched from base 988ad3e, before #242, so its tree lacks the per-file-ignores.
- Action taken: `gh pr update-branch 240` merged current main into `sync/workflows-delivery`. New Gate run 48289438566 then failed earlier: `generated delivery seal` → "sealed head does not match the PR head"; `detect changed files` failed; `python ci` skipped; `summary` failed. A hand merge invalidates the consumer-sync delivery seal, so this path cannot satisfy acceptance.

## Remaining (owner: consumer-sync automation, not this repo)
1. Next `maint-68-sync-consumer-repos` / sync-core round must regenerate PR #240 from current main and re-seal it; only then can `lint-ruff` and `summary` run and pass.
2. Confirm via `gh pr checks 240 --repo stranske/Doc-Lineage` and `gh run view <run-id> --repo stranske/Doc-Lineage --json jobs`.
3. Confirm next completed sync-core round on #241 no longer reports the `summary` finding via `gh issue view 241 --repo stranske/Doc-Lineage --json comments,state`.
4. `python -m pytest -q` on main is left to CI per dispatch constraint (no full suite locally).

Status: acceptance criteria NOT yet met. This file records evidence only; it does not claim PR #240 passes.
