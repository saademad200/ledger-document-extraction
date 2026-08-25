# RESEARCH — Ledger Document Extraction Engine

**Date:** 2026-08-25 · **Author:** Kakashi (ANBU) · **Status:** Step A complete

Method: literature sweep of 2026 document-extraction and confidence-calibration work, product-pattern
survey of the incumbent IDP vendors, plus **six live probes run on this machine** to establish what is
actually possible on the zero-added-cost path rather than what is assumed to be possible.

Everything below that is a *measurement* is tagged `[Probed]` with the command that produced it.
Everything that is a *citation* is tagged `[Lit]`. Nothing here is tagged from memory.

---

## 1. The finding that reframes the product

The naive pitch — "Claude has vision, point it at an invoice, get JSON" — is **not a product**, and the
2026 literature says so with a number.

> `[Lit]` *Valid Per-Field Selective Risk Control for Document Extraction* (arXiv 2608.14639) evaluates
> **claude-sonnet-5 on CORD** and reports **49.0% field-level correctness** across 13,859 fields / 800
> documents. FUNSD 67.6%. XFUND-de 77.1%.

Roughly half the fields on a real receipt corpus are wrong under exact match. Anyone can build the naive
version in an afternoon and it will be wrong half the time — **and it will not know it.** That is the
whole opportunity.

So the product is not "extraction". The product is **knowing which extractions to trust**, with a number
attached to that knowledge. The engine's headline claim should not be "we are 95% accurate" (a claim we
would have to inflate to make). It should be:

> *Of the fields Ledger auto-accepts, at most α are wrong — certified at confidence 1−δ on a held-out
> calibration set, by a distribution-free procedure. Everything else is routed to review, and we tell you
> exactly how much that is.*

That claim is **objectively checkable, hard to fake, and the incumbents do not make it.** Rossum/Docsumo
market "90%+ straight-through processing" `[Lit]` as a product metric with no statistical guarantee
attached. A certified selective-risk bound is a strictly stronger statement.

**Design consequence:** coverage (the fraction auto-accepted) becomes the thing we optimise, and risk (α)
becomes the thing we hold fixed. That inverts the usual accuracy-chasing loop and it is the correct
inversion — a client cares "how much manual review do I still have to do at my required error rate", not
"what is your F1".

---

## 2. Confidence: three approaches that do not work, and the one that does

This matters more than any other design decision because **confident-wrong is the deadliest failure mode**
and confidence is the only defence.

### 2.1 What fails

| Approach | Why it fails | Source |
|---|---|---|
| **Token logprobs** | Not exposed on our path at all (neither the Messages API for vision extraction nor the CLI backend surfaces per-token logprobs). Moot. | `[Probed]` |
| **Verbalised confidence** ("rate your confidence 0-1") | Collapses to all-positive at practical thresholds — no separation between trustworthy and untrustworthy. | `[Lit]` 2606.24420 |
| **Self-consistency / n-sample agreement** | **Correlated errors.** Models agree on the *same wrong answer*; agreement AUROC underperforms even individual confidence on several datasets, and high agreement correlates with high-confidence-low-accuracy exactly where it matters. | `[Lit]` 2607.08065 |

The self-consistency result is the important one, because "sample it 5 times and see if they agree" is the
obvious thing to build and it is a trap. Sampling the same model on the same prompt gives you *correlated*
draws — the failure modes are shared, so agreement measures prompt stability, not correctness.

### 2.2 What works: structurally asymmetric readings

`[Lit]` 2606.24420 (EXTRACTCONF) gets separation by making the two readings **structurally different** so
their failure modes differ:

- **Hunter** — field-guided: for each field, go find it. Tends to **hallucinate** a value for a field that
  is ambiguous or simply absent.
- **Mapper** — document-guided: read the whole document, then map what is there onto the schema. Tends to
  **miss** non-salient fields.

Their disagreement is *independently informative* precisely because the biases point in opposite
directions. This is the difference between an ensemble and a genuine cross-check, and it is the same
principle ANBU already runs on (an adversarial verifier with a different objective, not a second opinion
from the same seat).

Fused with orthogonal, **non-model** signals: OCR/native-text agreement, image quality, spatial layout.

### 2.3 What certifies it: selective risk control

`[Lit]` 2608.14639 turns a confidence score into a *guarantee*, and — more valuably for us — documents
**three failure modes that silently destroy the guarantee**. We must build against all three from day one:

1. **Document clustering.** Fields are correlated within a document, so field-level exchangeability is
   violated. Measured design effect **1.84–2.45**, which roughly halves the effective calibration size.
   Naive thresholds overshoot: achieved risk 0.105 at nominal α=0.10, **violating in 50% of splits**.
   → *We split by document, never by field, and deflate n by the design effect.*
