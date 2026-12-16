# DECISIONS

Decisions that shaped Ledger, with the evidence and the alternative rejected. A new
contributor should be able to pick up from this file without re-deriving anything.

Format: **D-nn · what · why · what it rules out.**

---

## D-01 · Ledger is a risk controller, not an extractor
**Date:** 2026-08-25

The headline metric is **coverage at fixed risk**, not accuracy. Accuracy is the lever that
moves coverage, not the deliverable.

**Why.** A 95%-accurate extractor with no confidence signal still requires a human to check
*every* field, because you cannot tell which 5% are wrong. Accuracy without selectivity
delivers zero labour saving. Meanwhile a published baseline puts claude-sonnet-5 at **49.0%
field exact match on CORD** (arXiv 2608.14639), so the naive pitch is not even accurate.

**Rules out.** Competing on raw extraction accuracy against GPU-backed incumbents.

---

## D-02 · Provenance is computed, never model-reported
**Date:** 2026-08-25 · **Evidence:** probe 4, `scripts/probe_backend.py`

The API's `citations` feature looked like page-level provenance for free. Probing showed it
returns **empty**, and the docs make it mutually exclusive with structured outputs.

So `ledger.anchor` locates every extracted value in the page's own text and records page,
character span and bbox itself.

**Why this is better than the convenience would have been.** A computed anchor cannot be
hallucinated, and it doubles as the **primary confidence signal**: a value that appears
nowhere on the page it was allegedly read from is invention, detected with zero model calls.

**Rules out.** Trusting any model self-report as evidence about itself.

---

## D-03 · Two structurally asymmetric readings, not n-sample self-consistency
**Date:** 2026-08-25 · **Evidence:** arXiv 2607.08065, arXiv 2606.24420

Sampling one model twice gives *correlated* draws — shared failure modes, so agreement
measures prompt stability rather than correctness. Agreement AUROC underperforms even
single-model confidence on several datasets.

Hunter (field-guided, **invents** on absence) and Mapper (document-guided, **misses**
non-salient fields) have biases pointing in opposite directions. `Hunter=value, Mapper=null`
is the invention fingerprint, and it is unreachable by sampling one strategy twice.

**Rules out.** "Just run it 5 times and take the majority."

---

## D-04 · Agreement is scored asymmetrically
**Date:** 2026-08-25 · **Found by:** inspecting the score distribution, not by a test

With symmetric scores (agree 0.90 / disagree 0.25), "both readings agreed on a hallucination"
scored **0.61** — agreement was partly overriding an absent anchor, which is the one case
agreement provably cannot detect.

Now: agreement is **weak positive** (0.75), disagreement is **strong negative** (0.08), and
the anchor weight dominates. Same case now scores 0.40.

**Rules out.** Treating "the models agreed" as strong evidence.

---

## D-05 · The certificate is a first-class artifact, and refusal is a feature
**Date:** 2026-08-25

No certificate → schema is `UNCALIBRATED` → nothing is auto-accepted → the output says so.
There is no configuration path to a guarantee we have not earned.

Health gates **refuse** rather than degrade: minimum distinct scores, minimum calibration
documents, minimum accepted fields. And Tier 3 never silently falls back to Tier 1 — shipping
a weaker guarantee under a stronger promise is the inflation move.

**Rules out.** A default confidence threshold that guarantees nothing (the incumbent pattern).

---

## D-06 · Report field coverage and document straight-through together
**Date:** 2026-08-25

A document goes straight through only when *every* required field is accepted **and correct**.
With clustering (measured design effect 1.84–2.45) the two numbers differ substantially.

Quoting field coverage as a straight-through rate is how an honest measurement becomes a
false claim — and, in a delivery contract, a dispute.

Accepted-but-wrong documents are counted as **silent failures**, not successes: posting bad
data unreviewed is worse than queueing it.

---

## D-07 · Free OCR is the anchoring substrate, not a competitor
**Date:** 2026-08-25 · **Found by:** building the hard corpus

Photographed pages have no text layer, so the anchor returned `no_text` for every field — the
primary hallucination defence was **unavailable on exactly the documents that need it most**.

OCR fixes this. It cannot tell which string is the invoice total, but it can confirm a
candidate value is physically on the page. Division of labour:

> vision model decides **what** the value is · OCR corroborates **that** it is present

RapidOCR over Tesseract: pip-only (no root), and materially stronger on degraded images —
which makes the head-to-head harder on us, not easier.

`native_text_available` deliberately excludes OCR text: good enough to anchor against, not
good enough to skip the cross-check on.

---

## D-08 · Absence is verified, not assumed
**Date:** 2026-08-25 · **Found by:** running the pipeline for real

A **correctly returned null** was scoring 0.263 with `match_kind='absent'` — penalised exactly
as hard as a hallucination. That makes correct absence handling unacceptable, which crushes
document straight-through on any schema with optional fields.

Absence is now checked symmetrically with presence, by looking for the field's own **label**:
- `null_corroborated` (0.88) — nothing returned, no label on the page. A good answer.
- `null_contradicted` (0.15) — nothing returned, but the label *is* printed. A probable miss,
  and a hard override to review, mirroring the hallucination override.

Same invoice went from 0.263 to 0.935, still correct.

---

## D-09 · A certificate is scoped to the evidence it was calibrated on
**Date:** 2026-08-25 · **Found by:** an over-strong test failing

A threshold is a statement about a *population*. Calibrate on native-text PDFs, then feed
photographs: the score distribution shifts underneath the threshold while every number still
looks plausible, and the guarantee silently stops holding.

Certificates now record their `evidence_mix`, and a document whose page evidence never
appeared in it is **not covered** — nothing on it is auto-accepted, and the output says
`OUT OF CALIBRATION`.

---

## D-10 · Validation is a signal with a hard ceiling, never proof
**Date:** 2026-08-25

`subtotal + tax = total` is arithmetic, and it passes perfectly when all three were read from
the wrong column. Contribution is capped at 0.25, a passing rule alone can never carry a field
over the threshold, and the **validated-but-wrong rate is published**.

A rule that could not run is `skipped`, not `passed`; a field no rule touches is
*unvalidated*, not validated.

---

## D-11 · We do not claim determinism
**Date:** 2026-08-25 · **Evidence:** probed

The subscription backend exposes no temperature, seed or top_p. Any "temperature=0,
reproducible" claim would be false. Reproducibility comes from the content-addressed
transcript cache, and provenance records `sampling_control: none`.

---

## D-12 · The synthetic corpus cannot carry a product claim
**Date:** 2026-08-25 · **Evidence:** first benchmark run

Ledger scored **100.0% field exact match** on the clean synthetic corpus. That is a saturated
instrument, not a result: it cannot discriminate between a good engine and a bad one, and its
generator shares an author with the extractor's prompts.

Corollary discovered in the same run: **a perfect extractor cannot be calibrated.** With zero
errors there is nothing for the confidence model to fit against, the score collapses, and the
tie-mass gate correctly refuses to issue a meaningless threshold.

Headline claims therefore wait for the hard corpus and for CORD.

---

