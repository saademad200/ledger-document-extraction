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
| Document straight-through | — *(impossible)* | **93.8%** |
| **Observed selective risk on held-out data** | — | **0.0134** |
| Silent failures (documents auto-accepted with a wrong field) | — | **3 of 64** |
| Cost / 1,000 documents | $0.00 | $22.05 |

Corpus `cord` — **CORD-v2, a public third-party corpus we did not build** (Naver Clova AI,
CC BY-SA 4.0): 87 held-out Indonesian receipts from a 399-document corpus, calibrated on 71
disjoint documents. This is the stronger of the two claims, because the documents, the ground
truth and the field conventions are all somebody else's.

| | Free OCR + rules | **Ledger** |
|---|---|---|
| Field exact match *(scalar — the set both sides attempt)* | 67.0% | **97.3%** |
| False-invention rate *(scalar)* | 1.9% | **1.4%** |
| Field coverage @ risk ≤ 0.05 | — *(impossible)* | **99.4%** |
| Document straight-through | — *(impossible)* | **97.7%** |
| **Observed selective risk on held-out data** | — | **0.0270** |
| Cost / 1,000 documents | $0.00 | $49.31 |
| Line items — **cells** | ❌ not attempted | 94.9% |
| Line items — **rows entirely correct** | ❌ not attempted | 84.2% |
| Line items certified? | — | ❌ **no** — see below |

Full comparisons: **`reports/HEAD_TO_HEAD.md`** (photographs) and
**`reports/HEAD_TO_HEAD_CORD.md`** (CORD receipts). Both sides scored on identical documents,
splits and normalisation spec — the script *refuses to run* otherwise — and compared on the
**shared scope**, since the baseline has no table support:

| CORD, scalar fields (the set both sides attempt) | Free OCR + rules | **Ledger** |
|---|---|---|
| Field exact match | 67.0% | **97.3%** |
| False-invention rate | 1.9% | **1.4%** |
| Absent fields measured over | 214 | 214 |

Ledger's line items (94.9% cell exact match, 5.5% invention over 199 absent cells) are
reported separately: the baseline does not attempt them at all, and folding them into one
aggregate would compare 413 of our absent fields against 214 of theirs and call the
difference a result.

On CORD the invention gap is narrow — 1.9% against 1.4% — and it is stated that way rather
than dressed up. The gap that matters is on the photographs below, where the baseline
fabricates a purchase-order number on more than a third of the invoices that lack one.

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
| 0.10 | 99.8% | 93.8% | 0.0134 | 0.9592 |
| 0.05 | 99.8% | 93.8% | 0.0134 | 0.9592 |
| 0.02 | 99.8% | 93.8% | 0.0134 | 0.9592 |
| **0.01** | **71.2%** | **34.4%** | **0.0063** | 0.9734 |

At α=0.01 the engine accepts 71% of fields and holds the observed held-out risk to 0.0063 —
inside the 1% budget — by declining the 29% where the errors live; documents straight through
drop to a third, because one declined required field is enough to hold a document. That is the
confidence score doing real work, and it is a far better demonstration than the comfortable
number above it. (Re-measured 2026-09-03, `reports/alpha_sweep/`; the earlier run of this table
reported zero errors at α=0.01 — the provenance fixes of D-36 moved two scores across the line,
and the number is reported as it now is.)

#### What is certified, and what is not

The headline run above carries a **Tier 1 (`tier1_practical`)** certificate: it bounds
*expected* selective risk, and buys the most coverage.

**Tier 3 — a finite-sample PAC bound, P(risk > α) ≤ δ — is attempted first on every run**, via
Learn-then-Test (D-31, D-34): one threshold is pre-selected on the disjoint fit split and tested
*once* on the threshold split at the full δ, so no multiplicity penalty applies. The procedure was
put through an independent validity audit, which found four defects in the first implementation
(an error count rounded *down*; a design effect measured on the whole split but applied to the
accepted subset; that design effect leaking into selection; a second test on the same split).
All four are fixed, and the Tier-3 certificate that had been issued under them was **withdrawn**
(D-34) — an artifact that would not issue under the corrected code is not evidence.

What the corrected procedure says on these corpora is the honest result: on degraded photos it
issued Tier-3 on one run (p=0.044 against δ=0.05) and **declined on the next** (p=0.070) after
a provenance fix moved a handful of scores. At 30 calibration documents Tier-3 is *reachable
but not stable*, exactly as the design estimate (a coin flip at ~150 accepted fields) said. So
no Tier-3 number is quoted here. The certificate that ships is Tier 1, and it carries on its face
why Tier 3 declined:

> *Tier 3 (Learn-then-Test) was attempted first and declined on this split: p=0.06995 > delta=0.05
> … Tier 1 issued because the caller allowed it (--allow-tier1).*

For a long time Tier 3 was **not reachable** at all, and the reason is worth keeping on record
because it was not a data problem: the certifier tested every distinct confidence value as a
candidate under Holm, so the best p-value had to beat δ/2 divided by ~100 candidates. The
engine said so rather than quietly presenting the weaker number under the stronger promise:

