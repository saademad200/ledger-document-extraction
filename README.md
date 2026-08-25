# Ledger

**Document extraction that tells you which answers to trust.**

Turns invoices, receipts and forms into validated structured data — with per-field provenance,
a certified error bound on everything it auto-accepts, and a review queue for everything else.

```bash
ledger extract invoice.pdf --schema configs/invoice.json --certificate cert.json
```

```
  ✓ invoice_number         INV-2026-0871                     0.986  p1  exact
  ✓ invoice_date           14/03/2026                        0.987  p1  exact
  ✓ supplier_name          ACME SUPPLIES LTD                 0.986  p1  exact
  ✓ total_amount           €17.041,61                        0.976  p1  exact
  ? purchase_order_number  —                                 0.935  p1  null_corroborated
      └ score 0.935 below certified threshold 0.951

  straight-through: True   review queue: 1/7   cost: $0.0182   two-pass
```

---

## The problem this solves

The obvious version of this product — point a vision model at an invoice, get JSON — can be
built in an afternoon. It will also be **wrong about half the time**, and it will not know it.
A 2026 evaluation puts claude-sonnet-5 at **49.0% field-level exact match on CORD**
([arXiv 2608.14639](https://arxiv.org/html/2608.14639)).

Worse, a 95%-accurate extractor with no usable confidence signal saves you **nothing**: you
still have to check every field, because you cannot tell which 5% are wrong.

So Ledger is not built to be the most accurate extractor. It is built to answer the question
a buyer actually has:

> *Which of these extractions can I post without a human looking at them, and what is the real
> error rate among those?*

---

## How it answers that

```
                      ┌──────────────────────────────────────────────┐
  document ──────────▶│ INGEST   text layer, token boxes, or OCR     │
                      └───────────────────┬──────────────────────────┘
                      ┌───────────────────▼──────────────────────────┐
                      │ EXTRACT  two structurally asymmetric reads   │
                      │   HUNTER field-guided → invents on absence   │
                      │   MAPPER doc-guided   → misses non-salient   │
                      └───────────────────┬──────────────────────────┘
        ┌─────────────────────────────────┼─────────────────────────────────┐
        ▼                                 ▼                                 ▼
  ANCHOR (deterministic)         RECONCILE (asymmetry)          VALIDATE (capped)
  is this value actually         hunter vs mapper               type / format /
  on the page? page + bbox       disagreement patterns          cross-field sums
        └─────────────────────────────────┼─────────────────────────────────┘
                      ┌──────────────────▼──────────────────┐
                      │ SCORE → CALIBRATED THRESHOLD         │
                      └──────┬───────────────────────┬───────┘
                  AUTO-ACCEPT                     REVIEW QUEUE
              (certified risk ≤ α)          (corrections → few-shot)
```

### 1. Provenance is computed, not asked for

The API has a `citations` feature that would give page-level provenance for free. We probed
it: it comes back **empty**, and it is mutually exclusive with structured outputs.

So Ledger locates every value in the page's own text itself and records page, character span
and bounding box. That is strictly better than the convenience would have been, because it
cannot be hallucinated — and because it doubles as the **primary confidence signal**:

| anchor result | meaning |
|---|---|
| `exact` / `normalised` | the value is on the page (`1,368.00` ≡ `1368.00`) |
| `fuzzy` | probably on the page, read imperfectly — weak evidence, route to review |
| **`absent`** | **the value is on no page we could read → invention** |
| `null_corroborated` | nothing returned, and the field's label is not on the page either |
| `null_contradicted` | nothing returned, but the label *is* printed → probable miss |
| `no_text` | we could not check — not evidence either way |

`absent` and `no_text` are kept strictly apart. "We looked and it is not there" is evidence of
invention; "we could not look" is not, and conflating them would punish every scanned document
for a limitation of our own pipeline.

### 2. Two readings that fail differently

Sampling one model five times gives you *correlated* draws — shared blind spots, so agreement
measures prompt stability, not correctness
([arXiv 2607.08065](https://arxiv.org/pdf/2607.08065)).

Hunter is field-guided and **invents** when a field is absent. Mapper is document-guided and
**misses** fields that are not salient. Their biases point in opposite directions, so
`Hunter=value, Mapper=null` is the fingerprint of invention-on-absence — a pattern no amount of
resampling one strategy can produce.

Agreement is scored **asymmetrically**, because the evidence is: agreement is weak positive
(models agree on hallucinations too), disagreement is strong negative (at least one is wrong).

### 3. A certificate, or a refusal

Ledger will not auto-accept anything without a `CalibrationCertificate` — a first-class
artifact recording α, δ, the tier, the threshold, the measured design effect, the split
hashes, and the evidence mix it was calibrated on.

No certificate → `UNCALIBRATED` → **everything routes to review, and the output says so.**
There is no configuration path to a guarantee that was not earned.

Certification also **refuses rather than degrades** when any health gate fails, each gate
corresponding to a documented way these guarantees silently break:

| Gate | Why it exists |
|---|---|
| distinct score values ≥ half the sample (floor 50, ceiling 200) | a collapsed score distribution destroys threshold calibration *without raising an error* |
| ≥ 30 calibration documents | below this the bound rests on too little data |
| ≥ 50 accepted fields | same |
| split by **document**, never by field | fields cluster; measured design effects of 1.84–2.45 halve the effective sample |
| score fitted and threshold chosen on **disjoint halves** | otherwise the score's optimism transfers into the threshold |

And Tier 3 (PAC) never silently falls back to Tier 1 (expected-risk). Shipping the weaker
number under the stronger promise is the inflation move, so it is blocked in code — Tier 1 has
to be asked for explicitly, and is then labelled `tier1_practical` in every artifact it
touches.

### 4. Free OCR, used for the job it is actually good at

Free OCR cannot tell which string on a page is the invoice total. But it can confirm that a
candidate value is *physically present*. On photographed pages — which have no text layer —
that is the difference between having a hallucination defence and not having one.

> the vision model decides **what** the value is · OCR corroborates **that** it is there

No paid OCR service anywhere in the pipeline.

---

## Results

> Reports live in `reports/`, each carrying its normalisation-spec hash and split-manifest
> hash. **No number appears anywhere in this repository unless it came from a committed
> report.** See `docs/ACCURACY_SPEC.md`, which was frozen *before* the first measurement.

### Measured

Corpus `hard-photos`: 64 held-out **degraded photographs** — rotated, blurred, contrast-shifted,
JPEG-compressed at 70–110 dpi. Calibrated on 30 disjoint documents. `claude-sonnet-5` Hunter,
`claude-haiku-4-5` Mapper, on the subscription backend.

| | Free OCR + rules | **Ledger** |
|---|---|---|
| Field exact match | 49.1% | **98.7%** |
| **False-invention rate** *(fields the document does not contain)* | 35.9% | **0.0%** |
| Field coverage @ risk ≤ 0.05 | — *(impossible)* | **99.8%** |
| Document straight-through | — *(impossible)* | **95.3%** |
| **Observed selective risk on held-out data** | — | **0.0112** |
| Silent failures (accepted but wrong documents) | — | **0** |
| Cost / 1,000 documents | $0.00 | $22.05 |

Full comparison: **`reports/HEAD_TO_HEAD.md`**. Both sides scored on identical documents,
identical splits and the identical frozen normalisation spec — the head-to-head script
*refuses to run* otherwise.

**35.9% vs 0.0% is the number that matters.** The free alternative fabricates a purchase-order
number on more than a third of the invoices that do not have one — and presents every
fabrication exactly as confidently as a correct value, because it has no confidence model at
all. That is the failure this product exists to prevent.

#### The selectivity actually does something — and here is how to see it

A coverage of 99.8% at α=0.05 looks impressive and mostly is not: at 98.7% base accuracy,
**accepting everything already satisfies a 5% risk budget**, so the selection machinery is
barely being exercised. Reporting only that number would be flattering and uninformative.

Tighten α and the mechanism has to work:

| α (risk budget) | Field coverage | Document STP | Observed risk | Threshold |
|---|---|---|---|---|
| 0.10 | 99.8% | 95.3% | 0.0112 | 0.9580 |
| 0.05 | 99.8% | 95.3% | 0.0112 | 0.9580 |
| 0.02 | 99.8% | 95.3% | 0.0112 | 0.9580 |
| **0.01** | **69.0%** | **48.4%** | **0.0000** | 0.9748 |

At α=0.01 the engine accepts 69% of fields and gets **every single one of them right** —
zero errors among 150 accepted fields — while the 31% it declines contains all of them. That
is the confidence score doing real work, and it is a far better demonstration than the
comfortable number above it.

#### What is certified, and what is not

This run carries a **Tier 1 (`tier1_practical`)** certificate: it bounds *expected* selective
risk. Tier 3 (PAC — certified with probability 1−δ) was **not reachable** on 30 calibration
documents, and the engine says so explicitly rather than quietly presenting the weaker number
under the stronger promise:

> *no threshold certifies at alpha=0.05, delta=0.05 with deff=1.64. Best candidate accepted
> 157 fields with 0 errors → p=0.0077 (need ≤ 0.025). To certify with zero errors you need
> about 118 accepted fields, i.e. more labelled calibration documents.*

A refusal that does not say what would fix it is not actionable — it just invites quietly
lowering α.

Tier 1 is available only when explicitly requested (`--allow-tier1`) and is labelled
`tier1_practical` in every artifact it touches. There is no silent downgrade.

#### The clean synthetic corpus, and why it is not a claim

An earlier run scored **100.0% field exact match** on clean, native-text synthetic invoices.
That is not a result — it is a **saturated instrument**. At 100% it cannot distinguish a good
engine from a bad one, and its generator shares an author with the extractor's prompts.

That run also surfaced a genuinely counter-intuitive constraint: **a perfect extractor cannot
be calibrated.** With zero errors there is nothing for the confidence model to learn from, the
score distribution collapses, and the tie-mass gate correctly refuses to issue a threshold.
Certification needs mistakes to calibrate against.

#### Independently attacked

An independent adversarial audit was tasked with killing the five central claims. Against a
fully green 279-test suite it **confirmed four**, with working reproductions:

| | Finding | Status |
|---|---|---|
| F1 | A payment-due date returned as the invoice date scored **0.9798**, outscored four correct fields, and auto-accepted at every threshold from 0.5 to 0.9 — presence on the page is not provenance | **fixed** |
| F2 | The PAC bound was violated on **14.7% of runs against a claimed 5%**, because the cluster correction switched itself off exactly when certificates became reachable | **fixed** — now 0/400 |
| F3 | Fields that could not be checked at all were auto-accepted, while the output's own warning said they could not be | **fixed** |
| F7 | The validation guard was an AND that any agreeing pair disabled — including on the unverifiable anchor it named | **fixed** |

Two claims **survived**: no test-set leakage path exists, and `metrics.py` is genuinely
hand-verified. One finding was **examined and rejected** with the reasoning recorded, rather
than fixed to look responsive.

Every kill is now a regression test written from the auditor's own reproduction script, and
each fix was verified by re-running *their* scripts, not only mine. Details in
`docs/DECISIONS.md` and `CHANGELOG.md`.

#### CORD: a release blocker fired, and was fixed

The first genuinely third-party corpus — CORD-v2, 40 held-out receipts — **tripped a
pre-registered release blocker (K4)** at a 21.9% false-invention rate. It is reported here
with the fix, rather than quietly re-scoped.

| Metric | Before | **After** |
|---|---|---|
| Field exact match (all) | 83.8% | **89.9%** |
| &nbsp;&nbsp;↳ scalar fields | 90.0% | 89.2% |
| &nbsp;&nbsp;↳ line-item cells | 80.4% | **90.5%** |
| **False-invention rate** | 21.9% 🔴 | **2.3%** 🟢 |
| &nbsp;&nbsp;↳ scalar fields | 0.0% | 0.0% |
| &nbsp;&nbsp;↳ line-item cells | 33.7% | 5.5% |
| **Invented cells (absolute)** | **61** | **4** |
| Validated-but-wrong | 17.8% 🔴 | 20.0% 🔴 |
| Cost / 1,000 documents | $44.09 | $51.35 |

**Diagnosis.** All 61 inventions were line-item cells; scalar over-prediction was exactly
zero. The model emitted more table rows than the receipt had, by treating modifier lines
(add-ons, toppings, per-item discounts) as products in their own right.

**Fix.** A **schema description change — no engine code.** That is the product's premise
working: a new document convention is a config change. Measured on a fixed 50-document slice
of the *train* split before touching test: **12.0% → 0.0% of documents over-generating, 10
surplus rows → 0**, with under-generation staying at zero so it did not over-correct into
dropping real rows.

**Read the counts, not the rates.** The invention *rate*'s denominator is itself inflated by
over-generation — each invented row contributes cells whose gold is absent — so the
denominator fell from 181 to 73 as a direct consequence of the fix. The invariant statement
is **61 invented cells → 4**.

**Still honest about what did not improve:**
- **K6 got worse** (17.8% → 20.0%): a fifth of fields passing every validation rule are still
  wrong. That is the documented blind spot — arithmetic passes happily on values read from
  the wrong column — and it narrows the claim rather than blocking release.
- Scalar exact match moved −0.8pp, within noise on 40 documents.
- CORD still reports **UNCERTIFIED**, for one honest reason: 17 calibration documents against
  a measured requirement of ~40. HuggingFace does not serve the CORD train split. Nothing to
  fix in the engine; it needs more documents.

**Not measured:** handwriting. The hard corpus is degraded *printed* text — rotation, blur,
low dpi, JPEG artefacts — not handwritten pages, so no handwriting claim is made here.

**Not yet measured:** CORD. That is the corpus with a directly comparable published baseline
(claude-sonnet-5 at 49.0%), and the strongest available claim waits for it.

---

## Install

```bash
make setup                 # uv venv + dev extras
make check                 # lint, strict types, tests
```

Needs `poppler-utils` for page rendering. **No API key required** — the default backend runs
on a Claude subscription through the Claude Code CLI. The `anthropic_sdk` backend (prompt
caching, Batch API) is there for production deployment on a client's own key.

```bash
pip install 'ledger-extract[ocr]'   # OCR anchoring for scanned/photographed pages
```

## Use

```bash
ledger validate-schema configs/invoice.json
ledger corpus-info data/corpora/synthetic-invoices/manifest.json
ledger bench --corpus .../manifest.json --schema configs/invoice.json
ledger extract invoice.pdf --schema configs/invoice.json --certificate cert.json
```

`ledger bench` exits non-zero when a pre-registered release-blocking kill criterion trips, so a
regression fails the build rather than appearing in a log nobody reads.

A new document type is a schema and a few labelled samples — see **`docs/SCHEMA_GUIDE.md`**,
including an honest answer on how much labelled data is needed before anything can be certified.

---

## What this README deliberately does not claim

- **No "99% accurate".** Accuracy depends on the document set; a number quoted before seeing
  your documents is a guess wearing a percentage sign.
- **No determinism.** The subscription backend exposes no temperature or seed. Reproducibility
  comes from a content-addressed transcript cache, and provenance records
  `sampling_control: none`. Claiming otherwise would be claiming control we do not have.
- **No straight-through-processing percentage.** The incumbents market 90–95% with no
  statistical guarantee behind it. A certified bound is a different and stronger claim.

## Documentation

| | |
|---|---|
| `docs/RESEARCH.md` | landscape, the reproducible capability probes, why this approach |
| `docs/BRAINSTORM.md` | what "elite" means here, and the 12 ways this product dies |
| `docs/ARCHITECTURE.md` | modules and the three decisions that carry the design |
| `docs/ACCURACY_SPEC.md` | measurement spec + kill criteria, frozen before measuring |
| `docs/DECISIONS.md` | every decision with its evidence and what it rules out |
| `docs/SCHEMA_GUIDE.md` | authoring a schema for a new document type |
| `docs/WBS.md` | phases with objective exit criteria |
| `PRODUCT.md` | portfolio tile and Project-Catalog listing |

## Licence

MIT. Corpora carry their own licences — CORD is CC BY-SA 4.0, SROIE and DocILE are MIT, and
FUNSD is **excluded** from the benchmark because it is non-commercial only.
