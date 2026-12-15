# ARCHITECTURE — Ledger

**Date:** 2026-08-25 · Background: `RESEARCH.md` · Decisions: `DECISIONS.md`

Design rule running through everything below: **the engine does not trust the model.** Every model output
passes through machinery that can contradict it using evidence the model did not produce.

---

## 1. Pipeline

```
                      ┌──────────────────────────────────────────────┐
  document ──────────▶│ 1  INGEST                                    │
  (pdf/png/jpg)       │    hash → page inventory → text-layer probe  │
                      └───────────────────┬──────────────────────────┘
                                          │  PageEvidence[]  (text + token boxes, or raster)
                      ┌───────────────────▼──────────────────────────┐
                      │ 2  EXTRACT  (two structurally asymmetric reads)│
                      │    HUNTER  field-guided  → invents on absence │
                      │    MAPPER  doc-guided    → misses non-salient │
                      └───────────────────┬──────────────────────────┘
                                          │  two candidate records
        ┌─────────────────────────────────┼─────────────────────────────────┐
        ▼                                 ▼                                 ▼
┌───────────────┐              ┌────────────────────┐            ┌──────────────────┐
│ 3a ANCHOR     │              │ 3b RECONCILE       │            │ 3c VALIDATE      │
│ find value in │              │ hunter vs mapper   │            │ type / format /  │
│ page text →   │              │ agreement pattern  │            │ cross-field      │
│ page + span   │              │                    │            │ arithmetic       │
│ (deterministic│              │                    │            │ (capped signal,  │
│  provenance)  │              │                    │            │  never proof)    │
└───────┬───────┘              └─────────┬──────────┘            └────────┬─────────┘
        └────────────────────────────────┼────────────────────────────────┘
                      ┌──────────────────▼──────────────────┐
                      │ 4  SCORE — continuous fused score    │
                      │    logistic, low-capacity, per field │
                      └──────────────────┬──────────────────┘
                      ┌──────────────────▼──────────────────┐
                      │ 5  DECIDE — calibrated threshold τ    │
                      │    from a CalibrationCertificate      │
                      └──────┬───────────────────────┬───────┘
                  accept ◀───┘                       └───▶ review queue (SQLite)
                      │                                        │ corrections keyed by
                      ▼                                        │ (document, field_path)
              6  OUTPUT  json/csv/parquet                       ▼
                 + accuracy & coverage report            few-shot pool (train split only)
```

---

## 2. Modules

| Module | Package | Responsibility |
|---|---|---|
| Ingest | `ledger.ingest` | Hash, page inventory, native-text extraction + token boxes (`pdfplumber`), rasterisation (`pdftoppm`), image normalisation. Emits `PageEvidence`. |
| Schema | `ledger.schema` | Client-authored field definitions → Pydantic model + JSON Schema. The *only* thing that changes per job. |
| Backends | `ledger.backends` | `claude_cli` (subscription, zero added cost) and `anthropic_sdk` (client key). One interface, content-block in / structured-out. |
| Extract | `ledger.extract` | Hunter and Mapper strategies, prompt assembly, few-shot injection, transcript cache. |
| Anchor | `ledger.anchor` | Deterministic value→page-span location. Provenance **and** hallucination signal. |
| Validate | `ledger.validate` | Type, format, regex, cross-field arithmetic, spatial coherence. Rules are data, not code. |
| Confidence | `ledger.confidence` | Signal extraction → continuous fused score. |
| Calibrate | `ledger.calibrate` | Document-split conformal / Learn-then-Test. Emits a `CalibrationCertificate`. |
| Review | `ledger.review` | SQLite store, queue, corrections, audit record, purge. |
| Report | `ledger.report` | Accuracy, coverage-at-risk, calibration curve, cost. |
| Bench | `ledger.bench` | Runs calibration and measurement over a corpus; evaluates the pre-registered kill criteria mechanically. |
| Corpus | `ledger.corpus` | Manifest loading with **leakage-proof splits** derived from content hashes; `LeakageError` on any held-out document reaching a prompt. |
| Normalise | `ledger.normalise` | The frozen normalisation spec (`spec_hash`) that anchoring and scoring both use, so they can never disagree about what "equal" means. |
| Metrics | `ledger.metrics` | Exact match, invention, coverage, selective risk, straight-through; expected values hand-derived in tests. |
| OCR | `ledger.ocr` | RapidOCR as the local anchoring substrate for pages with no text layer. |
| Tables | `ledger.tables` | Line-item row matching (key-based, never positional) and per-row scoring. |
| Output | `ledger.output` | JSON / CSV / Parquet export, `accepted_only` by default, field-level PII redaction. |
| API | `ledger.api` | The optional FastAPI service: auth, per-key admission control (concurrency cap + token bucket, `429`), upload limits, security headers and correlation ids, a generic-500 exception handler, the value-free audit log, the separated `accepted` / `needs_review` shape, the two fail-closed startup guards. See `docs/API_REFERENCE.md`. |
| Shadow Audit | `ledger.shadow_audit` | Judges an incumbent's posted values against the page with no labels and no model calls (D-30). |

