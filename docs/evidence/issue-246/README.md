# Issue #246 verification evidence

Scope: verify regenerated PR #240 passes Gate `summary` and clears sync-core after PR #242 merged. No new gate/ruff code (per Non-Goals; #242 is sufficient).

## Verified on current main (bb6a266, includes #242)
- `pyproject.toml` has `[tool.ruff.lint.per-file-ignores]` N806/N816 for `scripts/**/*.py`, `tools/**/*.py`.
- `python -m ruff check scripts/check_deliberate_break.py scripts/ledger_validate.py tools/llm_provider.py` → All checks passed.
- PR #242 state: MERGED. Issue #241 state: CLOSED.

## PR #240 diagnosis
- Last pre-merge Gate run 48235539751: `python ci / lint-ruff` failed N816/N806 on 8 synced files; `summary` failed. Cause: PR #240 head (82c8f89) branched from base 988ad3e, before #242, so its tree lacks the per-file-ignores.
- Action taken: `gh pr update-branch 240` merged current main into `sync/workflows-delivery`. New Gate run 48289438566 then failed earlier: `generated delivery seal` → "sealed head does not match the PR head"; `detect changed files` failed; `python ci` skipped; `summary` failed. A hand merge invalidates the consumer-sync delivery seal, so this path cannot satisfy acceptance.

## Historical follow-up steps (superseded by rounds 9–10; do not follow)
1. _Historical:_ Next `maint-68-sync-consumer-repos` / sync-core round must regenerate PR #240 from current main and re-seal it; only then can `lint-ruff` and `summary` run and pass.
2. _Historical:_ Confirm via `gh pr checks 240 --repo stranske/Doc-Lineage` and `gh run view <run-id> --repo stranske/Doc-Lineage --json jobs`.
3. _Historical:_ Confirm next completed sync-core round on #241 no longer reports the `summary` finding via `gh issue view 241 --repo stranske/Doc-Lineage --json comments,state`.

## Current guidance (round 10 decision; owner: repo owner / consumer-sync automation)
- PR #240 is CLOSED-superseded with no successor, so steps 1–3 above will never complete against #240. The owner must either run `close-or-refresh-delivery` in the consumer-sync automation (stranske/Workflows) to create a regenerated delivery and re-scope T1/T2/A1/A2 to it, or close #246/#247 as superseded. This branch can do neither.
- Independent of that decision, the A1 clause `python -m pytest -q` passes on main remains actionable and still unverified: it does not depend on PR #240 and must be run on a host without the sandbox socket restriction (see pytest reconciliation below).
4. `python -m pytest -q` on main — attempted 2026-12-09 on this branch (main bb6a266 + this docs commit): the exact invocation fails in the local sandbox before collection because the `pytest-rerunfailures` plugin cannot bind a localhost socket (`PermissionError: [Errno 1] Operation not permitted`). With only that plugin disabled (`-p no:rerunfailures`), the suite runs: 817 passed, 1 skipped, 8 failed in 99s; the inspected failure (`test_sdist_includes_fact_key_map_fixture_with_export_tests`) fails for the same sandbox socket denial in its subprocess pytest call, i.e. an environment artifact, not a code defect. Main CI run 48272049091 (head bb6a266) concluded success, but the reusable CI workflow in stranske/Workflows invokes pytest as `pytest -p ci_test_growth` with extra arguments, so no run of the exact `python -m pytest -q` command on main exists yet. That exact invocation still must be arranged on a host without the sandbox socket restriction and its result recorded here.

Status: acceptance criteria NOT yet met. This file records evidence only; it does not claim PR #240 passes.

## Round 3 re-verification (2026-12-09, head 3210272)
- PR #242: MERGED, merge commit bb6a266 (current main). No change.
- PR #240: still OPEN, head 63f3c9b (hand-merge commit). Latest Gate run still 48289438566: `generated delivery seal` failure, `detect changed files` failure, `summary` failure, `python ci` skipped. No regeneration and no newer Gate run since round 2.
- `maint-68-sync-consumer-repos.yml` does not exist in stranske/Doc-Lineage (workflow list 404); it cannot be triggered from this repo. Regeneration must come from the consumer-sync automation (stranske/Workflows).
- Issue #241: CLOSED; no new sync-core round comment. Last comment parks unmet criteria in #246.
- Ruff on main re-checked: All checks passed.

Conclusion unchanged: T1/T2/A1/A2 remain blocked on external regeneration of PR #240. This branch cannot satisfy them by code edit.