## D-13 · Licence is a gate on the corpus
**Date:** 2026-08-25

CORD (CC BY-SA 4.0), SROIE (MIT) and DocILE (MIT) are usable. **FUNSD is excluded** —
non-commercial academic only, and this is a commercial product.

---

## D-14 · Row matching is key-based, not positional
**Date:** 2026-08-25

Line-item comparison needs an alignment between predicted and gold rows, and both obvious
answers are wrong in opposite directions. **Positional** matching turns one dropped row into
N failures and reports a single mistake as a total collapse. **Ignoring alignment** lets a
table-mangling engine score well.

Rows are matched one-to-one on a key column, with a positional fallback for rows whose
description was misread, and only then compared cell by cell. Leftovers are **missed rows**
and **invented rows** — the latter being the line-item form of the deadliest failure, and
invisible to any total-based check because a fabricated row can still be arithmetically
consistent.

Cells of unmatched rows stay in the denominator. Dropping them is how table accuracy gets
inflated.

---

## D-15 · Line items are a separate field class, never averaged with scalars
**Date:** 2026-08-25

A CORD receipt has 6 scalar fields and ~12 table cells; some have 30. One number over both
is dominated by the table and will be read as describing the header. Reported separately
everywhere, and the report says why.

---

## D-16 · The API's response shape is deliberately awkward
**Date:** 2026-08-25

`POST /extract` returns `accepted` (a dict) and `needs_review` (a list) as **separate
objects**, not one record with a confidence column. Given a flat dict, an integrator writes
`record["total_amount"]` and ignores the confidence on the first deadline — which silently
reintroduces the exact failure the engine spends its whole design preventing. The shape
enforces the distinction instead of documenting it.

An uncalibrated schema returns **200**, not an error: the extraction succeeded and the values
are useful to a human. But `certified: false` sits at the top level of every response.

---

## D-17 · CORD is measured, and the comparison is called indicative
**Date:** 2026-08-25

CORD-v2 is the only corpus with a directly comparable published number (claude-sonnet-5 at
49.0%, arXiv 2608.14639). We do not control that paper's field selection or normalisation, so
"we beat 49.0%" would be unfounded. The field set is fixed in `build_cord_corpus.py` and
recorded in the manifest, and the comparison is reported as **indicative with the protocol
difference stated** — the only version of the claim that survives someone checking it.

Two transport findings, recorded rather than worked around: the 234 MB parquet shards fail on
this connection (drops at ~8 MB), so the builder uses the datasets-server row API; and the
CORD **train** split returns HTTP 500 at every offset, so the corpus is test + validation
only. Consequence, stated not engineered around: at 200 documents the calibration split falls
below the certification gate, so the CORD run reports `UNCERTIFIED`. The gate was not lowered
to manufacture a certificate — CORD's value here is the accuracy comparison, which needs none.

---

## D-18 · A prompt change is only a fix if it is measured with enough power
**Date:** 2026-08-25

The first attempt at the row-over-generation fix was judged on six documents containing
exactly **one** over-generating case. It looked like it did nothing, and I nearly recorded it
as a failed approach.

Re-run on a fixed, unenriched 50-document slice of the train split, the same class of change
took over-generation from **12.0% to 0.0% of documents** and surplus rows from **10 to 0**.

Two rules out of this:
- A prompt/schema change gets a sample with enough failing cases to detect an effect. Six
  documents with one failure has no power in either direction; concluding from it is guessing.
- Tune on **train**, measure **test once**. The diagnosis came from test results, so tuning
  against test would have contaminated the number the product reports.

The baseline was re-run from the transcript cache and reproduced 6/50 and 10 surplus rows
exactly, so the comparison was against a stable reference rather than a re-rolled one.

---

## D-19 · When a metric looks bad, check the metric before blaming the model
**Date:** 2026-08-25

K6 (validated-but-wrong) sat at 20% and was the weakest number on the board. The obvious
reading was that the extractor produces plausible-but-wrong values that pass validation.

Checking what "validated" actually meant found two different problems, neither of them the
model's:

1. **Validation was near-vacuous.** CORD's schema carried one rule (`total_is_positive`), so
   almost every "validated" field was validated only by the intrinsic *type* check — i.e.
   "parses as a number but is the wrong number". A metric over that population says nothing.
   Fixed by giving the schema a real cross-field sum rule, which holds on 118 of 129 usable
   receipts. **Strengthen the rules; do not narrow the metric.**

2. **Our own scorer was wrong.** 47 of 691 gold money values were unparseable *by our spec*:
   `R` was in the currency-symbol strip list for the Rand, so `Rp. 118.000` became
   `p. 118.000`; and Indonesian receipts use `.` and `,` interchangeably for thousands, so
   one of the two forms was always parsed a thousand-fold wrong. Every one of those was
   charged to the model as an extraction error.

**Rule:** before accepting a bad number, confirm the metric measures what its name says. Two
of this project's worst-looking results — a 21.9% invention rate and a 20% validated-but-wrong
rate — turned out to be, respectively, one real defect and one measurement artifact. Only
running the diagnosis separated them.

---

## D-20 · A comparison across unequal populations is not a comparison
**Date:** 2026-08-26

The head-to-head compared aggregate numbers while the two sides attempted different field
sets: the OCR baseline extracts scalar fields only, so its absent-field denominator was 98
against Ledger's 175. That made Ledger's invention rate read **0.4pp worse** than the
baseline's when, on the fields both sides actually attempt, it was **0.0% against 3.1%**.
(Both figures date from the 200-document corpus and spec `d61532a5189e22d3`; on the current
399-document corpus and spec `4250bb3146941889` the shared-scope comparison is **1.4% against
1.9%**. The lesson about populations is what this entry is for, not the numbers.)

Comparisons are now restricted to the shared scope, with the extra work reported separately
as something the baseline does not attempt.

Worth recording because the error ran *against* us. It would have been easy to leave alone —
an understated number attracts no scrutiny — and that is exactly why it needed fixing. A
comparison across unequal populations is invalid in whichever direction it happens to point.

---

## D-21 · A guard that is never called tests exactly as well as no guard
**Date:** 2026-08-26

Two of this round's fixes were written correctly and did nothing, because the code that
called them was never wired in:

* The page cap was implemented, typed, linted and committed — and the call site never
  inserted. It only surfaced by running the auditor's actual 3,000-page bomb, which sailed
  through in 1.0s.
* Earlier, the label-conflict damping was added to a function shape an earlier edit had
  already replaced, so the patch silently applied to nothing.

Both passed review, `ruff`, `mypy --strict` and the full suite. Neither would have been
caught by any of them.

**Rule:** after adding a guard, run the input it exists to stop and confirm it *fires*. The
assertion is not "the code exists" but "the bad thing is now refused".

---

## D-22 · Ten findings, two audits, one pattern
**Date:** 2026-08-26

Across both adversarial audits, fourteen confirmed findings. Sorting them by cause:

