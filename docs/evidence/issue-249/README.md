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
| Unattributed `summary` findings | 0 found on every channel sync-core writes to (see AC3). Whether a sync-core round ran on #251 at all is unverified: no round record names #251 |

## Commands and output

Rows under a `--json` command are condensed summaries of its JSON output, not the raw JSON.
Field values appear in the order the command names them, except that `title` is always the
last column. Raw JSON is shown where it was `[]`.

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
2026-12-09T17:53:24Z. Re-run in round 3 (2026-12-10): `--state open` still returns `[]`,
and `--state all` still shows #251 as the newest delivery PR. A later sync may open a
new PR on `sync/workflows-delivery`, but merged #251 cannot appear as open again; the
literal AC1 `--state open` query would return that new PR's number instead. Round 4
(2026-12-10T16:46Z): `--state open` still `[]`; the `sync/workflows-delivery` branch no
longer exists (`gh api repos/stranske/Doc-Lineage/branches/sync/workflows-delivery` returns
404); the newest `maint-68-sync-consumer-repos.yml` run is still `48479025945` (05:22Z).
Round 7 (2026-12-10T17:48Z): unchanged — `--state open` still `[]`, `--state all` still
shows #251 as the sole post-#245 delivery PR (`createdAt` 2026-12-10T05:23:48Z). A1 is
satisfied by that identification: the literal open query is empty because #251 merged; it
is not evidence that no delivery PR existed.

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

Sync-core writes in two places: it files a `pre-existing:` or `unattributed:` issue titled
`... on sync PR stranske/Doc-Lineage#<n>`, and it posts `<!-- sync-core/v1 handoff -->`
comments on the open finding. Both were read on 2026-12-10 (round 2):

```
gh issue list --repo stranske/Doc-Lineage --state all --search "in:title \"sync PR\"" --json number,title,state,createdAt
244  CLOSED  2026-12-09T08:16:47Z  unattributed: `summary` on sync PR stranske/Doc-Lineage#240 ...
241  CLOSED  2026-12-09T05:03:44Z  pre-existing: `summary` on sync PR stranske/Doc-Lineage#240 ...
248  CLOSED  2026-12-09T11:31:42Z  pre-existing: `detect changed files` on sync PR stranske/Doc-Lineage#240 ...
gh issue list --repo stranske/Doc-Lineage --state all --search "created:>=2026-12-10T05:23:00Z" --json number,title,state,createdAt
252  CLOSED  2026-12-10T09:24:09Z  [P2] Declare the reference run in interop/producer.json ...
gh issue view 244 --repo stranske/Doc-Lineage --json comments
  last sync-core/v1 handoff: 2026-12-09T12:17:08Z, about #240 head 63f3c9b8a1bb
gh issue view 241 --repo stranske/Doc-Lineage --json comments,state
  CLOSED; 4 comments (2 opener-core, 1 closer-core, 1 runtime-AC); no sync-core round comment, before or after #251
```

No finding issue names #251, none was filed after #251 opened, and #244 and #241 stayed
closed with no sync-core comment after 2026-12-09T12:17:08Z. Issue #241 has never carried a
sync-core round comment, so the #241 channel cited in `docs/evidence/issue-246/README.md`
(historical step 3) is not where sync-core reports. What these reads cannot show is that a
sync-core round ran on #251 before it merged (18 minutes after opening); no round record
naming #251 was found in this repo. A round that ran and found nothing and a round that
never ran look the same here.
