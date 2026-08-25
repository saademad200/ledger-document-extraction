# BRAINSTORM — what "elite" means here, and how this product dies

**Date:** 2026-08-25 · **Status:** Step B complete · **Inputs:** `docs/RESEARCH.md` (verified), live probes (verified)

Evidence tags: **[V]** verified in source/probe · **[I]** inferred · **[A]** assumed, unchecked.

---

## Conclusion first

**Ledger is not an extractor. It is a risk controller that happens to extract.**

The headline metric is not accuracy. It is **coverage at fixed risk**: *what fraction of fields can be
auto-accepted while guaranteeing the error rate among accepted fields stays under α.* Accuracy is the
lever that moves coverage, not the thing we sell.

Three consequences that change what gets built, in order of how much they change it:

1. The benchmark harness measures **coverage at fixed risk**, and reports accuracy as an input.
2. A schema with no labelled samples is **uncalibrated and says so** — it certifies nothing and routes
   everything to review. We ship the cold-start honestly instead of hiding it.
3. We report **document-level straight-through rate alongside field-level coverage**, because the buyer's
   unit is the document and the two numbers differ by a lot (§3.1). Reporting only the flattering one is
   how an honest measurement becomes a false claim.

---

## 1. Diverge — three framings of what this product is

### Framing A — Ledger is an **extractor**. Compete on accuracy.
"We read documents better than the alternatives."

**Why it fails.** It is a race against PaddleOCR-VL, Textract and Azure DI, all backed by GPU fleets and
dedicated research teams **[V:** OmniDocBench 96.33% for PaddleOCR-VL-1.6**]**. A solo engineer with
prompt engineering does not win a raw accuracy race, and the published 49.0% claude-sonnet-5 CORD number
**[V]** says the naive ceiling is not ours to move far by prompting alone. Worse, the claim is unfalsifiable
in a sales conversation — every vendor says "99% accurate" and no buyer can check.

### Framing B — Ledger is a **risk controller**. Compete on knowing what we don't know.
"Of the fields we auto-accept, at most α are wrong — certified, not marketed."

**Why it wins.** Objectively checkable. Directly answers the buyer's actual question ("how many invoices
must a human still touch?"). The incumbents market 90–95% straight-through processing **[V]** with no
statistical guarantee behind it, so a certified bound is a strictly stronger claim than anything they make.
And it is a **statistical** moat, not a model moat.

### Framing C — Ledger is a **delivery moat**. Compete on time-to-new-document-type.
"Your new document type is live in two hours, because a new job is a schema, not code."

**Why it is real but not the spine.** This is the genuine Upwork business value and the reason to build the
engine at all. But it cannot be *proven* to a client in a benchmark — "we were fast" is a claim about us,
not about the product — so it cannot carry the showcase.

### Converge

**B is the spine. C is the business model. A is a component of B.**

The Catalog listing and portfolio tile sell C (fast, config-driven delivery). The thing that makes C
credible rather than a boast is B (a certified number). A is not abandoned — it is *re-purposed*: because
coverage at fixed risk rises steeply with base accuracy **[V:** hard regime CORD 49.0% correct → 0.171
certified coverage; FUNSD 67.6% → 0.280; XFUND-de 77.1% → 0.427**]**, every point of extraction accuracy
buys certified coverage. Accuracy work is the *lever*, coverage is the *dial we report*.

**Sequencing consequence — this is the one that reorders the WBS:** maximise base accuracy **first**, then
calibrate. Calibrating a weak extractor produces an honest but embarrassing number (17% coverage), and the
temptation at that point is to loosen the guarantee. Get the base number up, and the certified number
follows without touching the statistics.

### The inversion test

*What would have to be true for Framing A to be right?* That extraction accuracy is the binding constraint
on the buyer. It is not — a 95%-accurate extractor with no confidence signal still requires a human to
check **every** field, because you cannot tell which 5% are wrong. **Accuracy without selectivity delivers
zero labour saving.** That single sentence is the product thesis.

*And if models become perfect?* Framing B survives — a perfect model still has to *prove* it read this
particular document correctly, and the auditor still asks why an invoice was posted. Framing A evaporates.
Framing B is the framing that is robust to the thing most likely to happen next.

---

## 2. Change the unit — the finding that would have caused a client dispute

**[I, high confidence]** Everyone in this space measures **per field**. The buyer's unit is the **document**.

A document is straight-through only if **every required field** is auto-accepted. If a schema has *k*
required fields and field-level coverage is *c*, document-level straight-through is bounded far below *c* —
even under generous correlation assumptions. At *c*=0.85 with 10 required fields, document STP lands
somewhere between roughly 0.20 (independent) and 0.85 (perfectly correlated); the true value depends on the
within-document clustering the literature already measured as a design effect of **1.84–2.45** **[V]**,
which tells us errors *are* correlated within a document — so the truth sits above the independent bound but
well below the field number.

**Why it matters:** report field coverage 0.85 to a client and they hear "85% of my invoices post
themselves." When it turns out to be 40%, that is a fixed-price dispute, and the owner's name is on it.

