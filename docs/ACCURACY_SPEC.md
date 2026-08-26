# ACCURACY SPEC — pre-registered

**Date:** 2026-08-25 · **Status:** FROZEN before the first measurement

This document is written **before** any accuracy number exists. That ordering is the point: a
normalisation rule chosen after seeing results is a tuned result, not a measurement. Kill criteria are
pre-registered for the same reason.

Any change to §2 or §3 after the first published run must be recorded in `CHANGELOG.md` with the old and new
`spec_hash`, and every affected number re-run. The hash is emitted in every report.

---

## 1. What we measure

| Metric | Definition | Role |
|---|---|---|
| **Field exact match** | normalised predicted == normalised gold, over all gold fields | input |
| **Field precision / recall** | per field type | diagnostic |
| **False-invention rate** | fraction of *absent* gold fields where a value was returned | **safety** |
| **Coverage @ risk α** | fraction of fields auto-accepted, s.t. error among accepted ≤ α | **headline** |
| **Document STP @ risk α** | fraction of docs where *every required field* is auto-accepted | **headline** |
| **Selective risk** | observed error rate among accepted fields | verification |
| **Calibration curve / ECE** | predicted confidence vs observed correctness | verification |
| **Validated-but-wrong rate** | error rate among fields that passed all validation rules | **honesty** |
| **Cost / 1,000 docs** | measured, all four usage fields | commercial |
| **Latency p50/p95** | per document | commercial |

Two headline numbers, always reported together (`BRAINSTORM.md` §2). Field coverage alone reads as document
STP to a buyer and it is not; publishing only the flattering one is how an honest measurement becomes a
false claim.

---

## 2. Normalisation spec (FROZEN)

Applied identically to prediction and gold, and to anchor matching. Order matters and is as listed.

1. Unicode NFKC; strip zero-width; collapse internal whitespace to one space; trim.
2. `null`, `""`, `"-"`, `"N/A"`, `"n/a"`, `"none"` → **absent**.
3. **Numeric** (field typed `number`/`money`): strip currency symbols and codes, strip thousands separators
   (`,` `.` ` ` `'` when acting as grouping), normalise decimal separator to `.`, drop trailing zeros,
   `(123.00)` → `-123`. Compare as `Decimal`, exact. Ambiguous `1.234` (grouping vs decimal) resolves by
   the schema's `locale` hint, defaulting to `en` (`.` = decimal).
4. **Date** (typed `date`): parse to ISO `YYYY-MM-DD` using the schema's `date_order`
   (`DMY`|`MDY`|`YMD`, default `DMY`); unparseable → compare as string. **Two-digit years are not guessed** —
   they remain unparseable and count as a miss.
5. **String**: casefold; strip terminal punctuation `.,;:`; collapse repeated spaces.
   No stemming, no fuzzy matching, no edit-distance tolerance **at scoring time**.
6. **Enum**: casefold + exact match against the declared value set.

**Fuzzy matching exists only in `ledger.anchor`, never in scoring.** Anchoring may accept a fuzzy match to
*locate* a value on the page and record the match quality as a confidence signal; scoring is exact under
this spec. Conflating the two is how OCR-tolerant scoring inflates accuracy.

`spec_hash = sha256` of this section's canonical rule list, emitted in every report.

---

## 3. Splits and leakage control

Corpus split **by document**, deterministically, before any run:

```
split(doc) = "train" | "cal" | "test"   keyed on sha256(document_bytes)
             60% / 20% / 20%
```

| Split | Used for | May a prompt see it? |
|---|---|---|
| `train` | few-shot examples, prompt development | ✅ only source of few-shot |
| `cal` | confidence-score fitting **and** threshold selection, on **disjoint halves** | ❌ never in a prompt |
| `test` | headline numbers only | ❌ never in a prompt, never in fitting |

**Enforced in code, not in policy:**
- The few-shot loader accepts `train` only and raises on anything else.
- The benchmark loader refuses to construct a prompt containing a `test` document hash.
- Split assignment is content-hash-derived, so it is stable and independently recomputable — anyone can
  verify a document was in `test` without trusting our manifest.
- Split manifest hashes are committed and printed in every report.

**Calibration internal split:** `cal` is halved **by document** — `cal_fit` (score parameters) and
`cal_thresh` (threshold). Never the same fields for both.

---

## 4. Certification protocol

Reported at **α = 0.05, δ = 0.05** by default.

**Two certificates, and δ is split between them.** Scalar fields and line-item cells are
calibrated separately, against disjoint populations, because their error rates differ by
roughly an order of magnitude and one pooled threshold would be wrong for both. Disjointness
makes each certificate individually valid at δ — but document straight-through requires
**both** to hold, and by the union bound that conjunction is only valid at 2δ. So when both
certifications are attempted, each is calibrated at **δ/2**, and the joint guarantee holds at
the δ that was asked for. The split is decided by what was *attempted*, never by what
*succeeded*: choosing it after seeing the outcome is selective inference. See D-25.

