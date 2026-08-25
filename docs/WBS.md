# WBS — Ledger

Every phase exits on a **number produced by running code**. No phase exits on a document.
(Guard against the documented failure of rich docs + thin artifact — `BRAINSTORM.md` §D8.)

Sequencing note: **base accuracy before calibration.** Certified coverage rises steeply with base accuracy,
so calibrating a weak extractor produces an honest-but-weak number and creates pressure to loosen the
guarantee. P1–P3 raise accuracy; P4 certifies it.

---

## P0 — Harness first ✅ *exit: the benchmark runs and reports on a corpus, with no engine behind it*

- [x] Repo, gitflow, gitignore
- [x] Backend capability probes, reproducible (`scripts/probe_backend.py`)
- [x] RESEARCH / BRAINSTORM / ARCHITECTURE / ACCURACY_SPEC
- [ ] Package skeleton, `pyproject.toml`, lint + typecheck + pytest wired
- [ ] `ledger.schema` — field defs → Pydantic + JSON Schema
- [ ] Normalisation implementing ACCURACY_SPEC §2, `spec_hash` emitted
- [ ] Corpus loader with **leakage-proof splits** (§3) + hash-derived assignment
- [ ] Metrics: exact match, P/R, false-invention, coverage@risk, doc STP
- [ ] `make bench` runs end-to-end on a stub extractor and prints a report

**Exit:** a report file exists, with a real (terrible) number from a stub. The instrument works before the
thing it measures exists.

---

## P1 — Native-text core *exit: field exact match ≥ 70% on clean invoices (K1)*

- [ ] `ledger.ingest` — hash, page inventory, `pdfplumber` text + token boxes, `pdftoppm` raster
- [ ] `ledger.backends.claude_cli` — content blocks, `--json-schema`, **content-block parsing not `result`**,
      four-field cost accounting, transcript cache
- [ ] `ledger.extract` Hunter
- [ ] `ledger.anchor` — deterministic value→span, `match_kind`, normalised matching
- [ ] Fast-path: text layer + exact anchors + clean validation → no escalation
- [ ] First real accuracy number on CORD test

**Exit:** committed report; K1 evaluated.

---

## P2 — Hard inputs *exit: measured accuracy on scanned/photo/handwritten; Tesseract head-to-head (K5)*

- [ ] Rasterisation quality: dpi selection, deskew, contrast normalisation
- [ ] `hard/` corpus built and owned (photographed, skewed, low-res, handwritten)
- [ ] Tesseract baseline runner (needs `sudo apt install tesseract-ocr` — owner)
- [ ] Head-to-head report, published either way

---

## P3 — Structure *exit: line-item accuracy measured as its own field class*

- [ ] Table / line-item extraction with row-level anchoring
- [ ] Per-row arithmetic validation (qty × unit = line total)
- [ ] Multi-page and multi-doc-per-page segmentation
- [ ] Page-level provenance surfaced in output

---

## P4 — The guarantee *exit: a valid certificate at α=0.05, δ=0.05, with observed risk ≤ α on test (K3)*

- [ ] `ledger.extract` Mapper + reconciliation patterns
- [ ] `ledger.validate` rules engine (rules as data, contribution capped)
- [ ] `ledger.confidence` — 7 signals, continuous, low-capacity logistic fusion
- [ ] `ledger.calibrate` — doc-split, disjoint halves, cluster correction, tie-mass guard, Tier 1 + Tier 3
- [ ] `CalibrationCertificate` + `UNCALIBRATED` state + drift de-certification
- [ ] Coverage@risk, doc STP, calibration curve, validated-but-wrong rate in the report
- [ ] **Q2 answered empirically:** minimum labelled documents to certify, by subsampling `cal`

**Exit:** K2, K3, K4, K6 all evaluated on committed reports.

---

## P5 — Product *exit: an independent adversary fails to break the number*

- [ ] `ledger.review` — SQLite queue, corrections by `(document_id, field_path)`, audit record, purge
- [ ] Learn-from-corrections → few-shot pool (train split only)
- [ ] Output writers: JSON / CSV / Parquet + report
- [ ] CLI + optional FastAPI endpoint
- [ ] Docker, Makefile, CI: lint, types, tests, **benchmark regression gate**
- [ ] PII: local-only default, redaction, retention/purge documented
- [ ] **Adversarial kill attempt** (independent agents): hunt confident-wrong, prove the number inflated,
      make validation pass on a wrong extraction. Findings fixed and logged.
- [ ] README, demo, schema-authoring guide, PRODUCT.md (portfolio tile + 3 Catalog tiers ≥ $1,000)

---

## Owner actions

- `sudo apt install tesseract-ocr` — blocks only the P2 head-to-head.