2. **Score-refit leakage.** Fitting the confidence score and its threshold on the same calibration fields
   transfers the score's optimism into the threshold. A depth-3 GBM under same-half protocol hit
   **coverage 0.416 at risk 0.127 with 95% of splits violating** nominal 0.10. A small logistic regression
   barely overfits — which *masks the bug until capacity grows*.
   → *Score is fit on one half, threshold on a disjoint half. Always. Even when it looks unnecessary.*
3. **Tie-mass pathology.** Discrete or heavily-tied scores collapse the threshold grid; when one signal
   died, distinct fused values fell 1,702 → 257 and certified coverage collapsed 0.030 → 0.001.
   → *Score must be continuous; we monitor distinct-value count as a health metric.*

The honest headline from that paper is sobering and worth internalising: on CORD's hard regime, rigorous
field-iid certification bought only **0.171 coverage at 0.068 risk**. Certification is expensive. But the
human audit is the reassuring half — **149 audited accepted fields showed a 1.3% actual error rate
(95% CI [0.2%, 4.8%]) against a 10% budget**: the bound is conservative and holds in practice.

**Which tier we ship:** Tier 3 (field-iid PAC with cluster correction) as the headline, Tier 1 (practical,
expected-risk) reported alongside for coverage comparison, with the gap between them stated plainly.
Reporting only Tier 1 would be the inflation move; reporting only Tier 4 would be near-vacuous.

### 2.4 When to condition per field-type

Two-regime law `[Lit]`: with a **high-capacity learned score**, per-group (Mondrian) thresholds *hurt*
(measured −0.062 coverage, p<10⁻⁴) because the model already absorbed the field-type signal and grouping
just fragments the calibration sample. With a **weak/frozen score**, taxonomy conditioning rescues
certification where pooled cannot certify at all.
→ *Start pooled with a small-capacity score; add conditioning only if pooled fails to certify. Do not
default to per-field-type thresholds because it "feels more precise".*

---

## 3. The execution path — probed, not assumed

**Constraint:** zero added cost. No API key exists on this machine (`ANTHROPIC_API_KEY` unset, `ant` CLI
not installed). The only free live-model path is Saad's Claude subscription via the Claude Code CLI in
headless `-p` mode.

The open question was whether that path can do **vision + schema-enforced structured output**, or whether
it is text-only — which would have forced the whole project onto a paid API key. Six probes settled it.