| Cause | Count | Examples |
|---|---|---|
| A defence with a hole in it | 5 | alias `Total` owning `Total Discount`; validation guard an AND; agreement overriding an absent anchor |
| A metric measuring the wrong population | 4 | invention rate's denominator manufactured by over-generation; head-to-head across unequal field sets; K6 over type-checks; mixed-scope overwrite |
| Honest machinery never published | 2 | invented/missed rows computed and discarded; row precision/recall in no report path |
| Our own instrument wrong | 2 | 47 unparseable Rupiah values charged to the model; `1 kr 50` → 150 |
| Resource/robustness | 1 | blocking event loop, no page cap |

**Only five of fourteen were the model doing something wrong.** The rest were the harness
measuring, reporting, or guarding incorrectly — and every one of them passed a full green
suite, because a test written by the author of a defect encodes the same belief the defect
does.

That is the argument for a separate adversarial pass, stated as a number rather than a
principle.

---

## Open

- **CORD not yet run.** The headline claim waits on it; it is the corpus with a directly
  comparable published baseline (49.0%, claude-sonnet-5).
- **Tesseract head-to-head.** Superseded by RapidOCR, which needs no root and is a stronger
  baseline. `sudo apt install tesseract-ocr` remains optional if a Tesseract-specific number
  is ever wanted.
- **Minimum labelled documents to certify** — measurable by subsampling the calibration split;
  it is the first question a client asks.

## D-23 · A score with one value per document has no order statistics

Line items could not be certified, and the reason had nothing to do with how well the engine
read tables. Every cell in a table inherited a single per-document table confidence. A
conformal bound is constructed from the *order statistics* of a score — you sort the
calibration scores and read off a quantile — and a score that takes one value per document
supplies none. Three hundred cells at 0.71 are one observation repeated three hundred times.
No amount of additional data fixes that; the bound was unreachable by construction.

This was easy to miss because the code was honest about the symptom and wrong about the
cause. The comment read *"per-row confidence would need a per-row calibration set, which no
client corpus provides at this size"*. That is false. Per-row confidence needs a per-row
**score**, which costs nothing to compute and which we already had all the evidence for; the
calibration set is the same set of documents either way. The old comment described a data
problem to explain what was actually a modelling problem, and so closed off the fix.

Each row now scores from four signals chosen because each varies row-to-row and each fails
differently: whether the row's key anchors on the page, how much of the rest of the row
anchors, whether the independent second reading found a row with the same key, and the row's
own rules plus intrinsic per-cell type checks. They compound multiplicatively — two
independent problems on one row should not collapse to whichever is worse.

Three specifics worth keeping:

**Smoothing is asymmetric.** Add-half smoothing stops a 1-of-1 row tying with a 9-of-9 row,
which is exactly the tie-breaking the bound needs. But applied symmetrically it also lifted a
row where *nothing* anchored from 0 to 0.40 — and that row is not a small sample in need of a
prior, it is a fabricated row with the descriptions copied and the amounts invented. The
adversarial regression suite caught it on the first run. Smoothing is a statement about
uncertainty; zero evidence is not uncertainty.

**Table confidence is the minimum row, not the mean.** Averaging lets nine clean rows carry a
fabricated tenth over the accept threshold. The fabricated row is the entire reason this
product exists.

**Per-row mapper corroboration replaced a document-level row-count check.** Two readings can
agree on the row count while agreeing on nothing else — same count, different rows. Asking
whether *this row's key* appears in the other reading is strictly stronger and, unlike a
count, it varies per row.

What none of it sees is a column shift: shift one column by one and every value is still
present, still findable, still arithmetically consistent, and every signal above still passes.
That gap is real, it is the failure `ledger.tables` names as the hard one, and per-row
confidence does not close it.

## D-24 · The train split was worth 450 MB of flaky download

CORD could not certify for a mundane reason: 200 documents, a 36-document calibration split,
and a measured requirement of ~40 (`reports/calibration_size_study.json`, p_certifies 0.95 at
40, 1.0 at 60). The accuracy numbers were never the blocker — corpus size was.

The HuggingFace datasets-server refuses the CORD **train** split outright, HTTP 500 at every
offset, re-confirmed across sessions. Train is where 800 of CORD's 1000 documents live. Two
things were tried before the obvious one: waiting for the server to recover (it does not), and
substituting SROIE — which turned out to be distributed as token classification, words and
bounding boxes with no retrievable images. Reconstructing receipt images from OCR tokens would
have produced a corpus that was *not SROIE*, dressed as SROIE.

The parquet shards are ~450 MB each and the connection here had dropped them repeatedly, which
is why the row API was chosen originally. The fix was not a better transport, it was `curl -C -`
with a large retry count: the shards are resumable and the row API is not. One shard,
resumed across a long download, took the corpus from 200 to 399 documents and the calibration
split from 36 to 71.

The lesson is narrow and worth stating plainly: *"the download keeps failing"* was accepted as
a property of the network for far too long, when it was a property of the download not being
restartable.

## D-25 · Two certificates is a family of two tests

Splitting certification into a scalar certificate and a line-item certificate created a
multiplicity problem that was not obvious, because the two populations are *disjoint*: no
outcome is scored in both. Disjointness makes each certificate individually valid at δ, and
it is tempting to stop there.

It does not make the *joint* claim valid at δ. `straight_through` — the headline product
claim, a document posting itself unattended — requires both certificates to hold at once, and
by the union bound that conjunction is only valid at 2δ. A client told "δ = 0.05" and shown a
straight-through rate is being told something about the conjunction.

So each certificate is calibrated at δ/2 when both are attempted, and the joint guarantee
holds at the δ that was asked for. Each certificate records the correction in its own flags,
so a reader of one certificate in isolation can see that its δ is not the run's δ and why.

The subtle half is *when* the correction is decided: by whether line items were **attempted**,
never by whether they **succeeded**. Applying the full δ to scalars in runs where line items
happened to fail their gates would be choosing the correction after seeing the outcome — the
textbook form of selective inference, and it invalidates precisely the bound it appears to
protect. The test asserts the delta split from the attempted count, not the issued count.

The cost is real and is paid rather than argued away: scalars now certify against a stricter
threshold than a single-certificate run would use, and some runs that would have certified at
δ = 0.05 will not certify at δ = 0.025. That is the correct price for a joint claim.

## D-26 · The instrument was blind in the same direction twice

An audit of every wrong line-item cell on the CORD test split found that **32 of 55 were
`pred='1'` against `gold='1 x'`**. The model read the quantity correctly every single time.
CORD writes quantities with their multiplier token; our config declared the column `string`;
the comparison charged the extractor for our own type declaration. Three more were `@21,000`
scored against `21,000`.

This is the second time. The first was 47 of 691 gold Rupiah values that our own normalisation
spec could not parse, every one charged to the model. Two observations are worth more than
either fix:

**It failed in the same direction both times.** An instrument that cannot read the ground
truth does not produce noise, it produces a *pessimistic bias* — the value is scored wrong,
never right. That asymmetry is what makes it easy to live with: nobody investigates a number
that flatters nothing, and a team that reports 83.8% when the truth is 95.7% looks rigorous
rather than broken. The bias points away from the direction anyone audits.

