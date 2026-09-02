# PRODUCT — Ledger

Upwork deliverables: an honest portfolio tile and a Project-Catalog listing.

**Claim discipline.** Every number below must trace to a committed report in `reports/`.
Where a number is not yet measured, this file says so rather than estimating. The engine
exists to stop people quoting unearned confidence; quoting unearned confidence about the
engine would be the one unforgivable inconsistency.

---

## Portfolio tile

### Title
**Ledger — document extraction that tells you which answers to trust**

### One-liner
A config-driven engine that turns invoices, receipts and forms into validated structured data
— with per-field provenance, a certified error bound on everything it auto-accepts, and a
review queue for everything else.

### The tile body

Most document-AI tools give you a number and a confidence score you cannot check. Ledger is
built around a different question: *which of these extractions can you post without a human
looking at them, and what is the actual error rate among those?*

- **Certified selective acceptance.** Of the fields Ledger auto-accepts, at most α are wrong —
  established by a distribution-free conformal procedure on held-out data, not asserted.
  Where it cannot certify, it says `UNCALIBRATED` and auto-accepts nothing.
- **Provenance that cannot be hallucinated.** Every value is located in the page's own text,
  by us, with page and bounding box. A value that appears nowhere on the page is flagged as
  invention with zero model calls.
- **Two structurally different readings** of every document, whose failure modes point in
  opposite directions — not the same model sampled twice, which shares its own blind spots.
- **Any document type by configuration.** A new job is a schema and a few labelled samples,
  not new code.
- **No paid OCR anywhere in the pipeline.** Cost per 1,000 documents is measured and published,
  not projected.

Built against the 2026 literature on selective risk control, with the three documented ways
these guarantees silently break — within-document clustering, score-refit leakage, and
score-distribution collapse — designed against from the first commit.

### Evidence to attach
- `reports/HEAD_TO_HEAD_CORD.md` — vs free OCR on a public corpus: **97.3% vs 67.0%** exact
  match on the identical field set, both sides on the same splits and the same frozen
  normalisation spec. Invention is **1.4% vs 1.9%** — a narrow gap, stated as narrow. The
  invention gap that matters is on degraded photographs (`reports/HEAD_TO_HEAD.md`):
  **0.0% vs 35.9%**
- `reports/` — accuracy reports with normalisation-spec and split-manifest hashes
- `docs/RESEARCH.md` — landscape and the reproducible capability probes
- `docs/ACCURACY_SPEC.md` — measurement spec, frozen *before* the first measurement
- GitHub Actions: lint, strict types, 400+ tests, and a measuring-instrument-integrity job

### Skills
Python · Document AI / IDP · Vision LLMs · Conformal prediction · Pydantic · OCR ·
Data pipelines · pytest · GitHub Actions · Docker

---

## Project Catalog listing

### Title
**I will build a document data extraction pipeline with a certified accuracy guarantee**

### Description

Send me your documents and the fields you need. You get a working extraction pipeline, an
accuracy report measured on *your* documents, and a clear split between what can be automated
and what still needs a human — with a number attached to that split, not a promise.

What makes this different from a generic "AI extraction" build:

**You get a measured error rate, not a marketing one.** I calibrate on a held-out slice of
your own documents and produce a certificate: *of the fields auto-accepted, at most X% are
wrong*. If your documents will not support that guarantee, the pipeline tells you and routes
everything to review rather than pretending.

**Every value is traceable.** Page number and position for each field, computed independently
of the model, so a reviewer sees exactly where a number came from and an auditor can
reconstruct any decision months later.

**It knows when it does not know.** Values that appear nowhere on the page, disagreements
between the two independent reads, failed validation checks — all routed to review instead of
silently entering your data.

**No per-page OCR fees.** The pipeline runs on your own API key with no paid OCR service in
the path. Cost per 1,000 documents is measured and reported.

---

### Tier 1 — Pilot · **$1,200**

*One document type, prove it works on your data.*

- Schema design for one document type (up to 12 fields)
- Extraction pipeline: ingest → extract → validate → confidence → structured output
- Accuracy report on a held-out slice of **your** documents: field-level exact match,
  per-field precision/recall, false-invention rate
- JSON + CSV output, CLI, documentation
- **Delivery: 5 business days**

**Acceptance test:** the accuracy report runs on your held-out documents and reproduces on
your machine. Objective, checkable, agreed before work starts.

*Requires: 30+ representative documents, 20 with correct values labelled.*

---

### Tier 2 — Certified pipeline · **$3,000**

*Everything in Pilot, plus the guarantee and the review loop.*

- Everything in Tier 1
- **Calibration certificate**: certified error bound α on auto-accepted fields, at your chosen
  risk level, with coverage and document straight-through rate both reported. Two tiers: a
  finite-sample PAC bound (P(risk>α)≤δ) is attempted first and issues when your calibration set
  supports it; otherwise a labelled expectation bound with the reason recorded. The certificate is
  bound by hash to the scoring model, schema and normalisation spec it was earned under, and the
  engine refuses it under any other