**Line items are calibrated at ROW granularity**, where a row counts as correct only when
every cell in it is correct. Every cell in a row shares that row's confidence, so a per-cell
bound would claim an effective sample larger than the data by a factor of the column count —
the distinct-score gate below refuses exactly that. All-or-nothing is also the stricter
reading: it can only make measured accuracy look worse than per-cell scoring. See D-27.

- **Tier 1 (practical):** split add-one conformal.
  `τ = min{t : (1 + #err≥t) / (1 + #acc≥t) ≤ α}`. Guarantees `E[selective risk] ≤ α`.
- **Tier 3 (rigorous):** Learn-then-Test, exact binomial tail p-values, Holm step-down FWER at δ,
  cluster-corrected via `n_eff = n / design_effect` with the design effect **measured** on `cal`.

**Health gates — certification is refused, not degraded, if any fail:**
| Gate | Threshold |
|---|---|
| distinct fused score values on `cal_thresh` | ratio-based, scaled to the sample |
| `cal` documents | ≥ 30 (below this: `UNCALIBRATED`) |
| accepted fields at chosen τ | ≥ 50 |
| measured design effect | reported; > 3.0 flags the certificate |

A refused certificate leaves the schema `UNCALIBRATED`. There is no "best effort" certificate.

---

## 5. Pre-registered kill criteria

Written before the first run. If a criterion trips, the response is stated **now**, while it is cheap to be
honest.

| # | Criterion | Response if tripped |
|---|---|---|
| **K1** | Field exact match on `test` (clean native-text invoices, P1) **< 70%** | Extraction approach is wrong. Stop feature work; fix prompting/ingestion before anything else. |
| **K2** | Certified coverage @ α=0.05 **< 0.30** after P4 | Do **not** weaken α. Publish the number, narrow the marketing claim to the field types that do certify. |
| **K3** | Observed selective risk on `test` **exceeds α** | Certification is broken. Treat as a P0 defect; no claim ships until the protocol violation is found. |
| **K4** | False-invention rate on absent fields **> 5%** | The deadliest failure is live. Block release regardless of every other number. |
| **K5** | Ledger fails to beat Tesseract on the hard-case corpus | Publish the loss and drop the head-to-head claim. Do not re-pick the corpus. |
| **K6** | Validated-but-wrong rate **> 10%** | Validation is misleading users; cap its score contribution further and say so in the report. |
| **K8** | False-invention rate **> 5% in ANY field class** | Release blocker for that class. Added after CORD showed scalar 1.4% and line items 5.5% pooling to a passing 3.4% — a pooled rate lets a passing population carry a failing one. K4 is untouched: K8 is strictly harder, never a narrowing. |

**K8 status: TRIPPED on CORD** (line items, 5.5%, 11 of 199 absent cells). Disposition: the
tripped class carries no certificate, so nothing in it can auto-accept — every line-item row
routes to review and a required table blocks straight-through. The blocker therefore blocks
what the missing certificate already blocks, and does not block the scalar claim, which is a
separate population with its own certificate at 1.4%. This reasoning is written down rather
than left implicit because it is the shape of argument normally used to explain away an
inconvenient number; what makes it legitimate here is that the population separation is
mechanical and predates the result.
| **K7** | Cost/1,000 docs exceeds Textract's published per-page rate | The cost claim dies; report it. |

**K3 and K4 are release blockers.** The rest narrow the claim rather than blocking the release.

---

## 6. Corpora

| Corpus | Licence | Role |
|---|---|---|
| **CORD** | CC BY-SA 4.0 | Primary. Has a published claude-sonnet-5 baseline (**49.0%** field correctness) — a directly comparable anchor |
| **SROIE** | MIT | Secondary, scanned receipts |
| **DocILE** | MIT | Invoices, if size permits |
| **`hard/`** (self-made, owned) | ours | Photographed, skewed, low-res, handwritten — the Tesseract head-to-head |
| ~~FUNSD~~ | non-commercial | **Excluded** — commercial product |

Documents are never committed. `corpora/<name>/manifest.json` carries per-document hash, split and gold-path;
a fetch script reconstructs the corpus and **verifies hashes**.

---

## 7. Reporting

Every run emits `report.json` + `report.md` containing: all §1 metrics; `spec_hash`; split manifest hashes;
model, prompt and backend versions; certificate (or `UNCALIBRATED`); cost; and `sampling_control: none`.

**Claim discipline:** no number appears in README, PRODUCT.md or any client-facing artifact unless it was
produced by a committed report file. If it is not in a report, it is not a number — it is a hope.
