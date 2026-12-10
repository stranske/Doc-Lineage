# Issue #249 — Gate `summary` on the post-#245 sync delivery PR

Verify-only follow-up of #244. PR #245 (merged 2026-12-09T17:53:24Z) restored ruff-clean
exception-tuple names in synced `scripts/tools`. This records whether the next sync
delivery PR built after it ran a green Gate `summary` and stayed clear of a new
unattributed `summary` finding. Every value below was read from GitHub on 2026-12-10.

## Result

| Check | Value |
|---|---|
| Post-#245 delivery PR | #251 `chore: sync workflow templates`, head `893e5512b95a`, created 2026-12-10T05:23:48Z, merged 2026-12-10T05:41:52Z (merge commit `a8ab8c51f6d4`) |
| Gate run on that head | `48479221246`, conclusion `success` |
| Gate `summary` job | `success` |
| Gate `python ci / lint-ruff` | `success` (the N816 failure #245 fixed does not recur) |
| Unattributed `summary` findings | 0 |

## Commands and output

Workflows sync runs after #245 merged (`maint-68-sync-consumer-repos.yml`):

```
gh run list --repo stranske/Workflows --workflow maint-68-sync-consumer-repos.yml --limit 2 --json databaseId,conclusion,createdAt,headSha
48479025945  success  2026-12-10T05:22:20Z  21bef43d138e
48476323898  success  2026-12-10T05:01:15Z  21bef43d138e
```

AC1, delivery PR:

```
gh pr list --repo stranske/Doc-Lineage --head sync/workflows-delivery --state open --json number,updatedAt
[]
gh pr list --repo stranske/Doc-Lineage --head sync/workflows-delivery --state all --limit 2 --json number,state,mergedAt
251  MERGED  2026-12-10T05:41:52Z
240  CLOSED  -
```

The `--state open` query from the issue returns `[]` because the delivery PR it looks for
(#251) merged about 18 minutes after it opened. The query is still the right one; it just
ran after the PR had closed. #251 is the only delivery PR created after
2026-12-09T17:53:24Z.

AC2, Gate `summary` on the delivery head:

```
gh run list --repo stranske/Doc-Lineage --branch sync/workflows-delivery --workflow Gate --limit 1 --json databaseId,conclusion,headSha
48479221246  success  893e5512b95a321c0c1a6fde283047453f910469
gh run view 48479221246 --repo stranske/Doc-Lineage --json jobs --jq '.jobs[] | select(.name=="summary") | .conclusion'
success
```

Attempt 1 of that run failed. Its `generated delivery seal`, `detect changed files` and
`summary` jobs all stopped on the same line:
`Mutable generated delivery is not mergeable: delivery_not_sealed:staging. Maint 71 must
seal this exact head after bounded reviewer settlement.` That is the delivery-seal gate
working as designed: a staging head fails until Maint 71 seals it. Attempt 2 ran on the
same head after the seal and passed. It was not a lint failure; `lint-ruff` passed.

AC3, no unattributed `summary` finding:

```
gh pr view 251 --repo stranske/Doc-Lineage --json comments
```

#251 has four comments: CodeRabbit (review skipped for sync labels), the gate-summary
status table, and two workflow fingerprints. None is a sync-core classifier round and
none names an unattributed `summary`.

```
gh issue list --repo stranske/Doc-Lineage --state open --search "unattributed summary" --json number,title
249  [backlog] Doc-Lineage#244: evidence — green Gate summary on next sync delivery PR + sync-core clearance
```

The only match is this issue. The earlier finding, #244 (`unattributed: summary on sync
PR #240`), is closed.