## Round 4 re-verification (2026-12-09)
- `gh pr checks 240`: unchanged. Latest Gate run still 48289438566 — `generated delivery seal` fail ("sealed head does not match the PR head"), `detect changed files` fail, `summary` fail; `python ci / lint-ruff` absent (Gate stops at seal). No regeneration since round 3.
- `gh issue view 241`: still CLOSED, no new sync-core round; last comment remains the #246 park.
- `maint-68-sync-consumer-repos.yml`: still absent from this repo; not triggerable here.

Conclusion unchanged: T1/T2/A1/A2 remain blocked on external regeneration of PR #240.

## Round 5 re-verification (2026-12-09)
- Fresh `gh pr checks 240`: unchanged. Latest Gate run still 48289438566 — `generated delivery seal` fail, `detect changed files` fail, `summary` fail; `python ci` skipped, so `python ci / lint-ruff` never ran. No regeneration.
- Fresh `gh issue view 241`: still CLOSED, 3 comments, last is the #246 park. No new sync-core round.
- `maint-68-sync-consumer-repos.yml`: absent from this repo's workflow list; cannot be triggered here. Regeneration is owned by consumer-sync automation (stranske/Workflows).
- Ruff on the named synced files: All checks passed. Reported `python -m pytest -q` in this sandbox: 806 passed, 1 skipped, 8 failed, 11 errors — see reconciliation below; this result is not credited as an exact-command run, so A1's exact-command clause remains unverified on a clean host.

### Pytest reconciliation (rounds at line 18 vs round 5)
- Attempt 1 (commit `3210272`): exact `python -m pytest -q` fails before collection in this sandbox (`pytest-rerunfailures` cannot bind a localhost socket, `PermissionError: [Errno 1] Operation not permitted`). Re-probed in round 11 with `python -m pytest -q --collect-only`: same `INTERNALERROR` at `ServerStatusDB.sock.bind` before collection. The completed 817 passed / 1 skipped / 8 failed result came from the modified invocation with `-p no:rerunfailures`, not the exact command.
- Attempt 2 (round 5, commit `cf068f6`): reported completed counts (806 passed, 1 skipped, 8 failed, 11 errors) under the exact command label, but no environment change was recorded, the counts differ from attempt 1's plugin-disabled run, and the current sandbox still reproduces the pre-collection failure. It must therefore have run with the plugin disabled or in a different environment; as recorded it is not interpretable as an exact default-plugin run and is withdrawn as exact-command evidence. No reconciliation by environment change is available from the record.

Conclusion unchanged: T1/T2/A1/A2 remain blocked on external regeneration of PR #240. No code edit on this branch can seal or regenerate PR #240.

## Round 6 re-verification (2026-12-09)
- Fresh `gh pr checks 240`: unchanged. Latest Gate run still 48289438566 — `generated delivery seal` fail, `detect changed files` fail, `summary` fail; `python ci` skipped, so `python ci / lint-ruff` never ran. `gh run view 48289438566 --json jobs` confirms the same conclusions.
- PR #240: still OPEN, head still 63f3c9b (hand-merge commit). No regeneration. PR #242: still MERGED (bb6a266).
- Fresh `gh issue view 241`: still CLOSED, 3 comments, last is the #246 park. No new `sync-core` round.
- `maint-68-sync-consumer-repos.yml`: still absent from this repo's workflow list; cannot be triggered here. Regeneration is owned by consumer-sync automation (stranske/Workflows).
- No code change in this round; exact `python -m pytest -q` was not re-run because no code changed since round 5 and the sandbox socket artifact already documented stands.

Conclusion unchanged: T1/T2/A1/A2 remain blocked on external regeneration of PR #240.

## Round 7 re-verification (2026-12-09)
- Fresh `gh pr checks 240`: unchanged. Latest Gate run still 48289438566 — `generated delivery seal` fail, `detect changed files` fail, `summary` fail. No Gate run newer than 48289438566 exists; `python ci / lint-ruff` has still never run on a regenerated head.
- PR #240: still OPEN, head still 63f3c9b. No regeneration by the consumer-sync automation.
- Fresh `gh issue view 241`: still CLOSED, 3 comments, last (2026-12-09T09:58:58Z) is the #246 park. No new completed `sync-core` round, so T2/A2 remain unverifiable.

Conclusion unchanged: T1/T2/A1/A2 remain blocked on external regeneration of PR #240.

## Round 8 re-verification (2026-12-09)
- Fresh `gh pr checks 240`: unchanged. Latest Gate run still 48289438566 — seal, detect, and `summary` fail. No regenerated head.
- PR #240: still OPEN at 63f3c9b, updated 2026-12-09T11:17:46Z (keepalive bookkeeping only).
- Fresh `gh issue view 241`: still CLOSED, 3 comments, no new completed `sync-core` round.

Conclusion unchanged: T1/T2/A1/A2 remain blocked on external regeneration of PR #240.

