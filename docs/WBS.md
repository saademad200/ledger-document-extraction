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
- [ ] First real accuracy number **on CORD** — NOT DONE. The measured numbers are on a
      self-generated corpus; CORD is the corpus with a comparable published baseline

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

## P3 — Structure *exit: line-item accuracy measured as its own field class*

- [ ] Table / line-item extraction with row-level anchoring
- [ ] Per-row arithmetic validation (qty × unit = line total)
- [ ] Multi-page and multi-doc-per-page segmentation
- [ ] Page-level provenance surfaced in output

---

## P4 — The guarantee ✅ DONE (Tier 1; Tier 3 needs more calibration data) *exit: a valid certificate at α=0.05, δ=0.05, with observed risk ≤ α on test (K3)*

- [x] `ledger.extract` Mapper + reconciliation patterns
- [x] `ledger.validate` rules engine (rules as data, contribution capped)
- [x] `ledger.confidence` — 7 signals, continuous, low-capacity logistic fusion
- [x] `ledger.calibrate` — doc-split, disjoint halves, cluster correction, tie-mass guard, Tier 1 + Tier 3
- [x] `CalibrationCertificate` + `UNCALIBRATED` state + drift de-certification
- [x] Coverage@risk, doc STP, calibration curve, validated-but-wrong rate in the report
- [ ] **Q2 answered empirically:** minimum labelled documents to certify, by subsampling `cal`

**Exit:** K2, K3, K4, K6 all evaluated on committed reports.

---

## P5 — Product — mostly done *exit: an independent adversary fails to break the number*

- [x] `ledger.review` — SQLite queue, corrections by `(document_id, field_path)`, audit record, purge
- [x] Learn-from-corrections → few-shot pool (train split only)
- [x] Output writers: JSON / CSV / Parquet + report
- [x] CLI (`extract` / `bench` / `validate-schema` / `corpus-info`)
- [ ] FastAPI endpoint — not built
- [x] Docker, Makefile, CI: lint, types, tests, **benchmark regression gate**
- [x] PII: local-only default, redaction, retention/purge documented
- [x] **Adversarial kill attempt** (independent agents): hunt confident-wrong, prove the number inflated,
      make validation pass on a wrong extraction. Findings fixed and logged.
- [x] README, schema-authoring guide, PRODUCT.md (portfolio tile + 3 Catalog tiers ≥ $1,000)

---

## Still open

- **P3 (tables / line items)** — not started. Scalar fields only.
- **CORD run** — the headline claim waits on it; it is the corpus with a directly
  comparable published baseline (claude-sonnet-5 at 49.0%).
- **CLI + FastAPI**: CLI shipped; the HTTP service is not built.
- **Q2 (minimum labelled documents to certify)** — partially answered: the engine now
  computes and reports it per run (`certification_diagnostic`), e.g. "about 118 accepted
  fields". A systematic subsampling study is still open.

## Owner actions

- **None blocking.** `sudo apt install tesseract-ocr` is optional and superseded — the
  head-to-head runs against RapidOCR, which needs no root and is a stronger baseline.
