# Issue #267 — keepalive round 5/12 (2026-12-19)

Branch: `muse/issue-267` (PR [#268](https://github.com/stranske/Doc-Lineage/pull/268)). Lockfile carry-forward matches closed PR #239 head.

## T4 — push `renovate/lock-file-maintenance-weekly-lock-file-maintenance`

- `origin/renovate/lock-file-maintenance-weekly-lock-file-maintenance` at `574f99fa93f60d46ccf5f143e443189e4c8b5951` (same as PR #239 `headRefOid`). No new lockfile commit required on that branch; refreshed `requirements.lock` is already on remote.
- Delivery PR for #267 remains #268 on `muse/issue-267` (dispatch branch); not pushing evidence-only commits onto the Renovate branch.

## T4 / A2 / A3 — `gh` verification (2026-12-19 UTC)

```text
gh pr view 239 --repo stranske/Doc-Lineage --json mergeable,baseRefName
→ mergeable: MERGEABLE, baseRefName: main, state: CLOSED (unmerged)

gh run list --branch renovate/lock-file-maintenance-weekly-lock-file-maintenance --repo stranske/Doc-Lineage --workflow Gate --limit 1
→ completed success, pull_request, head chore(deps): refresh pip-compile outputs, run 50497141753

gh run list --branch muse/issue-267 --repo stranske/Doc-Lineage --limit 1
→ PR #268 Gate / gate pass (run 50516313903 on head b348e99)
```

A2 satisfied on the Renovate branch for PR #239’s lockfile head. A3 satisfied (`MERGEABLE` vs `main`). Merge path for issue closure is PR #268.