**Design answer:** the accuracy report always shows **both**, side by side, in one table, with the number of
required fields stated. Document STP is measured directly on the benchmark, never derived from field
coverage by a formula. Non-negotiable — it goes in the report template, not in a guideline.

---

## 3. Who is absent

Walking each role through the flow surfaced two that no part of the original brief covers.

| Role | Needs | Covered? |
|---|---|---|
| Client / buyer | Fewer documents touched by humans | ✅ the whole thesis |
| **Reviewer** | The flagged field **highlighted on the page**, keyboard-first, no hunting | ⚠️ implied, must be explicit — this is why provenance is load-bearing, not a nice-to-have |
| **Auditor / compliance** | *"Why did you post this invoice, 18 months ago?"* | ❌ **absent** |
| **Data subject (GDPR)** | Documents contain personal data; our review store **retains it** | ❌ **absent** |
| Integrator | Stable output contract, idempotency, re-run safety | ⚠️ implied |

**Design answers:**
- **Auditor** → every extraction writes an append-only record: input hash, schema version, prompt version,
  model id, backend, per-field value + confidence + provenance + accept/review decision + the threshold and
  calibration-run id that produced that decision. A decision you cannot reconstruct is a decision you cannot
  defend.
- **Data subject** → local-only by default; document bytes never logged; a documented retention window and a
  **purge path** that removes a document and its extractions by id. PII handling is in the brief as a
  constraint; the *erasure* half is the part that gets forgotten and is the part regulators ask about.

---

## 4. The state machine nobody draws

`received → rendered → extracted → validated → scored → (auto_accepted | in_review) → corrected → exported`

Plus the states that actually cause bugs: `render_failed`, `unreadable`, `partial` (some pages failed),
**`superseded`** (re-extracted under a new prompt/schema version), `purged`.

**`superseded` is the one that bites.** Re-run the corpus with an improved prompt and every prior human
correction is orphaned — the engine that "learns from corrections" silently forgets them, which is the exact
opposite of the claim.

**Design answer:** corrections are keyed to **(document_id, field_path)**, never to an extraction run. They
survive re-extraction, and a re-run is scored against them. This also makes corrections a growing
ground-truth corpus for free — the engine genuinely improves with use instead of merely claiming to.

---

## 5. 1× and 100×

**1× — the cold start.** A brand-new client schema has **zero** labelled documents, therefore no calibration
set, therefore **no valid threshold and nothing certifiable**. Every vendor has this problem; the marketed
ones paper over it with a default confidence threshold that guarantees nothing.

**Design answer (a differentiator disguised as an admission):** a schema is `UNCALIBRATED` until it has a
calibration set, and the engine **says so on every output**. In that state it routes everything to review,
and tells the client exactly how many labelled documents it needs to certify at their chosen α. This turns
an awkward gap into the reason the client supplies samples — which is also what makes the *next* delivery
faster. Honest, and commercially better than the lie.

**100× — cost and quota.** Hunter+Mapper doubles per-document calls before tables multiply it further.
Design answers: native-text fast-path (skip the second call when the text layer is present and the anchor
check clears with margin), cheap model for the Mapper pass, prompt caching on the stable schema/system
prefix, Batch API on the SDK backend (50%), and **cost per 1,000 documents measured and published** rather
than projected. Quota is a real consumable — the benchmark must be resumable and cached.

---

## 6. How this product dies — ranked by cost of being wrong

Each with the design answer that must exist in the architecture. **The first three are the ones that end the
product; the rest merely damage it.**

### D1 — Confident-wrong on an absent field ☠️ *deadliest*
Asked for `purchase_order_number` on a document that has none, the model returns a plausible one with high
confidence. This is the Hunter failure mode named in the literature **[V]** and the single most likely way a
client discovers we cannot be trusted.

**Answer — four independent defences, because one is not enough:**
1. **Anchor check.** The value must appear in the page's own text (native layer or OCR tokens). A value
   appearing nowhere on the page it was allegedly read from is a hallucination, detected deterministically,
   with no model call. **[V:** probes showed model citations return empty, so we compute provenance
   ourselves — which is why this defence exists at all**]**
2. **Hunter/Mapper asymmetry.** Absence is exactly where the two biases diverge — Hunter invents, Mapper
   returns null. `Hunter=value, Mapper=null` is the highest-signal disagreement pattern available to us.
3. **Explicit absence in the schema.** Nullable fields with an explicit "not present" path, so returning
   nothing is a first-class answer rather than a failure the model routes around.
4. **Absence is measured separately** in the benchmark. Precision on present fields and false-invention rate
   on absent fields are different numbers; a corpus with few absent fields hides the failure entirely.

### D2 — The accuracy number is inflated ☠️
Few-shot examples leak from the test set; or the normalisation spec is tuned *after* seeing results, which is
the same sin wearing a lab coat. My own organisational memory records three campaigns lost to an unverified
measuring instrument — this is the recurring institutional failure and it must be designed against in code.