**A green test suite cannot see it.** Both defects sat under a fully passing suite, because
the tests encoded the same belief about what a value looks like that the parser did. The only
thing that found either was reading the actual disagreements, one by one, and asking of each
one *"is the model wrong, or are we?"*. That question is now a standing step after any run
where a field class underperforms, not a one-off.

The fixes were kept narrow, symmetric and end-anchored so they cannot cause the failure the
currency-code rule already taught us about: `2 x 4` stays unparseable rather than becoming 24,
`1 kr 50` is still not 150, `6 ft 2` is still not 62. And `.48000` is deliberately **not**
repaired — a leading stray dot is genuinely ambiguous, and repairing it means guessing at the
value of money. It fails loudly instead.

What it bought, stated so nobody can mistake it for engineering: quantity F1 0.838 → 0.984,
unit price 0.950 → 0.978, line-item cells 91.4% → 94.9%, fully-correct rows 70.0% → 84.2%.
**None of that is the extractor getting better.**

## D-27 · Line items are certified per row, and on CORD they are not certified at all

The first attempt to certify line items failed the tie-mass gate: 64 distinct score values
across 368 calibration cells, against a requirement of 184. The instinct is to read that as a
scoring problem and go looking for more score diversity. It is not. Every cell in a row
*shares that row's confidence by construction*, so 368 cells carry at most 92 independent
observations. A per-cell bound over them would claim an effective sample four times the size
of the data. The gate was right and the granularity was wrong.

So line items are calibrated at **row** granularity, where a row counts as correct only when
*every* cell in it is correct. This is both the honest unit and the strictly harder one — it
can only ever make measured accuracy look worse than per-cell scoring, and on CORD it does:
94.9% of cells are correct, but only 84.2% of rows are entirely correct. It is also the claim
a client can act on. "This cell is right with probability 1−α" is nearly useless for a line
item; a row with one wrong cell is a wrong row, whichever cell it was.

At row granularity the score is admissible and the answer is still no. The best available
threshold accepts 57 rows of which 4 are wrong, against a required binomial tail of 0.0125.
The dominant remaining error is the item description (F1 0.865) — truncated names, dropped
item codes, one outright misread — and those are genuine model errors, correctly charged.

**Line items are therefore reported UNCERTIFIED beside a scalar certificate that stands.**
That asymmetry is the whole reason the two are calibrated separately rather than pooled: one
certificate over both populations would have produced a single threshold that is wrong for
each, and a coverage number that means nothing for either.

## D-28 · The dominant line-item name error is CORD's, not ours — and we did not "fix" it

With CORD line items still uncertified, the obvious next move was to attack the dominant
error. So every wrong line-item `name` on a 50-document **train** slice was categorised (train,
never test — the fix would be chosen by looking at these, which makes a test measurement of it
leakage). 19 errors, and the shape was not what a prompt fix wants:

