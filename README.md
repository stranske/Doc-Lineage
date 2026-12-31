# Doc-Lineage

Document lineage and blackline engine for recurring investment documents.

**Status:** created 2026-09-04 as part of the Research Program 2026-09 (see `stranske/Ready` → `research-program/`). Scope and architecture follow research briefs R1 (legal-document decomposition) and R2 (consultant-report diffing). The offline engine under `src/doc_lineage/` is partially shipped. Per-capability status (CLI names are `doc-lineage` subcommands from `build_parser()`):

| Capability | Status | CLI / entry | Details |
| --- | --- | --- | --- |
| Ingest (+ optional OCR) | shipped | `ingest` | [Ingest (M1)](#ingest-m1) |
| DOCX tracked-changes export | shipped | `export-docx`, `create-comparison` | [DOCX tracked-changes export](#docx-tracked-changes-export), [Comparison records](#comparison-records) |
| PDF section pairing | shipped | `pair-sections`, `lookup-section-pairing` | [Persisted PDF section pairing](#persisted-pdf-section-pairing), [section-pairing contract](docs/section-pairing.md) |
| PDF section classification | shipped | `classify-sections`, `lookup-classified-sections` | [Persisted PDF section pairing](#persisted-pdf-section-pairing), [section-pairing contract](docs/section-pairing.md) |
| Legal variable extraction | partial | `extract-variables` | documented management-fee forms only; [extraction coverage](docs/contracts/tracked-variable-v1.md#extraction-coverage) |
| Reference run | shipped | `reference-run` | [Reference run](#reference-run) |
| Fact-key map export | shipped | `export-fact-key-map` | [fact-key map](docs/fact-key-map.md) |
| EDGAR EX-10 harvest | shipped | `harvest-edgar` | `src/doc_lineage/harvest/` (fixture-backed offline harvest) |
| Legal clause vocabulary | shipped | library (`doc_lineage.vocab`) | [Interoperability](#interoperability) |
| Confirmed supersession / lineage | partial | library (CLI scan emits hints only) | [Confirmed document supersession](#confirmed-document-supersession) |
| PDF text extract for metrics | shipped | library (`doc_lineage.extract`) | [PDF extraction for metric consumers](#pdf-extraction-for-metric-consumers) |
| Compare / mutations / emit / blackline helpers | library / partial | no dedicated top-level CLI | packages under `src/doc_lineage/`; PDF text compare is not DOCX `export-docx` blackline |

Gaps and fidelity limits remain in the linked sections (for example PDF text compare vs DOCX blackline).

**Issue #115 scope and verification:** status-paragraph accuracy only — no runtime feature work, and library-only `compare` / `mutations` / `emit` / blackline helpers are not claimed as top-level CLI deliveries. Observable check: `python -m pytest tests/test_repo_hygiene.py -q` (nonzero collection; status and deliberate-break assertions pass). Deliberate-break: replacing this Status block with the pre-#115 unimplemented-engine paragraph fails `test_readme_mentions_every_cli_subcommand`; restoring this block restores a green run. A second control replaces the Status block with a CLI-name-only prose paragraph (no shipped/partial markers or markdown links) and fails the same test until restored.

## Reference run

Emit a fleet-layout reference run for the synthetic LPA fixture:

```bash
doc-lineage reference-run tests/fixtures/synthetic_lpa.pdf \
  --output artifacts/reference \
  --entity-ref fund:summit_arc_special_situations \
  --as-of 2024-06-30
# or via the conformance wrapper:
./scripts/emit_reference_run.sh artifacts/reference
```

The output folder contains `run.json` (`run-contract/v1`), `manifest.json` (`artifact-manifest/v1`),
`facts.json` (`fact-set/v1`), one root-level `evidence-<evidence_id>.json` per fact, and
`source/<filename>`. Existing `ingest`, `extract-variables`, and `export-fact-key-map` outputs are
unchanged.

Each management-fee fact in `facts.json` carries canonical typed fields:
- `value` and `unit`: annual fee as a decimal ratio (`0.0175` for 1.75%, `unit: "ratio_per_year"`),
  computed with `decimal.Decimal` alongside `as_reported_value` / `as_reported_unit`.
- `as_of`: caller-supplied ISO date (`YYYY-MM-DD`).
- `step` and `step_label`: zero-based schedule index and period text for stepped fees (omitted for a
  single-rate fee).

`run.json` `inputs.summary` also records document-level provenance for interoperability rule B10:

- `text_basis`: `native`, `ocr`, or `mixed`, derived from every verified ingest segment (not from
  individual facts).
- `pages_with_text`: count of distinct pages that yielded at least one text segment.

## DOCX tracked-changes export

Install the package and compare two DOCX files with the bundled local engine:

```bash
doc-lineage export-docx --original original.docx --modified revised.docx \
  --blackline --output redline.docx --author Counsel
```

The command writes native Word insertion/deletion markup. Without `--output`, it
writes DOCX bytes to standard output. Input files remain unchanged: destinations
that alias either input, including symbolic and hard links, are rejected.

## Comparison records

Create a local record, then export by ID in another process (even from another
working directory):

```bash
doc-lineage create-comparison --original original.docx --modified revised.docx
# prints cmp_<32 lowercase hexadecimal characters>
doc-lineage export-docx --blackline cmp_<printed value> --output redline.docx
```

Each JSON record has `schema_version: "docx-comparison/v1"`, a random UUID4-based
`comparison_id` (`cmp_` followed by 32 lowercase hex characters), ordered
`original_path` / `modified_path` absolute DOCX locations, and
`original_sha256` / `modified_sha256` digests of the complete original packages.
Records are created exclusively as `<ID>.json` in `~/.doc-lineage/comparisons`.
Use `--comparison-store /absolute/local/directory` on both commands to select a
different store. The ID is separate from ingest run IDs and content identities;
a filesystem path is never a comparison ID. Unknown IDs, malformed records and
unsupported schema versions fail explicitly.

At every ID export, both files are reopened and their bytes checked against the
stored SHA-256 digests before those same buffers reach the native redline renderer.
Missing/deleted sources or changed bytes fail without publishing output, including
stdout. An ID cannot be combined with replacement input paths. The bare boolean
`--blackline` file-pair form above remains available. Output aliases of either
source or the selected comparison record are rejected.

Retain the original DOCX files and any ingest manifests locally as immutable
evidence; these commands neither edit them nor copy them into a managed archive.
Records preserve source locations and hashes, not backup bytes: moving or deleting
an input prevents replay, and the CLI never silently substitutes another source.
This is a DOCX/package comparison through the existing tracked-changes renderer,
with its existing fidelity limits. Extracted-PDF text/section comparison remains a
distinct mode: it does not preserve DOCX layout, generate a Word package, or imply
PDF-to-DOCX conversion. No hosted service or database is required.

Source distributions include the export tests under `tests/export/` and their
`tests/fixtures/fact_key_map/tracked_variables.json` fixture so the native
tracked-changes acceptance tests can be run from the source archive.

## Persisted PDF section pairing

Use `doc-lineage pair-sections before-run after-run --store comparisons` to
validate two persisted PDF ingests and publish a content-bound section-pairing
artifact. `doc-lineage lookup-section-pairing <opaque-id> --store comparisons`
revalidates original bytes, manifests, segments, order and options before replay.
New ingests retain manifested original snapshots; legacy runs need re-ingest
into new directories. See [commands, API and replay contract](docs/section-pairing.md).
This **alignment-only** mode pairs numbered sections with manual review for
ambiguous or unmatched sections. It does not classify text differences, confirm
supersession, or produce a DOCX package.

Use `doc-lineage classify-sections before-run after-run --store comparisons` for
the **classified** mode: same section-ID pairing engine, plus packaged
`VERBATIM` / `NEAR_VERBATIM` / `REVISED` / `NEW` / `DROPPED` / `UNKNOWN_ABSENCE`
classes, T1–T3 tiers from `segment_classes.json`, and the silence invariant on
unambiguous pairs. Duplicate section IDs and low-confidence headers remain
explicit `manual_review` rows with segment and zero-based page provenance, not
automatic cross-version classifications. `doc-lineage lookup-classified-sections
<opaque-id> --store comparisons` replays bindings, catalogs and classifications
before printing JSON. Section pairing produces no DOCX output. DOCX export by
comparison ID is a separate, shipped mode; see
[Comparison records](#comparison-records).

## Intent

- Take two or more versions of a recurring document (PPM, LPA, side letter, consultant report, manager letter, DDQ) and produce:
  - a **blackline** (what changed, where, classified by kind of change),
  - a **lineage** (which document supersedes which; families of documents descending from a common template),
  - a set of **tracked variables** — clauses, defined terms, and recurring work units — extracted into a stable schema so documents and counterparties can be compared. The initial evidence-bearing `extract-variables` CLI supports only the documented management-fee forms; inspect its `unresolved.json` for unasserted clauses. See [extraction coverage](docs/contracts/tracked-variable-v1.md#extraction-coverage) for the offline ingest → extraction → fact-map commands.
- Run without servers: a Python library plus a static/offline review surface, producing HTML and CSV artifacts with one-click links back to the source document and page.
- **Synthetic and public data only** in this repository. No proprietary manager material is ever committed or used in tests.

## Confirmed document supersession

Filename prefixes suggest order; they do not establish supersession. Manifest
rows expose the suggested predecessor as `supersession_hint`, while `supersedes`
and `supersession_evidence` remain null until explicit evidence is supplied.
`build_supersession_chain` likewise returns no confirmed edges by default.

Both Python APIs accept `supersession_evidence`, keyed by the pair
`(prior_sha256, successor_sha256)` of original content digests:

```python
from pathlib import Path
from doc_lineage.manifest import write_manifest

claims = {
    (prior_sha256, successor_sha256): {
        "mechanism": "owner_assertion",
        "detail": "Corpus owner, 2026-10-13: the revised terms replace the prior terms.",
    }
}
write_manifest(Path("library"), Path("manifest.jsonl"), supersession_evidence=claims)
```

Pass the same mapping to `build_manifest_rows` or `build_supersession_chain`.
The allowed mechanisms are `source_metadata`, `content_comparison`, and
`owner_assertion`; each needs a specific nonempty string `detail`. The caller
supplies the actual notice, comparison, or dated assertion; the library validates
its structure and content binding, and does not invent or independently verify
that assertion. Evidence can connect renamed documents independently of filename
order. Both endpoints must exist in the supplied corpus. Self-links, multiple
predecessors, and cycles raise `ValueError` before publication.

All supplied lineage content IDs and claim endpoints must be lowercase SHA-256
digests, including records without claims. Invalid IDs raise before publication;
syntax validation cannot authenticate the caller's original-byte provenance.
See [the content identity boundary](docs/lineage-content-identity.md) for the
contract, migration from placeholder IDs, and public-API verification commands.

Claims apply to content identities, so identical copies share confirmed lineage.
Filename hints remain path-scoped. Renames preserve claims, but changed bytes
require a new claim. Supply evidence on every manifest scan: old serialized
claims are not silently trusted, and a scan without evidence clears old confirmed
links, including legacy filename-only links. The existing CLI scan supplies no
claims and therefore emits hints only. Text-layer annotations and unchanged-row
byte preservation retain their existing behavior.

## Ingest (M1)

`doc-lineage ingest` parses one document, splits it into page-anchored segments, and
writes a run directory containing `segments.json` and an `artifact-manifest.json`
conforming to `artifact-manifest/v1` (`docs/contracts/schemas/`):

```bash
doc-lineage ingest tests/fixtures/synthetic_lpa.pdf --output /tmp/out
```

Docling is the intended segmenter. It is an optional dependency, so the adapter falls
back to reading the PDF's own content streams when Docling is not importable, and every
run records which backend produced the text (`backend` in `segments.json`) so fallback
output is never mistaken for a Docling parse. Pages with no readable text layer are
reported in `pages_without_text_layer` rather than dropped — recognition (issue #3) is a
required stage here, so a page that yields nothing is a finding, not a silence.

Ingest now attempts local OCR for PDF pages the segmenter could not read, using
its existing bounded source-byte snapshot. Install the optional `ocr` extra and
local Tesseract to enable recognition; neither is mandatory. Python callers can
supply `ingest_document(..., ocr_backend=backend)` and disable recognition with
`ocr_enabled=False`; the CLI provides `--no-ocr`.

`segments.json` records each segment's `method` (`text`, `parser`, or `ocr`),
`unreadable_pages`, and `coverage` with `status` (`complete` or `partial`), total,
native, recognized, and unreadable page counts. `pages_without_text_layer`
retains the original segmenter's page findings even after recovery; only
`unreadable_pages` represents outstanding recovery. Page lists and segments are
one-based; emitted evidence locators follow the contract's zero-based pages.
The CLI prints coverage and warns about outstanding unreadable pages. Partial
ingest can still return 0 with that warning; an entirely unrecoverable document
returns 1 and publishes nothing. Recognition failure or a missing renderer never
creates placeholder text. Deterministic recognizer tests validate integration,
not Tesseract transcription accuracy.

## PDF extraction for metric consumers

The public extraction API returns page-attributed spans with two text views:

```python
from doc_lineage.extract import ExtractCache, extract

document = extract("report.pdf", cache=ExtractCache())
for span in document.spans:
    print(span.page, span.text)  # existing normalized text
    print(span.text_lines)      # source lines before PDF whitespace normalization
```

`text_lines` preserves line breaks and horizontal spacing within each extracted
line, so neighboring monetary units or percentage markers need not share a
downstream metric-input block. It also preserves the OCR recognizer's lines.
This is extracted text, not a table schema or a guarantee of metric accuracy;
consumers still need value, unit, and provenance tests. Office spans may leave
the additive field as `None`.

Disk caches retain the field. Older native-PDF cache entries without line data
are refreshed from the source; old OCR entries can recover lines from their
unflattened text. `ExtractCache()` uses memory only. OCR still requires the
`ocr` extra and a working local Tesseract installation; unreadable pages remain
visible in `document.coverage.pages_unreadable` and as one-based page numbers in
`document.coverage.unreadable_pages` (recomputed on every extraction, including
cache hits, without storing coverage in the cache).

Run `python -m pytest tests/test_extract_lines.py tests/test_extract_coverage.py -q`
to verify preserved lines, page attribution, OCR routing, and cache reloads.

## Interoperability

Identifiers and evidence objects follow the fleet conventions in `docs/contracts/` (`run-contract/v1`, `evidence-object/v1`, identity-map conventions). The versioned [legal clause vocabulary](vocab/legal-clauses.json) publishes 25 stable `ontology_key` values so sibling repos (`Inv-Man-Intake`, `Manager-Database`, `Pension-Data`) can adopt the same names. Load the full document with `from doc_lineage.vocab import load_legal_clauses` and `load_legal_clauses()`.

The keys adapt topics from [ILPA Principles 3.0](https://ilpa.org/wp-content/uploads/2019/06/ILPA-Principles-3.0_2019.pdf) and [CUAD v1](https://www.atticusprojectai.org/cuad/) (CC BY 4.0), with withdrawal fields supplied by the B2 owner default. Each entry records its source. `non_authoritative: false` identifies the canonical project vocabulary; these are project-defined identifiers, not identifiers issued by ILPA or CUAD or recommended contract terms.

## Scope, fixed 2026-09-04 by the work-environment inventory

The owner's work environment answered a structured information request, and its answers pin this repo's scope. The relevant facts:

- The document library is already a synced folder tree, one folder per manager then one per document category, holding roughly 3,800 PDFs, 480 spreadsheets and 170 Word documents in the manager portion alone. There is no document-management system to integrate with.
- **There are no stable document identifiers.** The filename is the de facto identifier and supersession is an ad hoc numeric-prefix convention. One existing tool already derives a content-hash identifier because path-based keys silently orphaned data whenever a document was renamed. Identity therefore has to be computed, and it has to survive renames.
- **A real minority of legal documents are scanned images with no text layer.** One recognition pass recovered more than twenty documents and five hundred pages that every prior text-based analysis had silently skipped. Optical character recognition is a required stage, not an enhancement, and any coverage figure computed without it is wrong.
- Three separate extraction implementations exist there today, each solving page pointers, content hashing and recognition fallback slightly differently. This repo replaces all three with one library.
- Two comparison tools already run there with real, named schemas: a consultant-report tracker with change, continuity, persistence and stale-flag ledgers, a section crosswalk, a five-value segment vocabulary and three materiality tiers; and a legal-document lineage tool with a seven-column material-change ledger and a three-tier materiality taxonomy mapped to named source fields. **This repo adopts those field names rather than inventing new ones.**

So the build order is: document identity and manifest, extraction with page pointers and a recognition fallback, the tracked-variable schema taken from the two existing tools, then the lineage and comparison engine. Rendering belongs to `stranske/Deliverable-Render`, not here.

Comparison catalog authority, mirror refresh commands, and acceptance checks are
documented in [Comparison catalog maintenance](docs/comparison-catalogs.md).

Manifest scans omit documents larger than the ingest limit (currently 100 MiB)
before hashing them, and log each skipped library path and size. The ingest command
rejects the same over-limit document. Split or reduce such a source before adding
it to an ingestable manifest; an omitted document is not an ingest success.

The small [static provenance link helper](docs/triple-link-resolver.md) resolves
document-page, mirror, and source-system links for consumers of tracked variables.
It does not implement the output renderer.

## Persisted ingest consumer audit

The bounded [source #113 audit](docs/reports/persisted-ingest-consumer-audit.md)
records the current persisted segment/evidence consumers, working restart
controls, identity boundaries and explicit sibling unknowns. Legal claim
production is owned by [#111 / PR #128](https://github.com/stranske/Doc-Lineage/pull/128),
and validated persisted section pairing by [#112 / PR #129](https://github.com/stranske/Doc-Lineage/pull/129).
The audit adds no production handoff and returns additional questions for human
decision. Native DOCX replay remains separate under [#110 / PR #127](https://github.com/stranske/Doc-Lineage/pull/127).

The inventory starts at `segments.json`, its segment evidence and artifact
manifest, follows section comparison and tracked-variable production, and includes
only the sibling handoffs directly documented above. The table summarizes all
eleven audit entries; the [full inventory](docs/reports/persisted-ingest-consumer-audit.md#complete-bounded-inventory)
records their contracts, production callers, source/test evidence, identity checks
and restart results. Dispositions describe the audit's reviewed base `aa2351f`,
not live sibling deployments or the current status of linked pull requests.

| Entries / contract | Producer → consumer | Reviewed disposition |
| --- | --- | --- |
| I1: segments, `evidence-object/v1`, `artifact-manifest/v1` | `ingest_document` → persisted segments/evidence | Confirmed publisher; manifested bytes, source digest and zero-based evidence pages checked. |
| I2/I4: numbered sections, `lineage-edges/v1`, synthetic mutation labels | persisted segment JSON → `mutations.detect` → `build_section_tree` / `align_sections` | Confirmed library/restart control; synthetic caller intentionally trusts supplied identity. Edges are pairing decisions, not authenticated provenance. |
| I3: validated persisted section comparison/reopen | ingest artifacts → supported comparison consumer | Confirmed missing validated transition on the reviewed base; owned by [#112](https://github.com/stranske/Doc-Lineage/issues/112) / [PR #129](https://github.com/stranske/Doc-Lineage/pull/129). |
| I5: legal `tracked-variable/v1` | ingest + original source → `publish_variables` → fact-map export | Confirmed for documented management-fee forms; owned implementation [#111](https://github.com/stranske/Doc-Lineage/issues/111) / [PR #128](https://github.com/stranske/Doc-Lineage/pull/128). Other clauses remain unresolved. |
| I6: `report_section` tracked variables | report segments → Doc-Lineage / Inv-Man-Intake claim producer | Unknown concrete production/restart handoff; contract ownership alone does not establish a gap. |
| I7: fact-key identity map | tracked-variable records → `export_fact_key_map` → Mosaic join | Confirmed local projection; extraction intentionally upstream, sibling consumption unknown. |
| I8: Mosaic claim/evidence closure | fact-map + claims/evidence → Mosaic bundle consumer | Intentional consumer responsibility; sibling runtime/restart unknown. |
| I9: static provenance links | tracked-variable provenance → `resolve_triple_link` | Confirmed authored-record control; actual legal output exposes the reported `mirror_root: "."` mismatch (H2). |
| I10: shared legal ontology keys | packaged vocabulary → sibling adopters | Confirmed vocabulary publication; claim extraction and sibling adoption unknown. |
| I11: adopted comparison ledger wire models | caller-authored section/year/page/text → ledger row constructors | Confirmed schema round trips; persisted-ingest production handoff unknown. |

The [additional findings](docs/reports/persisted-ingest-consumer-audit.md#additional-observations-returned-only-for-human-decision)
return the flattened-PDF heading limitation (H1), legal-output navigation mismatch
(H2) and sibling adoption questions (H3) for human review. They create no issues
and bundle no repairs. Original-document extraction/cache and corpus supersession
do not consume these persisted ingest artifacts and remain outside this inventory,
as do native DOCX-package replay and a general CLI or architecture refactor. The
original meta-proposal remains unilateral, not mutually accepted.

The real-PDF control in
[`tests/blackline/test_section_id_pairing.py`](tests/blackline/test_section_id_pairing.py)
reopens disk artifacts in a fresh process. It checks stable section pairing with
both matching and reversed page order, a changed fee, an unchanged term, segment
membership and source/page-bound evidence. See the
[delivery evidence](docs/evidence/issue-113/README.md) for historical checks and
the [continuation receipt](docs/evidence/persisted-ingest-continuation/README.md)
for the new regression and deliberate-break run.
