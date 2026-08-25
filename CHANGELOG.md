# Changelog

All notable changes to Ledger. Any change to the normalisation spec or the split policy is
recorded here with the old and new hash, because those two things decide whether two accuracy
numbers are comparable at all.

## [Unreleased]

### Added
- **Harness first.** Frozen normalisation spec (`spec_hash d2d21ff092dcc195`), leakage-proof
  corpus splits derived from document content hashes, and a metrics module whose expected
  values are hand-derived in tests rather than produced by the code under test.
- **Engine.** Ingest (pdfplumber text + token boxes, pdftoppm rendering), Hunter/Mapper
  extraction, deterministic anchoring, declarative validation, seven-signal confidence fusion,
  conformal calibration with Tier 1 and Tier 3 certificates.
- **Backends.** `claude_cli` (subscription, no API key — the zero-added-cost path) and
  `anthropic_sdk` (client key, prompt caching, Batch API, strict tool use), behind a
  content-addressed transcript cache.
- **OCR as anchoring substrate** (`ledger.ocr`, RapidOCR). Restores the hallucination defence
  on photographed pages that have no text layer.
- **CLI** (`ledger extract|bench|validate-schema|corpus-info`), Makefile, GitHub Actions with
  a measuring-instrument-integrity job, and `scripts/check_regression.py`.
- **Reproducible capability probes** (`scripts/probe_backend.py`) behind every backend claim.
- **Synthetic corpus generator**, clean and degraded-photograph modes.
- **OCR + rules baseline** (`scripts/ocr_baseline.py`) for the head-to-head.

### Fixed (defects found by running the thing, not by tests)
- **Correct nulls were penalised as hallucinations.** A correctly returned `null` scored 0.263
  with `match_kind='absent'`, identical to an invented value. Absence is now verified against
  the field's own label (`null_corroborated` / `null_contradicted`); the same field went to
  0.935. Without this, no schema with optional fields could reach usable document
  straight-through.
- **Agreement could override an absent anchor.** "Both readings agreed on a hallucination"
  scored 0.61 under symmetric agreement weights. Agreement is now weak-positive /
  strong-negative and the anchor dominates; the same case scores 0.40.
- **Fuzzy anchors scored above their own base strength**, because similarity was blended in
  and similarity is ≥ the fuzzy threshold by construction. Fuzzy now scales within its band.
- **The CLI `result` field is not the response.** With multiple content blocks it holds only
  the last one — a probe got the literal string `"."`. The backend parses content blocks.
- **Token accounting under-reported ~200×** when only `input_tokens + output_tokens` were
  summed; the system prompt lands in `cache_creation_input_tokens`.

### Known limitations (stated, not hidden)
- **No CORD number yet.** The headline claim waits on it. The synthetic corpus is saturated
  (100.0% field exact match) and cannot support a product claim.
- **Not deterministic.** The subscription backend exposes no temperature or seed;
  reproducibility comes from the transcript cache and provenance says `sampling_control: none`.
- **Line items / tables not yet implemented** (P3). Scalar fields only.
- **Review queue store not yet implemented** (P5). Decisions are emitted; persistence is next.

### Spec hashes
| Date | `spec_hash` | Change |
|---|---|---|
| 2026-08-25 | `d2d21ff092dcc195` | initial frozen normalisation spec |
| 2026-08-25 | `c4affa3d33e9e26f` | numeric magnitudes beyond 1e30 are unparseable |

**On the second change.** A real benchmark run raised `decimal.Overflow` on one document: the
model emitted a value whose exponent overflowed `Decimal.normalize()`. Values beyond 1e30 are
now `ABSENT` rather than crashing — and rather than being accepted, which would be worse,
since a 1e400 "amount" passes every downstream numeric check.

Per `ACCURACY_SPEC.md`, changing comparison semantics invalidates comparability, so every
number was re-run under the new hash. The transcript cache made that nearly free: the model
calls were cache hits and only local scoring re-ran. Reports carrying `d2d21ff092dcc195` are
superseded and `scripts/check_regression.py` will refuse to compare across the boundary,
which is the gate working as intended.