| # | Probe | Result |
|---|---|---|
| 1 | `claude -p` with tools disabled, subscription auth | ✅ works, no API key |
| 2 | **Image content block** via `--input-format stream-json` | ✅ **vision works.** Test invoice PNG → returned `1368.00`, correct |
| 3 | **PDF `document` block** (base64, `application/pdf`) | ✅ accepted and read (model's reasoning referenced document indices) |
| 4 | `citations: {enabled: true}` on the document block | ⚠️ field plumbs through, **returned empty** — see §3.2 |
| 5 | **`--json-schema`** structured output + vision | ✅ **validated object returned** in a dedicated `structured_output` key: `{"invoice_number":"INV-2026-0871","total_due":1368,"vat":228}` |
| 6 | Multi-text-block response handling | ⚠️ **trap found** — see §3.1 |

**Verdict: the entire spine — vision, PDF, and schema-enforced extraction — runs at zero added cost on the
subscription.** This is the project's single most important enabling fact and it is now measured, not hoped.

Reproduce with `scripts/probe_backend.py` (checked in; regenerates every row above).

### 3.1 Trap: `result` is not the response

With citations enabled the response splits into **multiple text blocks**, and the CLI's `result` field
contained only the **last** one — the literal string `"."`. A pipeline reading `result` would have silently
received a single period and, with sloppy parsing, recorded it as an extracted value.

→ *We parse `assistant` message content blocks from `stream-json`, never the `result` convenience field.*
This is precisely a confident-wrong generator, found before we wrote a line of engine code.

### 3.2 Trap: citations are not free provenance

The Messages API documents `citations` returning `page_location` with 1-indexed page numbers — which
looked like provenance for free. Two problems:
- It **did not populate** in probe 4 (the model reasoned that it *should* cite, then emitted
  `citations: []`).
- Per API docs `[Lit]`, citations are **incompatible with `output_config.format`** (400 error) — i.e.
  mutually exclusive with structured outputs on the API path. We would have to choose.

→ **Provenance will be deterministic, not model-reported.** We locate each extracted value in the page's
own text (native text layer, or OCR token boxes) and record page + character/bbox span ourselves. This is
strictly better: it is verifiable, it cannot be hallucinated, and — critically — **it doubles as a
confidence signal.** A value that appears nowhere on the page it was allegedly read from is a hallucination
flag, computed for free, with no model call. Model-emitted citations become an optional extra signal, never
the provenance of record.

This is a case where the constraint produced a better design than the convenience would have.

### 3.3 Backend abstraction

Two backends behind one interface, exactly as the FEC formation was built:
- **`claude_cli`** (default): subscription, zero added cost, used for all our benchmarking. Limits: no
  temperature/seed control (so *reproducibility must come from a transcript cache, never a determinism
  claim*), token accounting must sum all four usage fields or it under-reports ~200×.
- **`anthropic_sdk`**: the production path a client runs on their own key. Unlocks prompt caching,
  Batch API (50% cost), Files API, strict tool use, and citations.

The benchmark number we publish is produced on the free backend; the product ships both.

---

## 4. Landscape and where we sit

`[Lit]` 2026 state of the art:
- **OmniDocBench** (CVPR 2025) is the standard document-parsing benchmark; PaddleOCR-VL-1.6 reports 96.33%
  overall on v1.6 — but that is *parsing/OCR fidelity*, a different task from *field-level key-information
  extraction to a schema*, which is what a client actually buys. Do not conflate the two numbers; a 96%
  parsing score coexists with the 49% CORD field-extraction score above.
- **Specialist models beat general VLMs on clean documents; general VLMs are markedly more robust on the
  hard tail** — fuzzy scans, watermarks, coloured backgrounds. This is exactly our wedge: the client
  evidence is that free Tesseract fails on photographed handwriting, and that is the regime where a VLM
  wins by the most.
- Newer benchmarks worth tracking: VAREX (2603.15118), RealDocBench (2606.07401), UNIKIE-BENCH (2602.07038).

**Incumbent product patterns** `[Lit]`: confidence threshold → low-confidence fields flagged → reviewer
sees flagged field beside the source document → correction feeds back into the model. Straight-through
processing rates of 90–95% are the marketed metric. Docsumo differentiates on a validation-rules engine.
→ We match the HITL pattern (it is correct and well-proven), and differentiate on **certified** risk rather
than a marketed STP percentage.

**Cost benchmark to beat:** Textract/Azure DI are per-page priced; our cost per 1,000 documents on
Haiku/Sonnet with a native-text fast-path should undercut them substantially. Probe 2 cost $0.0023 for one
small image on Haiku. Real per-doc costs go in the accuracy report, measured, not projected.

---

## 5. Corpus and licensing — a hard filter

Per the ANBU legal/ethics rule, licence is a gate, not a footnote. A commercial product showcase cannot be
benchmarked on a non-commercial corpus.

| Dataset | Licence | Verdict |
|---|---|---|
| **SROIE** (ICDAR 2019 receipts) | MIT | ✅ usable |
| **DocILE** (invoices, large) | MIT | ✅ usable |
| **CORD** (receipts) | CC BY-SA 4.0 | ✅ usable, **share-alike — attribute, and do not relicense derived corpus files** |
| **FUNSD** | non-commercial academic only | ❌ **excluded from the shipped benchmark** |

CORD is also the corpus where the literature gives us a directly comparable claude-sonnet-5 number (49.0%),
which makes it the natural primary benchmark: **we can state whether we beat a published baseline on the
same corpus with the same model family.** That is a far stronger claim than an unanchored self-reported
accuracy.

Corpora are **never committed** (`.gitignore`d); a fetch script downloads them, and the repo ships only
ground-truth manifests and hashes.

---

## 6. Hard cases the engine must handle

Ranked by how likely they are to produce *confident-wrong* rather than merely-wrong output:

1. **Absent fields.** The Hunter failure mode — asked for `purchase_order_number` on a document that has
   none, the model invents a plausible one. Highest-severity, most common, and the anchor check catches it.
2. **Near-miss numerics.** `1,368.00` vs `1368.00` vs `1,368` — a normalisation problem that inflates or
   deflates every accuracy number depending on which way you lean. Must be specified *before* measuring.
3. **Dense tables / line items.** Row misalignment silently shifts values between columns; totals may still
   validate. Needs row-level anchoring, not just field-level.
4. **Multi-doc-per-page and multi-page documents.** Page/document boundary errors merge two invoices.
5. **Photographed / skewed / low-res / handwritten.** Where Tesseract collapses and the VLM should win —
   our head-to-head evidence lives here.
6. **Cross-field arithmetic that validates a wrong extraction.** If subtotal + VAT = total but *all three*
   were read from the wrong column, validation passes on wrong data. Validation rules are a confidence
   signal, **never** proof of correctness — a distinction we must encode, because assuming otherwise is the
   single most seductive error available to us.

---

## 7. Free-tooling inventory (measured on this box)

| Tool | Status |
|---|---|
| Python 3.12.9, `uv` | ✅ present |
| poppler `pdftoppm` 22.02.0 | ✅ present (page rendering) |
| Claude Code CLI 2.1.245, subscription auth | ✅ present, probed |
| `pdfplumber`, `pypdf`, Pydantic | ⬜ to install (free, pip) |
| **Tesseract** | ❌ **not installed** — `apt` candidate 4.1.1. Needed only for the head-to-head baseline. **Owner action: `sudo apt install tesseract-ocr`** (needs root; I will not sudo unasked). Engine does not depend on it. |

---

## 8. Chosen approach

**Claude vision as the extraction core, wrapped in machinery that does not trust it.**

```
ingest → (native-text fast-path | render) → HUNTER call ─┐
                                          → MAPPER call ─┼→ reconcile
                                                          ├→ deterministic anchor check (page/bbox)
                                                          ├→ validation rules engine
                                                          └→ fused continuous confidence score
                                                                    ↓
                                          calibrated threshold (doc-split, disjoint-half, PAC)
                                                    ↓                        ↓
                                              AUTO-ACCEPT              REVIEW QUEUE
                                          (certified risk ≤ α)      (corrections → few-shot)
```

Why this and not the alternatives:
- *Fine-tuned LayoutLM/Donut*: needs GPU training per document type, kills the "new job = a schema, not
  code" moat, and the owner's 8GB card cannot train it anyway (standing constraint: heavy compute goes to
  Kaggle, and this does not need to be heavy at all).