> *… Tier 3 is out of reach here on multiplicity, not just sample size — the fix is a
> pre-registered single-threshold Learn-then-Test …*

That fix ships. What remains is calibration data: a document-level guarantee at α=δ=0.05 needs
of the order of 60–100 calibration documents on a corpus like this one, and that requirement
belongs in a statement of work, not in a headline. CORD declines Tier 3 at p=0.19 (its δ is split
across two certificates and its accepted-subset design effect is 4.5) and stays honestly Tier 1.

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

#### Independently attacked — twice

An independent adversarial audit was tasked with killing the five central claims. Against a
fully green 279-test suite it **confirmed four**, with working reproductions:

| | Finding | Status |
|---|---|---|
| F1 | A payment-due date returned as the invoice date scored **0.9798**, outscored four correct fields, and auto-accepted at every threshold from 0.5 to 0.9 — presence on the page is not provenance | **fixed** |
| F2 | The PAC bound was violated on **14.7% of runs against a claimed 5%**, because the cluster correction switched itself off exactly when certificates became reachable | **fixed** — now 0/400 |
| F3 | Fields that could not be checked at all were auto-accepted, while the output's own warning said they could not be | **fixed** |
| F7 | The validation guard was an AND that any agreeing pair disabled — including on the unverifiable anchor it named | **fixed** |

A **second audit** then attacked the surface added afterwards — tables, the HTTP service, the
currency rules, the calibration scoping — and refuted four of five claims:

| | Finding | Status |
|---|---|---|
| F1 | Alias `Total` **owned** a printed `Total Discount`, so a discount line was accepted as the invoice total at 0.98, straight-through — **5,000 instead of 48,000** on the shipped schema | **fixed** |
| F2 | Invented and missed rows were **structurally impossible** whenever row counts matched; a table of entirely wrong rows scored precision 1.0, recall 1.0 | **fixed** |
| F4 | The API returned fabricated line items — `anchored_rows: 0`, the engine's own verdict — as a peer of `accepted`, with no status | **fixed** |
| F8 | One request blocked the whole service; a valid **1.3 MB, 3,000-page PDF** hung it indefinitely | **fixed** |
| F10 | `1 kr 50` parsed to **150**, `6 ft 2` to **62** — a currency code between two numbers concatenated the digits | **fixed** |
| F3 | The change that cleared K4 also cost line-item recall, 89.2% → 84.3%, and I reported only the improvement | **corrected** |

All ten findings addressed, each with a regression test written from the auditor's own
reproduction and verified by re-running *their* script rather than only mine.

**The pattern is worth more than the individual bugs.** Across both audits, fourteen
confirmed findings — and **only five were the model doing something wrong.** The rest were
the harness measuring, reporting, or guarding incorrectly, and every one of them passed a
fully green test suite. A test written by the author of a defect encodes the same belief the
defect does. Details in `docs/DECISIONS.md` and `CHANGELOG.md`.

#### CORD: two blockers fired, both cleared, and it now certifies

CORD-v2 — the first genuinely third-party corpus — tripped **two** pre-registered kill
criteria on first contact. Both are now clear, the corpus has grown from 200 to 399
documents, and it **certifies**. The route there is more informative than the numbers.

| Metric | First run (40 docs) | **Now (87 docs)** |
|---|---|---|
| Field exact match | 83.8% | **95.7%** |
| &nbsp;&nbsp;↳ scalar fields | 90.0% | **97.3%** |
| &nbsp;&nbsp;↳ line-item cells | 80.4% | **94.9%** |
| &nbsp;&nbsp;↳ line-item **rows** fully correct | — | **84.2%** |
| **False-invention rate** (K4) | 21.9% 🔴 | **3.4%** 🟢 |
| &nbsp;&nbsp;↳ scalar | 0.0% | 1.4% |
| &nbsp;&nbsp;↳ line items | 33.7% | 5.5% |
| **Validated-but-wrong** (K6) | 17.8% 🔴 | **0.0%** 🟢 |
| Certified | ❌ *(17 cal docs)* | ✅ **tier1_practical** |
| Field coverage @ risk ≤ 0.05 | — | **99.4%** |
| Document straight-through | — | **97.7%** |
| Observed selective risk | — | **0.0270** |
| Cost / 1,000 documents | $44.09 | $49.31 |

**The two columns are not the same population, and the comparison is weaker than it looks.**
The first run measured 40 held-out receipts; this one measures 87, because the corpus grew.
A larger test split drawn from a different mix of source splits is a different population, so
some of the movement here is composition rather than improvement. The honest reading is
"these are the current numbers on a larger, harder test set", not "the engine improved by
11.9 points". Scalar false-invention moved the **wrong** way, 0.0% → 1.4% (3 inventions in
214 absent cells), and it is reported rather than dropped.

**K4 was a real defect.** All 61 inventions were line-item cells — the model treated modifier
lines (add-ons, toppings, per-item discounts) as products in their own right. Fixed by a
**schema description change, no engine code**: measured on a 50-document *train* slice first,
over-generation went **12.0% → 0.0% of documents**, surplus rows **10 → 0**, with
under-generation staying at zero so it did not over-correct.

