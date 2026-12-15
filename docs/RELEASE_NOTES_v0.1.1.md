# Ledger v0.1.1

**Document extraction that tells you which answers to trust.**

The first tagged release. Version 0.1.0 was never tagged or released; this release contains
everything its notes described (`docs/RELEASE_NOTES_v0.1.md`) and the changes listed under
"New since the 0.1.0 notes". Ledger extracts structured data from invoices, receipts and forms
with a vision LLM, locates every value on the page, and auto-accepts a field only under a
calibration certificate that bounds the error rate among accepted fields. Everything else goes
to a review queue with the reason attached.

## What is in this release

- **Extraction engine.** Two structurally different readings of each document (field-guided
  and document-guided), deterministic anchoring of every value to a page and bounding box,
  declarative validation rules, and a fused confidence score.
- **Calibration certificates.** A threshold is issued only when the health gates pass, and
  the engine refuses to auto-accept anything without one. Two tiers: a finite-sample PAC
  bound (attempted first) and an expected-risk bound (explicit opt-in, labelled as such).
  Scalar fields and line-item rows are certified separately.
- **Config-driven schemas.** A new document type is a JSON schema plus labelled samples, with
  no engine code. Two schemas ship: `configs/invoice.json` and `configs/cord_receipt.json`.
- **CLI.** `ledger extract`, `ledger bench`, `ledger validate-schema`, `ledger corpus-info`,
  `ledger drift`. Exit codes are part of the contract.
- **Optional HTTP service** (`[api]` extra) with API-key auth, admission control, security
  headers and a value-free audit log.
- **Shadow Audit.** A label-free, model-call-free check of values another tool already
  posted, against the document's own text.
- **Two backends.** `claude_cli` runs on a Claude subscription with no API key;
  `anthropic_sdk` runs on your own key with prompt caching and the Batch API.
- **Free OCR for anchoring** (`[ocr]` extra, RapidOCR). No paid OCR service anywhere.
- **Benchmark harness.** Leakage-guarded splits, a frozen normalisation spec, pre-registered
  kill criteria, and a CI gate that fails when a published number regresses.

## New since the 0.1.0 notes

- **A certificate is valid only for the exact configuration it names.** 0.1.0 checked a
  certificate against the schema version, the normalisation spec and the scoring model's
  weights, and nothing else: a cached `claude-sonnet-5` transcript relabelled as another model
  id auto-accepted 21 of 35 fields. A certificate now records the backend, the requested hunter
  and mapper models, a hash of everything Ledger sends to the model apart from the document,
  and the switches that move scores. The engine refuses it on any difference and names the
  differing keys. Each result records the model the backend reported serving each call, and a
  call served by another model takes its document out of the certificate.
- **Both published certificates were re-issued with the same numbers**, by replaying the
  headline runs from the transcript cache with model calls blocked: `invoice.v1` is now
  `d664766642dfacab` and `cord_receipt.v2` is now `d971d2778216da3b`. The old files and a
  before-and-after table are in `certs/superseded/`.
- **CI repaired.** No CI run had passed before; three gates failed for reasons other than a
  regression. The jobs that run the code now install from `uv.lock`, and the accuracy gate
  names the report it compares.
- **Security upgrades:** pillow 13.0.0 and pypdf 6.21.4 clear the 68 advisories pip-audit
  reported against `requirements.lock`.

The full account is in `CHANGELOG.md`.

## Measured

On held-out test documents, against a free OCR + rules baseline scored on the same documents:

| | Free OCR + rules | Ledger |
|---|---|---|
| CORD-v2 receipts, scalar fields (87 documents, third-party): field exact match | 67.0% | 97.3% |
| CORD-v2 receipts, scalar fields: false-invention rate (214 absent fields) | 1.9% | 1.4% |
| Degraded invoice images (64 documents, synthetic): field exact match | 49.1% | 98.7% |
| Degraded invoice images: false-invention rate (39 absent fields) | 35.9% | 0.0% |

Source files: `reports/HEAD_TO_HEAD.md` and `reports/HEAD_TO_HEAD_CORD.md`. The full account,
including coverage at a fixed risk budget, is in `docs/RESULTS.md`.

## Known limitations

These are stated in the documentation and repeated here so nobody finds them later.

- **Every committed certificate is Tier 1** (expected risk). The finite-sample PAC tier is
  implemented and attempted first, and it declined on both corpora at the committed
  calibration sizes.
- **Line items on CORD are not certified**, so no line-item row auto-accepts there. A
  release-blocking kill criterion (K8, false invention above 5% in any field class) is
  tripped on that class. Scalar fields have their own certificate and are not affected.
- **No determinism.** The subscription backend exposes no temperature or seed.
  Reproducibility comes from a content-addressed transcript cache.
- **Not measured:** handwriting, and multiple documents on one page.
- **The degraded-image corpus is synthetic** (generated by this repository, then rotated,
  blurred and compressed). CORD-v2 is the third-party corpus.
- **The re-issued certificates bind the requested model id only.** Their transcripts were
  cached before Ledger recorded which model served each call, so they cannot pin the served
  model, and each says so in its flags. On the Claude CLI the reported name is the canonical
  one (`claude-sonnet-5`), not a dated snapshot, so a change behind that name is left to drift
  monitoring (`ledger drift`).
- **The Claude CLI adds context of its own to each call**, and the certificate binding does not
  cover it. Measured with Claude Code 2.1.347: the account email, the date and environment
  details on every call, plus the user's `~/.claude/CLAUDE.md`, settings notices and the
  Claude Code memory index for the working folder when one exists. The published calibration
  calls were recorded before that memory folder held any file and while `~/.claude/CLAUDE.md`
  was empty. The cache does not record what else that CLI version added.
- Accuracy depends on the document set. None of these numbers is a prediction for yours.

## Install

```bash
git clone https://github.com/saademad200/ledger-document-extraction.git
cd ledger-document-extraction
pip install -e ".[ocr]"
```

Requires Python 3.11+ and `poppler-utils`.

## Licence

MIT. Corpora carry their own licences; CORD-v2 is CC BY-SA 4.0 and is not redistributed here.