- *Paid OCR (Textract/Azure DI)*: violates the zero-cost constraint and is the thing we are undercutting.
- *Tesseract-first*: fails on the hard tail that is our entire differentiator.
- *Single Claude call*: the 49% number. Insufficient alone — but sufficient as the core once wrapped.

---

## 9. How accuracy gets proven

Built **first**, before the engine, so the number gates every commit:

1. **Corpus** — CORD primary (licence-clean, published comparable baseline), SROIE secondary, plus
   self-made hard cases we own outright (photographed, skewed, handwritten) for the Tesseract head-to-head.
2. **Metrics** — field-level exact match after a *pre-registered* normalisation spec; per-field
   precision/recall; **coverage at fixed risk** as the headline; confidence calibration curve; cost/1,000 docs.
3. **Anti-leakage** — few-shot examples drawn **only** from a train split; test set never enters a prompt;
   calibration split disjoint from both; splits by document, hashed and committed so leakage is detectable
   after the fact.
4. **Pre-registered kill criteria** (house style): thresholds written down *before* the first run, so a
   disappointing number cannot be retro-fitted into a success.
5. **Head-to-head vs Tesseract** on the hard cases, same corpus, same metric, published either way.
6. **Adversarial review** — independent agents tasked to prove the number is inflated and to find
   confident-wrong outputs, before any claim is published.

---

## 10. Open questions and owner actions

- **Owner action (optional, 1 min):** `sudo apt install tesseract-ocr` — only needed for the head-to-head
  baseline; nothing else blocks on it.
- **Open:** whether CORD/SROIE download cleanly without HF auth on this box — tested at corpus-fetch time.
- **Open:** does subscription-path throughput support a few-hundred-document benchmark in reasonable
  wall-clock? Quota is a real consumable — mitigate with the transcript cache, Haiku for wiring smoke
  tests, and the real model only for numbers that ship.
- **Decided, not open:** we do not claim determinism. The CLI backend has no temperature/seed control;
  reproducibility comes from the content-addressed transcript cache and provenance says exactly that.

---

## Sources

- [Valid Per-Field Selective Risk Control for Document Extraction (arXiv 2608.14639)](https://arxiv.org/html/2608.14639)
- [Beyond Logprobs: A Multi-Signal Confidence Engine for LLM-Based Document Field Extraction (arXiv 2606.24420)](https://arxiv.org/pdf/2606.24420)
- [When LLMs Agree, Are They Right? (arXiv 2607.08065)](https://arxiv.org/pdf/2607.08065)
- [OmniDocBench (CVPR 2025)](https://github.com/opendatalab/OmniDocBench)
- [VAREX benchmark (arXiv 2603.15118)](https://arxiv.org/pdf/2603.15118)
- [RealDocBench (arXiv 2606.07401)](https://arxiv.org/pdf/2606.07401)
- [UNIKIE-BENCH (arXiv 2602.07038)](https://arxiv.org/pdf/2602.07038)
- [Rossum vs Nanonets vs Docsumo comparison](https://grooper.com/blog_posts/rossum-vs-nanonets-vs-docsumo/)
- [Docsumo — best document AI platforms](https://www.docsumo.com/blog/best-document-ai-platforms)
- [CORD dataset card](https://huggingface.co/datasets/Voxel51/consolidated_receipt_dataset)
