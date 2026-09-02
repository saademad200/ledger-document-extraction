# WBS — Ledger

Every phase exits on a **number produced by running code**. No phase exits on a document.
(Guard against the documented failure of rich docs + thin artifact — `BRAINSTORM.md` §D8.)

Sequencing note: **base accuracy before calibration.** Certified coverage rises steeply with base accuracy,
so calibrating a weak extractor produces an honest-but-weak number and creates pressure to loosen the
guarantee. P1–P3 raise accuracy; P4 certifies it.

---

## P0 — Harness first ✅ DONE *exit: the benchmark runs and reports on a corpus, with no engine behind it*

- [x] Repo, gitflow, gitignore
- [x] Backend capability probes, reproducible (`scripts/probe_backend.py`)
- [x] RESEARCH / BRAINSTORM / ARCHITECTURE / ACCURACY_SPEC
- [x] Package skeleton, `pyproject.toml`, lint + typecheck + pytest wired
- [x] `ledger.schema` — field defs → Pydantic + JSON Schema
- [x] Normalisation implementing ACCURACY_SPEC §2, `spec_hash` emitted
- [x] Corpus loader with **leakage-proof splits** (§3) + hash-derived assignment
- [x] Metrics: exact match, P/R, false-invention, coverage@risk, doc STP
- [x] `make bench` runs end-to-end on a stub extractor and prints a report

**Exit:** a report file exists, with a real (terrible) number from a stub. The instrument works before the
thing it measures exists.

---

## P1 — Native-text core ✅ DONE *exit: field exact match ≥ 70% on clean invoices (K1)*

- [x] `ledger.ingest` — hash, page inventory, `pdfplumber` text + token boxes, `pdftoppm` raster
- [x] `ledger.backends.claude_cli` — content blocks, `--json-schema`, **content-block parsing not `result`**,
      four-field cost accounting, transcript cache
- [x] `ledger.extract` Hunter
- [x] `ledger.anchor` — deterministic value→span, `match_kind`, normalised matching
- [x] Fast-path: text layer + exact anchors + clean validation → no escalation
- [x] First real accuracy number **on CORD** — 200-document corpus built from CORD-v2
      (test + validation; the train split is not served by HuggingFace). Reported
      UNCERTIFIED: 17 calibration documents against a measured requirement of ~40

**Exit:** committed report; K1 evaluated.

---

## P2 — Hard inputs ✅ DONE *exit: measured accuracy on photographs; free-OCR head-to-head (K5)*

> Handwriting is **not** covered: the hard corpus is degraded printed text (rotation, blur,
> low dpi, JPEG artefacts), not handwritten pages. The handwriting claim is unmeasured.

- [x] Rasterisation: dpi selection and rendering (deskew/contrast normalisation NOT
      implemented — the model handles the degradation directly)
- [x] `hard/` corpus built and owned (photographed, skewed, low-res, JPEG-compressed)
- [x] Free-OCR baseline runner — RapidOCR rather than Tesseract: pip-only (no root) and a
      stronger baseline on degraded images, so beating it means more
- [x] Head-to-head report, published either way

---

## P3 — Structure — line items measured; BETA, outside the certified claim

- [x] Table / line-item extraction with key-based row matching and row-level anchoring
- [x] Line-item accuracy measured as its own field class (never averaged with scalars)
- [x] Invented / missed rows counted; row-count cross-check between the two readings
- [x] Row over-generation fixed by schema description: **12.0% → 0.0% of documents** on a
      50-document train slice (`reports/rowexp_v1_baseline.json` vs
      `reports/rowexp_v2_modifier_rule.json`)
- [ ] Per-row arithmetic validation (qty × unit = line total)
- [ ] Multi-page and multi-doc-per-page segmentation
- [x] Page-level provenance surfaced in output

**Scope:** line items are BETA and excluded from the certified claim and from the
calibration set — every cell in a table shares one per-document confidence, which is not a
calibratable score.

---

## P4 — The guarantee ✅ DONE (Tier 1; Tier 3 needs more calibration data) *exit: a valid certificate at α=0.05, δ=0.05, with observed risk ≤ α on test (K3)*