- Two-pass extraction (Hunter + Mapper) with cross-check
- Deterministic provenance: page and position per field
- Human-review queue with corrections captured and fed back as few-shot examples
- Validation rules engine tailored to your documents
- Cost-per-1,000-documents measurement, and a native-text fast path to reduce it
- Docker image, Makefile, full test suite
- **Delivery: 12 business days**

**Acceptance test:** certificate issued at the agreed α with observed selective risk at or
below it on held-out data. If your corpus cannot support the agreed α, I report the achievable
level and we agree it before delivery — I do not weaken the guarantee to hit a number.

*Requires: 200+ representative documents, with correct values labelled. This is a measured figure, not a round number — see `reports/calibration_size_study.json`.*

---

### Tier 3 — Production service · **$6,500**

*Everything in Certified, deployed and operable.*

- Everything in Tier 2
- **Up to 3 document types**
- FastAPI service with async batch processing
- CI/CD with an accuracy-regression gate: a merge that lowers a published number fails the build
- Monitoring: de-certification when your incoming documents stop resembling the calibration
  set. *Shipped today:* (1) a categorical evidence-mix gate — a document whose page-evidence
  type was not in the calibration set is refused; (2) a **score-distribution drift monitor**
  (`ledger drift`, PSI/KS on the fused score against the calibration reference that is
  published beside every certificate) with pre-registered thresholds, exiting non-zero when
  the certificate must not be applied to a batch. *Built in the engagement:* wiring that
  verdict into the running service so a shifted batch is auto-routed to review.
- PII handling: retention and purge (shipped — append-only audit trail and a proof-returning
  delete path) and **field-level redaction on exports** (shipped — the `pii` flag hides a
  field's value in CLI/JSON/CSV output via `--redact-pii`). A **redacted API-response mode**
  and a **local-only/BYO-cloud deployment mode** are built as part of the engagement — stated
  plainly rather than implied, because a control represented as already-in-place to a
  regulated buyer had better be in place.
- Handover: schema-authoring guide and a runbook so your team adds document types without me
- 30 days of support
- **Delivery: 25 business days**

**Acceptance test:** all of Tier 2, plus the deployed service processes a live batch and the
regression gate demonstrably fails a deliberately degraded build.

*Requires: 200+ labelled documents per document type; deployment target access.*

---

### Scope guards (stated in the listing, not discovered later)

- **Labelled data is a hard requirement, not a nice-to-have.** Certification is a statistical
  procedure; without labelled held-out documents there is nothing to calibrate against and the
  pipeline will correctly refuse to auto-accept anything. Tiers 2 and 3 cannot be delivered
  without it, and I would rather say that in the listing than in week three.
- **Line items are delivered, measured, and certified *separately* — and on CORD they do not
  certify.** Measured on CORD: **94.9% of cells** correct, **84.2% of rows** entirely correct,
  inventing on 5.5% of absent cells against 1.4% for scalar fields.

  They carry their own certificate rather than sharing the scalar one, because the two are
  different populations: one pooled threshold would be too lax for scalars and too strict for
  rows, and the resulting coverage figure would mean nothing for either. That certificate is
  calibrated at **row** granularity — a row is correct only when every cell in it is correct —
  because every cell in a row shares that row's confidence, so a per-cell bound would claim an
  effective sample larger than the data by a factor of the column count.

  On CORD the answer is currently **no certificate**: the best available threshold accepts 57
  rows of which 4 are wrong, against a required binomial tail of 0.0125. The dominant error is
  the item description (F1 0.865) — truncated names, dropped item codes. So line items are
  delivered as **reviewed output**, never as straight-through, and a schema that marks a table
  required cannot post a document unattended. What changed is that this is now a *measured*
  refusal with a stated reason, rather than a structural impossibility.
- **Handwriting**: supported, but accuracy is materially lower and is measured separately.
  Discussed before the tier is agreed.
- **Line items / tables**: quoted separately — row-level extraction is a different accuracy
  problem from scalar fields and is scored as its own class.
- **You must be authorised to share the documents.** No scraping, no third-party personal data
  without a lawful basis.
- **Client data is processed locally and never used to train anything.**

### Requirements from you before day one
1. 30 (Tier 1) or 200+ (Tiers 2–3) representative documents. The 200 is measured: at 30 calibration documents only 47% of random draws certify at α=0.05.
2. Correct values for a subset, in any tabular format.
3. The field list, and which fields must be right for a document to be posted unattended.
4. Your target error rate (default 5%) and an API key for the model provider.

---

## What this listing deliberately does not say

- No "99% accurate" claim. Accuracy depends on the document set, and any number quoted before
  seeing a client's documents is a guess wearing a percentage sign.
- No straight-through-processing percentage. The incumbents market 90–95% with no statistical
  guarantee behind it; a certified bound is a stronger and checkable claim, and mixing the two
  vocabularies would invite the comparison on their terms.
- No claim of determinism. The pipeline is reproducible via a transcript cache, which is not
  the same thing and is described as what it is.