**K6 was two different things, and neither was the model.** Investigating it found:
1. *Validation was near-vacuous.* Almost every "validated" field was validated only by the
   intrinsic type check — "parses as a number but is the wrong number". The schema now carries
   a real cross-field sum rule, which holds on 118 of 129 usable receipts.
2. *Our own scorer was wrong.* **47 of 691 gold money values were unparseable by our own
   spec**, and every one was charged to the model. `R` sat in the currency-symbol strip list
   for the Rand, so `Rp. 118.000` became `p. 118.000`; and Indonesian receipts use `.` and `,`
   interchangeably for thousands, so one of the two forms was always parsed a thousand-fold
   wrong. Now 4 of 691.

That second one is why scalar accuracy moved 90.0% → 99.2%. **Most of that gain was not the
extractor improving — it was us no longer marking correct reads as wrong.** Saying otherwise
would be taking credit for fixing our own instrument.

**And it happened a second time, in the line items.** An audit of every wrong line-item cell
found **32 of 55 were `pred='1'` against `gold='1 x'`** — CORD writes quantities with their
multiplier token, our config declared the column `string`, and the comparison charged the
extractor for our own type declaration. Three more were `@21,000` against `21,000`. Fixing
the spec moved quantity F1 **0.838 → 0.984** and unit price **0.950 → 0.978**; line-item
cells went 91.4% → 94.9% and fully-correct rows 70.0% → 84.2%. **None of that is the
extractor getting better.** The same instrument-blindness has now been found twice, in the
same direction both times — always making the subject look worse — which is why the audit
that finds it is a standing step rather than a one-off.

**Now certified, and the fix was documents rather than engineering.** The blocker was 17
calibration documents against a measured requirement of ~40 — a corpus limitation, not an
engine one, and the gate was never lowered to get past it. HuggingFace still refuses to serve
the CORD train split (HTTP 500 at every offset), and that split holds 800 of CORD's 1000
documents. The route in was `curl -C -` against the parquet shards: they are ~450 MB and had
dropped repeatedly, but they are *resumable* and the row API is not. Corpus 200 → 399,
calibration split 36 → 71, and the certificate followed.

**A release blocker is currently tripped, and here is the disposition.** K8 — "false-invention
rate > 5% in *any* field class" — trips on CORD's line items at **5.5% (11 of 199 absent
cells)**. K4, the pre-registered aggregate, clears at 3.4%, and that gap is the entire reason
K8 exists: pooling a passing population with a failing one produces a passing number, and
adding scalar fields to a schema could extinguish a line-item invention problem arithmetically.
K4 was left exactly as written — a criterion rewritten the moment it trips is not a criterion —
and K8 was added as a strictly harder test.

The disposition: **the tripped class has no certificate**, so nothing in it can auto-accept.
Every line-item row routes to human review, and a schema marking a table required cannot post
a document unattended. The blocker therefore blocks straight-through processing of line items,
which the missing certificate already blocks by a separate mechanism. It does **not** block the
scalar claim, which is a different population with its own certificate and a 1.4% invention
rate. That argument is stated rather than assumed, because it is exactly the shape of reasoning
that gets used to explain away an inconvenient number — the thing that makes it legitimate here
is that the separation is mechanical and predates the result, not that it is convenient.

**Line items are certified separately, and on CORD they do not certify.** They are calibrated
at **row** granularity — a row counts as correct only when every cell in it is correct —
because every cell in a row shares that row's confidence, so a per-cell bound would claim an
effective sample larger than the data by a factor of the column count. The tie-mass gate
refuses exactly that. At row granularity the score is admissible and the answer is still no:
the best available threshold accepts 57 rows of which 4 are wrong, against a required
binomial tail of 0.0125. Reported as UNCERTIFIED with the reason, beside a scalar certificate
that stands.

An audit of the dominant error is worth stating because it did **not** lead to a fix. The
biggest single category of wrong line-item names is the item's SKU code — and CORD's own
ground truth is inconsistent about whether it belongs in the name (`1001-Choco Bun` keeps it,
`1069-ROTI KEJU COKLAT`'s gold drops it, both printed on the page). No extractor policy can
match an inconsistent target. The obvious "fix" — teaching the scorer to ignore the SKU
prefix — was declined: it would move our own numbers on a field-definition judgment call, and
it would not clear the blocker anyway. That is a measurement ceiling from corpus annotation
noise, documented rather than engineered away (D-28).

**Not measured:** handwriting. The hard corpus is degraded *printed* text — rotation, blur,
low dpi, JPEG artefacts — not handwritten pages, so no handwriting claim is made here.

**Not measured:** multiple documents on one page. The engine treats a page as belonging to a
single document, so a scanned batch sheet is out of scope until segmentation exists.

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
pip install 'ledger-extract[api]'   # the optional HTTP service
```

Docker, verified end to end (601 MB, runs as a non-root `ledger` user). Shipped schemas are
at `/app/configs` and the working directory is `/data`, so use the absolute path:

```bash
docker build -t ledger .
docker run --rm -v "$PWD:/data" ledger extract invoice.pdf --schema /app/configs/invoice.json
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