---

## 3. The three decisions that carry the design

### 3.1 Provenance is computed, never reported by the model

Probe 4 showed model citations return empty **[V]**, and API docs make citations mutually exclusive with
structured outputs. So `ledger.anchor` locates every extracted value in the page's own text and records
`(page, char_span, bbox?, match_kind)`.

`match_kind` ∈ `exact | normalised | fuzzy | absent`, and it is a **confidence signal, not just metadata**.
`absent` — the value appears nowhere on the page it was allegedly read from — is the single strongest
hallucination indicator we have, computed with zero model calls.

Matching runs on the normalised form (`1,368.00` ≡ `1368.00` ≡ `1 368,00`) using the same pre-registered
normalisation spec the benchmark scores with, so anchoring and scoring can never disagree about what "equal"
means.

### 3.2 Two structurally asymmetric reads, not n samples of one

Self-consistency fails through correlated errors **[V]**. Hunter and Mapper differ in *output structure*, so
their biases point in opposite directions:

| Pattern | Reading |
|---|---|
| both agree, anchored `exact` | strongest accept evidence |
| both agree, `absent` anchor | **agreement on a hallucination** — both wrong together; the case self-consistency cannot catch and anchoring can |
| Hunter=value, Mapper=null | classic invention-on-absence → strong negative |
| Hunter=null, Mapper=value | non-salient field Hunter's query missed → moderate negative, often *Mapper* is right |
| disagree on value | genuine ambiguity → review |

The Mapper runs on the cheaper model: it reads holistically and does not need to be the stronger reasoner.

### 3.3 The certificate is a first-class artifact

Not a float in a config. A `CalibrationCertificate` records: schema id + version, corpus id + document
hashes, split hashes, α, δ, tier, τ, achieved coverage, achieved risk, design effect, distinct-score-count,
model + prompt + normalisation-spec versions, and the timestamp.

A decision cites the certificate that produced it. **No certificate → status `UNCALIBRATED` → everything to
review, and the output says so.** The engine cannot be configured into claiming a guarantee it has not
earned; the only way to get a certificate is to run calibration on labelled data.

---

## 4. Confidence signals

Fused by a **low-capacity** model (logistic regression, ~5–8 features). Deliberate: high-capacity fusion
measurably breaks certification through score-refit leakage **[V:** coverage 0.416 at risk 0.127, 95% of
splits violating**]**, and low capacity is also what makes per-field-type conditioning pay when it is needed.

| # | Signal | Source | Orthogonal to model? |
|---|---|---|---|
| 1 | anchor match kind | page text | ✅ fully |
| 2 | anchor span quality (uniqueness, margin) | page text | ✅ fully |
| 3 | hunter/mapper agreement pattern | two model calls | ⚠️ partly |
| 4 | validation outcome (**capped**) | rules | ✅ fully |
| 5 | spatial coherence with related fields | page geometry | ✅ fully |
| 6 | page/render quality (dpi, text-layer presence, skew) | ingest | ✅ fully |
| 7 | field prior (historic per-field difficulty) | calibration set | ✅ fully |

Five of seven are computable **without any model call**. That is the point: an ensemble of one model's
opinions cannot catch that model's systematic errors.

**Continuity requirement.** Discrete signals dominate the fusion and tie-mass collapses the threshold grid
**[V]**. Every signal contributes a continuous component (match margin, not just match/no-match), and
`distinct_score_values` is asserted in CI.

---

## 5. Calibration — the guarantee

Implements the validity ladder, reporting Tier 1 and Tier 3 side by side.

**Non-negotiable protocol** (each clause maps to a documented failure mode **[V]**):
1. **Split by document, never by field.** Fields cluster; design effect 1.84–2.45.
2. **Disjoint halves**: score fitted on one, threshold on the other. Always — the leak hides at low capacity
   and appears when capacity grows.