## Round 9 re-verification (2026-12-09)
- PR #240: now CLOSED (2026-12-09T14:36:23Z, unmerged). Closing comment: "Closing this generated delivery as no longer current. delivery_reason: desired_tree_mismatch, delivery_disposition: superseded, next_command: close-or-refresh-delivery." No successor `sync/workflows-delivery` PR is open.
- `gh pr checks 240`: unchanged terminal state. Latest Gate run still 48289438566 — `generated delivery seal` fail, `detect changed files` fail, `summary` fail. `gh run view 48289438566 --json jobs` confirms: seal=failure, summary=failure, `python ci`=skipped, so `python ci / lint-ruff` never ran on this head.
- `gh issue view 241 --json comments,state`: still CLOSED, 3 comments, last is the #246 park (2026-12-09T09:58:58Z). No new completed `sync-core` round.
- `maint-68-sync-consumer-repos.yml`: still absent from this repo; regeneration remains owned by consumer-sync automation (stranske/Workflows). Open PR #245 (`fix(sync): restore ruff-clean exception tuple names`) is a related but separate fix, not a regenerated #240.
- Ruff spot check on the named synced files: All checks passed. Exact `python -m pytest -q` not re-run locally (full suite; CI owns it, and the sandbox socket artifact from round 5 stands).

Conclusion changed in kind: T1/T2 and the PR #240-delivery parts of A1/A2 are no longer merely blocked — as literally written against PR #240 they are unsatisfiable, because #240 is closed-superseded and will never be regenerated. They can only be satisfied by re-scoping to the next regenerated sync delivery (or closing #246 as superseded). No code edit on this branch can change that. One clause is distinct and remains actionable: A1's `python -m pytest -q` passes on main does not depend on PR #240's closure; it is still unverified only because no clean-host run of the exact command exists yet, and it should be run and recorded separately rather than treated as unsatisfiable.

## Round 10 re-verification (2026-12-09)
- No state change since round 9. PR #240 still CLOSED-superseded; `gh pr checks 240` still shows Gate run 48289438566 (seal/detect/`summary` fail, `python ci` skipped). Issue #241 still CLOSED with 3 comments and no new `sync-core` round. No successor `sync/workflows-delivery` PR exists; main still bb6a266.
- Decision needed from owner: run `close-or-refresh-delivery` in the consumer-sync automation (stranske/Workflows) to create a regenerated delivery, or close #246/#247 as superseded. This branch cannot do either.

## Round 11 re-verification (2026-12-09)
- Attempted `gh workflow run maint-68-sync-consumer-repos.yml --repo stranske/Doc-Lineage`: refused by orchestrator gh guard (production jobs are started by their own schedules/sync-core; dispatched agents may not start them). Workflow also absent from `gh workflow list` for this repo. Not triggered.
- Re-ran Gate: `gh run rerun 48289438566` re-queued run 48289438566 on closed PR #240; completed `failure` — `resolve Gate PR context`=failure, `summary`=failure, `python ci`=skipped (so `python ci / lint-ruff` never ran), seal/detect skipped. Confirms a re-run on the stale sealed head cannot satisfy T1/A1.
- `gh pr checks 240`: unchanged; `gh run view 48289438566 --json jobs` as above. PR #240 CLOSED at 63f3c9b, PR #242 MERGED bb6a266, main bb6a266, no open successor sync PR (open: #247, #245, #239, #238).
- `gh issue view 241 --json comments,state`: CLOSED, 3 comments, last 2026-12-09T09:58:58Z (#246 park). No new completed `sync-core` round, so T2/A2 unverifiable.

Conclusion unchanged: T1/T2/A1/A2 NOT done. They need sync-core/`close-or-refresh-delivery` in stranske/Workflows to create a regenerated, re-sealed delivery; this branch cannot start that production job.

## Round 12 re-verification (2026-12-09, final keepalive round)
- Fresh checks confirm no change: PR #240 still CLOSED at `63f3c9b` (closed 2026-12-09T14:36:23Z, superseded, no successor open — open PRs are only #247, #245, #239, #238). Issue #241 still CLOSED with 3 comments and no new completed `sync-core` round. `maint-68-sync-consumer-repos.yml` still absent from this repo.
- Therefore T1, T2, A1, and A2 remain NOT done and, as written against PR #240, unsatisfiable from this branch. No code edit here can regenerate or re-seal a delivery, trigger the production sync job, or create the required `sync-core` round. Closing action is for the repo owner: run `close-or-refresh-delivery` in stranske/Workflows and re-scope the criteria to the new delivery, or close #246/#247 as superseded. A1's `python -m pytest -q` on main clause remains separately actionable only on a clean host without the documented sandbox socket restriction.
