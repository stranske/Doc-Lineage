#!/usr/bin/env bash
set -euo pipefail
exec doc-lineage reference-run tests/fixtures/synthetic_lpa.pdf --output "$1" --entity-ref fund:summit_arc_special_situations --as-of 2024-06-30