3. **Cluster correction**: `n_eff = n / design_effect`, measured on the calibration set, not assumed.
4. **Tie-mass guard**: refuse to certify below a minimum distinct-score count.
5. **Pooled first**; per-field-type conditioning only if pooled fails to certify at α.

Output tiers:
- **Tier 1 (practical)** — split add-one conformal, `E[selective risk] ≤ α`.
- **Tier 3 (rigorous)** — Mondrian Learn-then-Test with exact binomial tails + Holm step-down,
  `P(risk > α) ≤ δ`, cluster-corrected.

Both published. The gap between them **is** the honesty of the claim.

**Status as shipped (2026-09-02):** no Tier-3 certificate has ever issued. Every committed
certificate is `tier1_practical`, obtained through the explicit `--allow-tier1` fallback, and
every report shows Tier 3 as `n/a` beside it. The reason is multiplicity across candidate
thresholds as much as sample size; the fix (a pre-registered single-threshold Learn-then-Test)
is specified in D-29. For what happened next see D-31 and D-34 in `docs/DECISIONS.md`.

---

## 6. Backends

```python
class Backend(Protocol):
    def extract(self, blocks: list[ContentBlock], *, schema: dict,
                system: str, model: str) -> BackendResult: ...
```

**`claude_cli`** — subscription, no API key. Rules learned from probes **[V]**:
- content blocks via `--input-format stream-json` (only way to send images/PDFs)
- `--tools ""` and `--system-prompt` (replace, not append) — a completion backend, not an agent
- **parse `assistant` content blocks; never read `result`** (the multi-block trap)
- `--json-schema` for schema-enforced output, read from `structured_output`
- sum **all four** usage fields for cost; `input_tokens + output_tokens` under-reports ~200×
- no temperature/seed → `sampling_control: none` in provenance; reproducibility via cache only

**`anthropic_sdk`** — client key. Adds prompt caching, Batch API (50%), Files API, strict tool use.

Both sit behind a **content-addressed transcript cache** keyed by
`sha256(model, system, schema, blocks, backend)` — the only reproducibility mechanism we honestly have.

---

## 7. Cost control

1. **Native-text fast-path** — text layer present, both reads agree, all anchors `exact`, validation clean →
   skip escalation entirely.
2. **Model tiering** — Hunter on the stronger model, Mapper on the cheaper one.
3. **Prompt caching** — stable prefix (system + schema + few-shot), volatile document last.
4. **Batch API** on the SDK backend.
5. **Cache** — a re-run of an unchanged corpus costs nothing.

Cost/1,000 documents is **measured and published**, never projected.

---

## 8. Data, privacy, audit

- **Local-only by default.** Document bytes never enter logs; only hashes.
- **Audit record** per extraction: input hash, schema/prompt/model/normalisation versions, per-field value +
  score + provenance + decision + certificate id. Append-only.
- **Purge path**: delete a document and all derived rows by id.
- **Redaction**: field-level PII flags; redacted export mode.
- **Corrections keyed by `(document_id, field_path)`** so they survive re-extraction (`superseded`).

---

## 9. Layout

`src/ledger/{ingest,schema,backends,backends_sdk,extract,anchor,normalise,validate,confidence,
calibrate,tables,review,report,metrics,corpus,bench,ocr,output,shadow_audit}` + `engine.py`
(the orchestrator), `cli.py` and `api.py`.

Tests mirror the tree. `configs/` holds schema definitions; `certs/` holds the committed
calibration certificates the service loads; `reports/` holds every committed measurement.
Corpus manifests hold hashes only — never documents, which are not committed.

---

## 10. Deliberately excluded

| Rejected | Why |
|---|---|
| Fine-tuned LayoutLM/Donut | Loses the config-driven design; needs GPU training per document type |
| Paid OCR (Textract, Azure DI) | Violates zero-cost; it is what we undercut |
| Tesseract in the main path | Fails the hard tail that is our differentiator; kept **only** as the head-to-head baseline |
| n-sample self-consistency | Correlated errors **[V]** |
| Model-emitted citations as provenance | Returned empty **[V]**; hallucinable in principle |
| High-capacity confidence fusion | Breaks certification **[V]** |
| A web review UI (v1) | The queue + API is the product; a UI is presentation. Revisit after the number exists |
