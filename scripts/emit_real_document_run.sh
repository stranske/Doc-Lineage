#!/usr/bin/env bash
set -euo pipefail
exec doc-lineage reference-run tests/fixtures/public_corpus/ri_sic/2025-02/bpea-ix-staff-memo.pdf --output "$1" --entity-ref fund:bpea_private_equity_fund_ix --as-of 2025-02-26