**Answer:**
- Splits by **document hash**, committed **before** the first run.
- The few-shot pool lives in a `train/` split the eval harness **cannot read** — enforced by the loader, not
  by policy. A policy is a suggestion; a loader that refuses is a guarantee.
- Normalisation spec **pre-registered and hashed**; the hash goes in the report. Changing it after a run is
  visible.
- **Pre-registered kill criteria** written down before the first measurement (house style, and it works).
- CI runs the benchmark on `test/` only and fails on regression.

### D3 — Validation rules certify a wrong extraction ☠️
`subtotal + VAT = total` all check out — because all three were read from the wrong column. The arithmetic
is self-consistent and completely wrong. This is seductive precisely because it *feels* like proof.

**Answer:** validation is a **signal**, never proof — its contribution to the fused score is capped, and it
can never alone push a field over the accept threshold. Add a **spatial coherence check** (anchors for
related fields should be plausibly co-located in reading order). And **measure the conditional error rate of
validated-but-wrong fields on the benchmark and publish it.** If validation-passing fields are wrong 3% of
the time, that number belongs in the report, not in a footnote.

### D4 — Unit mismatch: field coverage read as document STP
See §2. **Answer:** both numbers, one table, always.

### D5 — Calibration transfers where it must not
A threshold calibrated on CORD receipts means nothing on the client's vendor invoices. Shipping a
CORD-calibrated threshold as a client guarantee would be the most damaging thing in this document.

**Answer:** calibration is **per-schema, per-deployment**. The engine refuses to emit a certified claim on a
corpus it was not calibrated on; it monitors score-distribution drift and **de-certifies itself** when the
input distribution moves. The certificate names the calibration run it came from.

### D6 — Cost blowup at volume
**Answer:** fast-path, model tiering, prompt caching, batch, measured cost/1,000 docs. §5.

### D7 — Table and line-item mangling
Row misalignment shifts values between columns while totals still validate.
**Answer:** row-level anchoring, per-row arithmetic checks (qty × unit price = line total), row-count
reconciliation against the rendered page, and line items scored as their own field class in the benchmark.

### D8 — It becomes a demo with excellent documentation
**[V]** My organisational memory records exactly this: 295,118 bytes of markdown against 826 bytes of
submitted artifact. Rich process docs plus a thin artifact means the process has detached from the thing.
**Answer:** every WBS phase exits on a **number produced by running code**, never on a document. The
benchmark runs in CI from the first implementation commit. If docs outgrow tested code, that is a defect.

### D9 — Quota exhaustion mid-benchmark
**Answer:** content-addressed transcript cache, resumable/checkpointed benchmark runs, cheap model for
wiring smoke tests, real model only for numbers that ship.

### D10 — PII leak
**Answer:** local-only default, no document content in logs, redaction option, documented retention + purge.

### D11 — Tie-mass collapse silently destroys certification
**[V]** Distinct fused score values fell 1,702 → 257 when one signal died, and certified coverage collapsed
0.030 → 0.001 — *without an error being raised*.
**Answer:** the fused score must be continuous; distinct-value count is a monitored health metric with a CI
assertion. A signal that dies must fail loudly rather than quietly degrade the guarantee.

### D12 — Determinism claimed but absent
The CLI backend has no temperature/seed control **[V, probed]**. Any "temperature=0, reproducible" claim
would be false.
**Answer:** reproducibility comes from the transcript cache, and provenance records
`sampling_control: none`. State the limit rather than implying control we do not have.

---

## 7. What makes this *elite* rather than good

Elite in this domain is not a higher F1. It is:

1. **A number that survives an adversary.** Anyone can report accuracy. Almost nobody reports the accuracy of
   their own confidence, or hands you the recipe to reproduce it.
2. **Refusing to answer when it should refuse.** The uncalibrated state, drift de-certification, and explicit
   absence handling are all the product declining to bluff. That is the rarest property in this market.
3. **Provenance that cannot be hallucinated** — deterministic anchoring, not model self-report.
4. **Cheaper by an order of magnitude, and the cost is measured** — no paid OCR anywhere in the path.
5. **A new document type in hours, because a job is a schema.**

---

## 8. Open questions — surfaced, not silently resolved

- **Q1 — target α.** 0.05 is the natural default for finance. It is a client-facing knob, so it is
  configurable with 0.05 as the shipped default. *Decided, taking the sensible default rather than asking.*
- **Q2 — how many labelled documents to leave `UNCALIBRATED`?** Depends on α, δ and base accuracy. **Not
  assumed** — computed in the accuracy spec and validated empirically by subsampling the benchmark
  calibration split. This is the number a client will ask for first, so it must be measured, not guessed.
- **Q3 — Tesseract head-to-head needs `sudo apt install tesseract-ocr`.** Owner action, one minute, blocks
  only the comparison, not the engine.

## 9. Conflicts requiring a decision — none

No two design goals here are in genuine conflict. The apparent one — *certified coverage will look low* —
resolves through sequencing (raise base accuracy first, §1), not through weakening the guarantee. If the
number is still low after the accuracy work, **we publish it and narrow the claim.** That decision is made
now, in advance, while it is cheap to make honestly.