- **8 (42%) "we added a prefix"** — the model kept an item's SKU code, e.g. `1069-ROTI KEJU
  COKLAT`, where gold has `ROTI KEJU COKLAT`.
- **3 (16%) "gold has a prefix we dropped"** — the mirror image: the model read `Choco Bun`
  where gold has `1001-Choco Bun`.
- 4 invented + 4 missed rows, mostly the row matcher failing to align a multi-line description
  the model split differently, plus one true OCR-level misread (`CIPAIN`→`CTPAIN`).

The first two categories are the same phenomenon pointing in opposite directions, and a corpus
check explained why: 28 of 945 gold names carry a SKU prefix, and **no single receipt mixes
the two conventions** (0 of 12 SKU-bearing receipts are internally inconsistent) — but the
convention *flips between receipts*. One vendor's gold keeps `1001-Choco Bun`; another's drops
`1069-` from a code printed just as plainly on the page. CORD's annotation policy is
inconsistent across documents, and **no extractor policy — always-keep or always-drop — can
match an inconsistent target.**

The tempting fix is a scorer rule that strips a leading `\d{3,4}-` from both sides before
comparing. It was **not** made, and the reasons are the point of this entry:

1. This is not the `1 x` case (D-26). There the model demonstrably read the value correctly
   and our own parser demonstrably could not read the gold — an instrument defect, fixed. Here
   whether a SKU belongs in the "name" field is a genuine *field-definition* question, and
   deciding it our way moves published numbers in our favour on a judgment call. D-20's rule
   applies: be most conservative exactly when the error runs for us.
2. It would not clear the blocker. Line items fail at 4 wrong of 57 accepted against a required
   tail of 0.0125; the SKU cases are 3% of names and the genuine misreads and row-segmentation
   errors remain. A definition change that moves numbers our way *and* does not reach the
   finish line is the worst of both.
3. String-field exact match is the honest, legible bar. Special-casing it once invites the next
   special case, and each one is a small unfalsifiable improvement to our own favour.

So the finding is documented as a **measurement ceiling from corpus annotation noise we do not
control**, and line-item certification on CORD stays blocked. The diagnosis is the deliverable;
the patch that would have hidden it is not.

## D-29 · Tier-3 is unreachable at current corpus sizes — measured, and the reason is multiplicity, not just n

The strongest claim this design aims at is "finite-sample PAC bounds / P(risk>α) ≤ δ." That is
the **Tier-3** guarantee. A verification run (`--tier tier3_rigorous`, no `--allow-tier1`
fallback, on both corpora) confirmed what the committed reports already implied: **Tier-3
certifies nothing.** Every shipped certificate is `tier1_practical` — an expectation bound
`E[risk] ≤ α`, obtained via the explicit `--allow-tier1` fallback.

The refusal diagnostic was actively misleading about *why*. It reported, for the photos run,
"best candidate accepted 150 fields with 0 errors, p=0.0094 (need ≤ 0.025) … you need about
118 accepted fields" — while the run **had** 150 error-free fields and was still refused. A
self-contradiction. The cause: the diagnostic computed the requirement as a **single**
hypothesis test at δ/2, but `tier3_threshold` controls FWER (Holm at δ/2) across **every
distinct confidence value** as a candidate. With ~50–110 candidates, the best candidate's
p=0.0094 must beat δ/2 ÷ m ≈ 0.0002–0.0005, not 0.025. It cannot.

Working the statistics through settled the real question. **Tier-3 is unreachable here for a
structural reason, not merely sample size:**
- The threshold that would certify is always **interior** to the candidate set — permissive
  enough to accept ≥ MIN_ACCEPTED_FIELDS (so the binomial test has power) yet conservative
  enough to carry few errors. The fixed-sequence procedure, which stops at the first
  non-rejection, **cannot reach an interior region from either end** (the most conservative
  candidate lacks power; the most permissive carries too much risk). So it certifies nothing —
  its docstring's claim to be "the one that matters" is false, and is corrected in code.
- Holm *can* reach the interior but pays the ÷m penalty across all distinct thresholds, which
  is what actually puts Tier-3 out of reach at ~40–70 calibration documents.

**The fix is not a hasty patch to the conformal core** — a subtly wrong bound is the worst
possible outcome for a product whose brand is bound-validity. The correct path is proper
**Learn-then-Test with a pre-registered single threshold**: select the threshold on the
`cal_fit` split, then test *that one threshold* on the disjoint `cal_thresh` split at the full
δ (m=1, no multiplicity). On the photos data the best candidate's single-test p=0.0094 ≤ 0.05
would then certify a genuine PAC bound. Wiring this correctly (the selection must be a function
of the fit split alone; the test must run on the threshold split alone) is a real, careful
piece of statistical engineering, specced as the top open item, not done
under time pressure.

**What shipped at this point** is the honesty half, which is safe and was overdue: the
diagnostic now reports both the single-threshold bar and the multiplicity-adjusted bar it
actually faces, so a refusal can never again claim a number that would not certify; the
fixed-sequence docstring is corrected to state it does no work here and why; and the
`reports/alpha01/` verification plus this decision put the Tier-1-vs-Tier-3 reality on record.
Any public claim must be Tier-1 (α=0.05, scalar, marginal) until that is built.

## D-30 · The Shadow Audit's invention signal is only honest on native text

The Shadow Audit (`ledger.shadow_audit`) is the label-free entry point: judge a prospect's already-
posted values against the document's own pixels, with no labels and no model calls, and report
the exposure — invented values (on no page), contradicted values (under the wrong field's
label), and arithmetic that does not reconcile.

Before letting it near a prospect it was run against our own corpora with the gold used as the
"incumbent" record — a precision check, since gold values are by definition on the page, so any
"invented" verdict there is a false positive. On native-text PDFs it was clean: **0 false
inventions across 79 fields.** On the degraded-photo corpus it flagged **30% of correct gold
values as "invented".** Inspection showed why: OCR mangles printed totals, dates and currency
(`€5.623,68`, `May 16, 2024`), so a value that is genuinely on the page fails to match the
garbled OCR text and looks fabricated.

Shipping that would be the exact failure the product exists to prevent — telling a prospect
"you fabricated this total" when the scan was merely noisy. So the invention
verdict is now **gated on a native text layer** (`IngestResult.native_text_available`): on an
OCR'd scan, a value that fails to anchor is reported as **unverifiable**, not invented. After
the gate, the photo corpus reports 0 inventions and 15 unverifiable (honest), while native PDFs
with injected fabrications are still caught (5 of 5). Contradiction (a positive match under
another label) and validation failure (arithmetic) are robust to OCR noise and are not gated.

The product consequence, which is a scoping fact, not a bug: **the confident verdict
works on digital/emailed PDF invoices; scan-heavy prospects get an honest "unverifiable" until
their OCR quality is calibrated.** Same lesson as D-26/D-28 — the instrument must not report its
own blindness as the subject's fault — applied before the first customer rather than after.

## D-31 · The first genuine Tier-3 PAC certificate — via Learn-then-Test, and what it cost

D-29 established that Tier-3 was unreachable for a *multiplicity* reason: testing every distinct
confidence value as a candidate under Holm meant the best p-value had to beat δ/2 ÷ ~50–200
candidates. The fix is the textbook one — spend the selection on data the test never sees:

1. **Select** one threshold λ* on the disjoint `cal_fit` split (re-scored with the fitted
   model so both splits share a scale): the candidate accepting ≥ MIN_ACCEPTED_FIELDS with the
   smallest fit-split binomial tail.
2. **Test** that single hypothesis, H0: risk(λ*) > α, once on `cal_thresh` at the **full** δ
   with the exact binomial tail on the deff-deflated effective sample. m = 1.

λ* is a function of the fit split alone and the splits are disjoint by document, so this is one
pre-specified level-δ test: P(certify | risk > α) ≤ δ. Selecting on the fit split can only cost
power, never validity. Ten tests pin it, including a label-leakage guard (flipping every thresh
label cannot move λ*), an adversarial regime that must refuse, and a 400-run Monte-Carlo
false-certification check against δ.

**Result on real data — the first Tier-3 certificate this project has ever issued.** Degraded
photos, α=0.05, δ=0.05: λ*=0.9723, fit split 165 accepted / 0 errors → thresh split 163
accepted / 2 errors, n_eff=99, **p=0.039 ≤ 0.05**. On the *held-out test split* it then delivers
**coverage 76.6% with observed selective risk 0.0058** (`reports/tier3/hard-photos-test-85d66195`).

> **Withdrawn 2026-09-03 (D-34).** That p=0.039 existed only because the deflated error count
> was `round(2/1.64)=1`; with the error count rounded *up*, as a conservative bound must, the
> same data gives p=0.12 and refuses. An internal validity audit found three further defects
> in this implementation. All are fixed; the report and certificate above were deleted, and the
> procedure description that follows is retained as history. What is still true: the
> construction is sound, and the corrected procedure has issued a Tier-3 certificate on this
> corpus — once, at p=0.044 — and declined on the next run after a provenance fix perturbed
> the scores (p=0.070). At 30 calibration documents Tier-3 is *reachable but not stable*;
> the shipped photos certificate is Tier-1.

**Two honest observations about the selection rule.** The obvious first rule — "the most
permissive fit threshold whose fit risk ≤ α" — failed every synthetic good-regime test: it lands
λ* on the boundary where true risk ≈ α, so the test has no room to reject. Yet on the real
photos corpus that same edge rule *did* certify, at λ*=0.9576 with **higher** coverage (99.5%,
observed risk 0.014; `reports/tier3/hard-photos-edge-rule-*`), because the corpus is unusually
clean at high confidence. The p-minimiser trades coverage for margin and certifies far more
robustly across regimes; the edge rule maximises coverage when it happens to pass. **Both are
valid.** The p-minimiser ships, chosen on the synthetic evidence — and the rule is deliberately
*not* tuned on real test results, because tuning the selection rule against the very test
split that reports coverage would bias the published number (a meta-level snoop, even though it
would not invalidate any single bound).

**CORD still refuses Tier-3**, and now says exactly why from both routes: with line items
present the δ is split (0.025 per certificate) and deff is 2.50, so the selected λ*'s single
test does not clear 0.025. CORD remains honestly Tier-1 (0.9173). More calibration documents
are the remedy there, not a procedure change.

**The product consequence is a real, sellable choice, not a footnote.** On the same corpus a
client can take **Tier-1** (expectation bound: 99.8% of fields auto-accepted, observed risk
0.011) or **Tier-3** (PAC bound P(risk>α)≤δ: 76.6% auto-accepted, observed risk 0.006). The ~23
points of coverage between them is the *measured* price of turning "expected" into "guaranteed
with probability ≥ 95%". The codebase's own line — "the gap between Tier 1 and Tier 3 is the
honesty of the claim" — is now a number a CFO can read.

## D-32 · The instrument charged the model for a full stop — found by a property test

A hypothesis idempotence test (`normalise(normalise(x)) == normalise(x)`) failed on `None.`:
it normalised to the string `"none"`, which then normalised to ABSENT. The cause was ordering —
absent and boolean tokens were matched *before* terminal punctuation was stripped — and the
consequence was a scoring defect: a prediction of `None.` against a gold of `None` counted as
**wrong**, and `Yes.` was not a boolean. Third instance of the same class (D-26, D-28): the
measuring instrument reporting its own blindness as the model's error, always in the
pessimistic direction.

Fixed in `_base_clean` and the boolean branch (spec `4250bb3146941889` → `75fa10e0ebd5e84c`),
every published number re-run. Real strings ending in a period are untouched. The
property-based suite that found it (~90 tests, D-31's Monte-Carlo among them) now runs in CI,
and the two strict-xfail markers that tracked this defect became ordinary passing tests.

## D-33 · A certificate is a claim about one population — so the population is published with it

The categorical evidence-mix gate (D-09) catches a scanner appearing in a native-PDF pipeline.
It does not catch a new vendor, a new language, or a slow decline in scan quality — shifts that
move the fused-score distribution while every page still says `ocr`. A statistical audit called
this the single biggest threat to the bound holding on a client's future documents, and it was
right: the threshold would keep being applied while the scores beneath it moved, and the
published risk bound would silently stop describing what was being auto-accepted.

`ledger.drift` measures the shift directly. The **reference** is the fused-score distribution of
the calibration *threshold* split — precisely the population the scalar certificate was earned
on — and it is written beside the certificate (`<schema_id>.scores.json`) in the same publish
step, carrying the certificate's id, so the two can never be paired wrongly. A live batch is
compared to it with PSI on a fixed 20-bin grid (and two-sample KS as a bin-free second view).
The PSI thresholds are the conventional ones and are **pre-registered in code** (warn ≥ 0.10,
shifted ≥ 0.20): a batch may never be judged against a line drawn after looking at it.

Three deliberate choices. *Batch, not document:* drift is a property of a distribution, so the
verdict is per batch and the honest response to "shifted" is to route the batch to review and
re-calibrate on labelled samples of it — never to nudge the threshold. *Inconclusive is not a
pass:* below 30 scores on either side the monitor refuses to judge, and `certificate_applies`
is false. *Heuristic, stated as such:* PSI/KS are distribution-free heuristics, and the verdict
says so in its own words; the guarantee lives in the certificate, the monitor only says whether
the certificate is still talking about the documents in front of it.

`ledger drift --reference certs/<id>.scores.json --results <batch>` exits 3 when the
certificate must not be applied, so a pipeline cannot ignore it. Wiring the same verdict into
the HTTP service is the engagement deliverable that follows.

## D-34 · The PAC bound was audited by an adversary and found wanting in four places — fixed, and the certificate withdrawn

D-31 shipped a Learn-then-Test Tier-3 certificate on the strength of ten tests and a 400-run
Monte-Carlo. An internal validity audit
was then set loose on the *implementation* with the product's own threat model — a photo read
confidently and wrongly throughout — and its verdict was **not valid as shipped**:

| | Defect | Effect | Fix |
|---|---|---|---|
| F1 | `k_eff = round(errors/deff)` rounded the deflated error count **down** (banker's rounding sends 0.5 to 0). | The D-31 certificate existed only because 2/1.64 → 1; ceil gives p=0.12. | `math.ceil` on every error count; floor stays on the trial count — the one consistent conservative pairing. |
| F2 | The design effect was estimated on the **whole** threshold split but applied to the **accepted** subset. | Diluted whenever error correlation depends on confidence; false certification **17%** at δ=5% in a rare-bad-document regime (11.6% even where every certificate is wrong). | `deff` is measured on the accepted fields at λ* — still a thresh-only statistic, no leak. Audited at ≤ 1.9% in every regime. The zero-error fallback (mean cluster size) is what makes the rare regime refuse. |
| F3 | The thresh-split `deff` was passed into *selection*, so λ* depended on thresh labels through a nuisance estimate. | Flipping one thresh document's labels moved λ* in 48–76% of trials; the repo's global-flip leak test could not see it. | Selection deflates by the **fit** split's own design effect. |
| F4 | After an LTT refusal, `calibrate()` ran the Holm search on the same split and certified on either. | Union of two level-δ tests: only valid at 2δ; Holm rescued 0.2–1.2% of trials. | With a fit split, LTT is the only Tier-3 procedure. The multiplicity diagnostic is quoted in a refusal for context, never re-tried. |

Three further findings are addressed as stated: the selection rule is frozen as `ltt_pmin_v1`
(recorded in every diagnostic) and no alternative rule will be run against a real threshold
split without pre-registration here first (F5); the per-field calibration outcomes now travel
with every report so a certificate can be recomputed from the committed artifact alone (F7);
and the certificate says what its bound is exact *under* — field-exchangeability — and that
under within-document clustering the deflated binomial is a plug-in approximation whose size
was audited, not proven (F8). F6, the Monte-Carlo regimes in CI, is the remaining item.

**What the corrected procedure then said.** With F1–F4 applied the photos corpus still
certified Tier-3, at λ*=0.9576 (the near-everything threshold: 209 of 210 fields accepted,
3 errors, accepted-subset deff 1.64, n_eff 127, **p=0.044**). That number is thin, and the
next benchmark showed how thin: the provenance fixes of D-36 changed a handful of confidence
scores, the fitted model moved, λ* moved to 0.9683, and the single test came back **p=0.070 >
0.05**. The engine fell back — labelled, as it must — to Tier-1 (τ=0.9592, coverage 99.8%,
observed test risk 0.0134, STP 93.8%), and the refusal is now written on that certificate:
*"Tier 3 was attempted first and declined … p=0.06995 vs delta=0.05"*. CORD declines at
p=0.19 (143 accepted, 0 errors, zero-error deff 4.47 → n_eff 32, against δ/2=0.025) and stays
Tier-1 (τ=0.9183, coverage 99.4%, observed test risk 0.0270).

**The decision.** No Tier-3 claim ships on either corpus. The claim that ships is the true one:
two certificate tiers exist, Tier-3 is attempted first and is issued only when the client's
calibration data supports it, and the fallback is labelled and carries the reason. The design
document's own estimate — P(certify) is a coin flip at ~150 accepted fields — was correct, and
the remedy is calibration data (of the order of 60–100 documents for a corpus like photos),
not a procedure change. That is the honest price of a document-level guarantee, and it goes
in a statement of work as a requirement rather than in a headline as a result. The earlier certificate and
its reports (`reports/tier3/`) were deleted rather than annotated: an artifact that would not
issue under the corrected code should not be findable as evidence.

## D-35 · A certificate names the model it was calibrated against, and the engine refuses any other

The live drift check on the calibration corpus itself returned **shifted (PSI 3.5)**. Nothing
had drifted: the batch had been scored with the prior weights because the fitted model was
never published beside the certificate, so the service was applying a threshold chosen on one
score distribution to scores from another. Every coverage and risk figure on that certificate
described nothing about what was being auto-accepted — the exact failure the certificate
exists to rule out, produced by the deployment rather than the statistics.

The certificate now carries `confidence_model_hash` (a hash of the fitted weights, bias and
feature names), `ledger bench --publish-certs` writes `<schema_id>.model.json` beside
`<schema_id>.json` and `<schema_id>.scores.json`, `ledger extract --certificate` picks the
sibling up by default, and `SchemaRegistry` drops a certificate whose model file is missing.
The engine is the last line: it **admits** a certificate only when its schema version, its
normalisation spec hash and — for scalars — its model hash all equal what the engine will
actually run with; otherwise it serves `UNCALIBRATED`, records `CERTIFICATE REFUSED: …` with
the reason on every result, and auto-accepts nothing. A legacy certificate with no model hash
is refused too: a threshold with no named scoring function is a number with no meaning
attached. Row certificates are bound to schema and spec but not to the model, because row
confidence is a fixed formula.

Publishing also **withdraws** what a run did not re-issue: a line-item certificate left on disk
after the run that would have replaced it refused was the stale-threshold failure in a
different coat. The withdrawal is printed, and a scalar certificate cannot be published without
its model at all.

## D-36 · Provenance is a whole printed thing — boundary rules for the anchor, and three guards

A full code review found four ways a value could earn an *exact* or *normalised* anchor
without being printed on the page as such, each of them a confident-wrong path:

- **Fragments.** `123` matched inside `5123`; `368.00` matched inside `1,368.00`. The exact tier
  now matches whole tokens only, treating a thousands or decimal separator between digits as
  part of the number, and counts occurrences by the same rule (uniqueness feeds the score).
- **The label check never saw the normalised hit.** The subtotal returned as the total without
  its thousands separator: the normalised tier found `1,140.00`, the label check searched the
  page for `1140.00`, found no line, and passed it. The check now runs on the text as printed.
- **Runs assembled across lines and columns.** Token n-grams followed reading order, so a value
  that appears nowhere could be built from the tail of one line and the head of the next, or
  from two table cells a column apart. Runs are now built over *adjacent* tokens only (same
  line, at most two glyph-heights apart); the text-only fallback, which has no geometry, is
  capped at four words.
- **Table rows skipped the scalar guards.** A row could auto-accept on a document outside the
  calibration population or after a failed extraction. Rows now live under the same rules.

Two smaller guards from the same review: a salvaged `{}` from the backend is a *failed*
extraction, not a document with no values (every required field had been reading as a
corroborated null); and a page whose text layer is one stray glyph is not a text layer — it is
rendered and OCR'd like a scan, and a value that anchors nowhere on it is *unverifiable*, not
invented (the Shadow Audit's invention verdict was charging scans for our own artefact).

These are corrections to the instrument, and they moved the numbers in the direction such
corrections should: photos straight-through 95.3% → 93.8% (a few fragment matches now go to
review), observed risk 0.0112 → 0.0134; CORD coverage 99.6% → 99.4%, risk 0.0250 → 0.0270.
Field exact match and false invention are unchanged. The regression baseline was moved to the
corrected run with this record as the reason; the gate's 0.03 tolerance would have passed the
change, but a baseline that predates a known instrument fix is not a baseline.


## D-37 · A certificate is valid only for the exact configuration it names

D-35 bound a certificate to the scoring model's weights. It left the extraction itself
unbound: the engine checked schema version, normalisation spec and weights, and nothing about
which language model produced the readings, which prompts it was given, or which switches were
on. Measured on 2026-12-15: a cached `claude-sonnet-5` transcript relabelled as
`claude-sonnet-5-5`, `claude-opus-5-5` or a nonexistent model id auto-accepted 21 of 35 fields
under the `claude-sonnet-5` certificate, with no refusal. The mapper model was not recorded on
the certificate at all, and the `DocumentResult` docstring claimed prompt versions were
recorded when they were not.

A certificate now carries `binding` (`ledger.binding.extraction_binding`): binding version,
backend, requested hunter and mapper model ids, `prompt_hash`, and the switches that move
scores (second reading, fast path, DPI, OCR, number of worked examples, field priors). The
prompt hash covers everything Ledger sends to the model apart from the document: both system
prompts, the rendered per-schema instructions, the worked examples' content, the JSON schema,
and how pages are assembled (native PDF or rasterised, the page cap). It reads the prompts from
`ledger.extract` when it runs, as the call does, so what is hashed is what is sent. Settings
with no effect bind to None (the mapper model and the fast path when the mapper is off), so they
cannot void a certificate. The engine admits a certificate only if its binding equals the
running configuration key by key. A difference names every differing key. A certificate with no
binding is refused with "Re-issue needed". Every result records the configuration.

Admission compares requested ids, and a request is not evidence of which model answered. So
each backend now reports the model that served each call (`BackendResult.reported_model`:
`modelUsage` on the Claude CLI, never its `init` event, which echoes the argument; the API's
`response.model` on the SDK). The transcript cache stores it. It is never back-filled for old
entries: that would be a guess posing as a measurement. Calibration records the reported ids per
role (`reported_models`), and each document is checked against them. A call reporting another
model, or reporting none when the certificate pinned some, takes the document out of the
certificate: every field goes to review, and the line-item rows are checked against their own
certificate. A certificate issued from transcripts that never recorded a report pins nothing
and says so in its flags. For those, the engine can check only the requested id: a call
reporting a different model is out.

Two things are deliberately not bound:
- The backend's own version (`claude-code 2.1.x`) is recorded on every call but not bound.
  Claude Code updates itself every few days, and voiding every certificate on each update would
  make certificates useless rather than safe.
- The Claude CLI reports the canonical name it was asked for, not a dated snapshot. A change
  behind that name is not visible here.

Drift monitoring is the defence for both.

Not covered by the prompt hash: what the Claude CLI adds to each call. Measured on 2026-12-15
with Claude Code 2.1.347 signed in to a subscription, the CLI sends the account email, the
date, a line naming the model and environment details (the working folder's path and git
status, the platform, the shell, the OS version) on every call. It also sends the user's
`~/.claude/CLAUDE.md`, notices from the user's settings, and the Claude Code memory index for
the working folder when one exists. A `CLAUDE.md` in the working folder was not loaded in the
first tests that day; after the CLI was reinstalled later the same day, still reporting
2.1.347, it was, and so was a `CLAUDE.local.md` (D-38). In
tests that day, `--setting-sources ""` with `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` kept out the
user's CLAUDE.md, the notices and the memory index. The email, the date and the environment
details stayed, and `--bare` breaks subscription sign-in. The calibration calls behind the
published certificates were recorded on 2026-08-25 and 2026-08-26, before the repository's
memory folder held any file and while `~/.claude/CLAUDE.md` was empty. The cache does not
record what else that version of the CLI added.

The two published certificates were re-issued by cached replay with model calls blocked. Their
numbers are unchanged (`certs/superseded/README.md`). A certificate id is a hash of its fields,
and the new fields are left out of it while empty, so a pre-0.1.1 certificate keeps the id
printed in its file and in the reports that cite it.

## D-38 · Each Claude CLI call runs isolated from the operator's Claude Code context

D-37 left a gap it named: the prompt hash covers what Ledger sends, and the Claude CLI added the
operator's own context to every call. Measured on 2026-12-15 with Claude Code 2.1.347 signed in
to a subscription, a call made the 0.1.1 way carried the user's `~/.claude/CLAUDE.md`, notices
from the user's settings, the Claude Code memory index for the working folder when one existed
and, after the CLI was reinstalled later that day, the working folder's `CLAUDE.md` and
`CLAUDE.local.md`. A certificate calibrated from one folder could therefore be applied to calls
carrying a different operator's instructions.

Each call now runs with four things in place (`ledger.backends`):
- `--setting-sources ""`: no user, project or local settings. This is what keeps the CLAUDE.md
  files out, the user's and the project's, as well as the settings notices. The CLI reads
  CLAUDE.md files from the working folder and every folder above it. Measured on 2026-12-15
  with 2.1.347: without the flag, a `CLAUDE.md` and a `CLAUDE.local.md` were loaded from the
  working folder (1,089 input tokens) and from the folder above it (1,094); with it, from
  neither (578 and 582).
- `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`: no memory index.
- An environment allowlist (`CLI_ENV_ALLOWLIST`), not the parent's environment minus one key.
  Whatever launched Ledger (a shell, a Claude Code session, the plugin host) can carry
  `CLAUDE_CODE_*` and session variables. Sign-in needed only `PATH` and `HOME`; every other
  entry has its reason beside it, and `ANTHROPIC_API_KEY` stays out (it would bill a key
  instead of the subscription).
- An empty working folder that Ledger owns: `cli-context` in Ledger's data folder
  (`LEDGER_DATA_DIR`, else `CLAUDE_PLUGIN_DATA`, else the platform's per-user data folder),
  never the folder Ledger was started from. It is created with mode 0700, a symbolic link or a
  folder owned by another user is refused, and a call refuses to start if the folder holds
  anything. This is a second guard, for any file the CLI reads from its working folder that
  the flag does not cover. The folder is the same for every call, so the folder path in the
  CLI's environment block does not vary between calls.

`scripts/check_cli_isolation.py` checks this against the real CLI. It needs a positive
control: the echo must name the folder the call ran in, or a missing marker could mean only
that the model left part of its context out of the echo. A second call puts Ledger's data
folder inside a folder holding a canary `CLAUDE.md` and `CLAUDE.local.md`, directly above the
folder the call runs in, so the script fails if the flag stops keeping them out. On 2026-12-15
both calls passed, at 578 and 583 input tokens, against 1,084 for the same call made the 0.1.1
way.

What the CLI still adds cannot be removed on a subscription: the account email, the date, a
line naming the model, and environment details (the folder path, the platform, the shell, the
OS version). `--bare` and `CLAUDE_CODE_SIMPLE=1` would remove more, and both break subscription
sign-in. They are stated as a limit.

`context_isolation` (now 1) is bound twice. It is part of the transcript cache key when it is
not zero, so an isolated call is never answered from a transcript recorded without isolation,
while keys written before keep their old value and their entries stay readable. And it is a key
of the certificate binding (binding version 2), so a certificate calibrated before isolation is
refused with that reason. Both published certificates are refused on these grounds and left
unchanged, because editing them would change their ids. They were calibrated before Ledger
isolated its calls. When those calls were recorded, the Claude Code memory index did not exist
and `~/.claude/CLAUDE.md` was empty, but not everything the August CLI added was recorded. No
exception is made for them: an exception argued from evidence costs more to keep correct than
a few days in which every field goes to review.

## D-39 · A native-text certificate set, chosen by the evidence check, and a run that stops on a non-answer

Both published certificates were calibrated on OCR'd pages, and the engine refuses any page kind
a certificate has not seen, so a native-text PDF is never auto-accepted. The P2 pre-registration
(`docs/preregistration/P2-native-invoices.md`) calibrates a separate certificate on native-text
invoices. Two certificates for one schema need a rule for which one reads a document.

The rule is the evidence check itself. `engine.evidence_gap(evidence_mix, ingested)` returns the
page kinds of a document that a calibration never saw; the engine refuses a certificate for a
document when it is not empty. The service (`SchemaRegistry.certificate_set`) reads a document
under the native set only when the gap against the native certificate is empty, and under the
default set otherwise. The choice of set and the refusal therefore come from one function and
cannot disagree. A document with native and OCR'd pages has a gap against both certificates
now published or planned, so it falls to the default set and is refused there. A certificate is
loaded into the native set only when its evidence mix is native pages alone, and publishing
enforces the same rule from the other side: a folder named `native` takes only a native-only
calibration, and a native-only calibration is refused anywhere else, before any file is written
or withdrawn.

Each certificate's guarantee is for its own population. The two populations are disjoint (a
document is native-only or it is not), so no document is covered by both. The guarantee is
per population, the structure of Mondrian (per-group) calibration, and it says nothing about a
mixture of the two.

A benchmark run now stops when a call gets no answer. Scored as a wrong reading, a timeout or a
usage-limit refusal would put the backend's outage into the threshold; dropped, it would leave
a calibration on whichever documents happened to succeed. Stopping loses no answered call:
each one replays from the transcript cache. An answer that arrived but could not be parsed
is different: it is the extractor's behaviour on that document, the production engine meets it
too, and it is scored.


## D-40 · The Claude Code plugin reports the engine's refusals and adds none of its own

`plugin/` packages Ledger as a Claude Code plugin, `ledger-extract`. Three choices shape it.

**The server starts before anything is installed.** The MCP server uses only the Python
standard library. Until setup has run, every tool still answers, and the ones that need Ledger
say to run `/ledger-setup`. Setup is split in two. `ledger_check` is read-only and changes
nothing. `ledger_install` puts Ledger in a private environment in the plugin's data folder,
and Claude Code asks the user before it runs. It installs one file: the wheel attached to the
GitHub release, which must match the SHA-256 the plugin pins. Dependencies come from
`plugin/server/requirements.lock`, each pinned by hash. The pin is written at release time
(`docs/RELEASING.md`), so a build without one refuses to install.

**Certification stays in the engine.** The plugin calls `ledger extract --certificate-dir` on
the certificates bundled with its version. The engine still refuses everything it refused
before: a served model the certificate was not calibrated on (D-35), a configuration that
differs from the binding (D-37), a certificate from before isolation (D-38), and a page kind
the certificate never saw (D-39). The plugin passes each reason through and refuses nothing of
its own. The one thing it adds is a warning when the Claude Code version differs from the one
the certificate's calibration ran on, naming both versions. That stays a warning: the binding
and the P2 pre-registration do not include the CLI version, so refusing on it would change the
procedure after it was registered. Hunter and Mapper ids come from the certificate's binding
and are not user settings, because any other id voids the certificate.

**The plugin keeps to its data folder.** Transcripts are cached in `${CLAUDE_PLUGIN_DATA}/cache`
(owner-only, git-ignored), never in the user's project. Entries older than `retention_days`
(7 by default) are deleted when the server starts, and the `cache` setting turns caching off.
`ledger_purge` resolves real paths, refuses a cache folder that is a link or resolves outside
the data folder, and never follows a link inside it. A result file is written only to a path
that does not exist, opened with exclusive create.

The listing states each bundled certificate exactly: its tier and what the tier means, α, δ,
the corpus it was calibrated on, and that no held-out test has run under it. It states CORD
line items as not certified. The display name leaves out "certified", and that is revisited
only after a stage-2 held-out test has run under a bundled certificate and its result is
published.