- [x] `ledger.extract` Mapper + reconciliation patterns
- [x] `ledger.validate` rules engine (rules as data, contribution capped)
- [x] `ledger.confidence` — 7 signals, continuous, low-capacity logistic fusion
- [x] `ledger.calibrate` — doc-split, disjoint halves, cluster correction, tie-mass guard, Tier 1 + Tier 3
- [x] `CalibrationCertificate` + `UNCALIBRATED` state + drift de-certification
- [x] Coverage@risk, doc STP, calibration curve, validated-but-wrong rate in the report
- [x] **Q2 answered empirically:** ~40 calibration documents certify reliably at α=0.05
      (~200 labelled overall). `reports/calibration_size_study.json`. This corrected a
      ~150 figure that had been read off the gate constants rather than measured.

**Exit:** K2, K3, K4, K6 all evaluated on committed reports.

---

## P5 — Product — mostly done *exit: an independent adversary fails to break the number*

- [x] `ledger.review` — SQLite queue, corrections by `(document_id, field_path)`, audit record, purge
- [x] Learn-from-corrections → few-shot pool (train split only)
- [x] Output writers: JSON / CSV / Parquet + report
- [x] CLI (`extract` / `bench` / `validate-schema` / `corpus-info`)
- [x] FastAPI endpoint (`ledger.api`, optional `[api]` extra)
- [x] Docker, Makefile, CI: lint, types, tests, **benchmark regression gate**
- [x] PII: local-only default, redaction, retention/purge documented
- [x] **Adversarial kill attempt** (independent agents): hunt confident-wrong, prove the number inflated,
      make validation pass on a wrong extraction. Findings fixed and logged.
- [x] README, schema-authoring guide, PRODUCT.md (portfolio tile + 3 Catalog tiers ≥ $1,000)

---

## Still open

- **CORD line items do not certify** (D-27). Scalars do, at Tier 1, since the corpus grew
  200 → 399 (calibration split 36 → 71) via the resumable parquet shards. The row certificate
  fails at 4 wrong of 57 accepted against a required tail of 0.0125, and K8 is tripped at 5.5%.
- **No Tier-3 (PAC) certificate has issued** (D-29). The pre-registered single-threshold
  Learn-then-Test that would make one reachable is specified in `docs/ELEVATION_PLAN.md` §5
  and not built.
- **Adversarial audits:** the second audit ran against tables, the HTTP API and the currency
  handling (README, D-22), and a third review covered the auth and Shadow Audit code (F1–F6,
  fixed). Open: a re-audit after per-row certification and after the LTT change lands.
- **Multi-doc-per-page segmentation** — not built. (Per-row arithmetic validation is built:
  the `product` row rule and `row_rules`.)
- **Handwriting** — unmeasured. The hard corpus is degraded printed text, not handwriting.
- **`main` holds only the initial commit.** Default branch is `develop` deliberately: under
  gitflow `main` means released, and merging it to look finished would be cosmetic. It gets a
  merge when there is a release to make.

## Status of the pre-registered kill criteria

Measured under normalisation spec `75fa10e0ebd5e84c`. CORD: 87-document test split from a
399-document corpus. hard-photos: 64-document test split.

| | Criterion | CORD | hard-photos |
|---|---|---|---|
| K1 | exact match < 70% | clear (95.7%) | clear (98.7%) |
| K2 | certified coverage < 0.30 | clear (99.6%) | clear (99.8%) |
| K3 | observed risk > α | clear (0.0250 ≤ 0.05) | clear (0.0112 ≤ 0.05) |
| K4 | invention > 5% *(pooled)* | clear (3.4%) | clear (0.0%) |
| **K8** | invention > 5% in **any** class | **TRIPPED — line items 5.5%** (11 of 199) | clear (0.0%) |
| K6 | validated-but-wrong > 10% | clear (2.1%) | clear (0.8%) |
| K5 | loses to free OCR | clear — 97.3% vs 67.0% | clear — 98.7% vs 49.1% |
| K7 | cost vs paid OCR | $49.31 / $22.05 per 1,000 | |

**K8 is tripped and the disposition is written down** in `docs/ACCURACY_SPEC.md`: the tripped
class carries no certificate, so nothing in it can auto-accept. It blocks straight-through of
line items, which the missing certificate already blocks by a separate mechanism, and does not
block the scalar claim. K4 was left exactly as pre-registered; K8 is a strictly harder test
added alongside it, not a narrowing of it.

## Owner actions

- **None blocking.** `sudo apt install tesseract-ocr` is optional and superseded — the
  head-to-head runs against RapidOCR, which needs no root and is a stronger baseline.
