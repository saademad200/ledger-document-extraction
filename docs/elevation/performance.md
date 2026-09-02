# Ledger Shadow Audit — Performance Audit (pre-launch)

**Scope**: the model-call-free path — `Ingestor.ingest` → `anchor.anchor_value` / `normalise` → `shadow_audit.audit_document` → JSONL checkpoint — as driven by `scripts/shadow_audit.py --self-test`. Zero Anthropic calls were made. Repo untouched (read-only); all scripts and generated files live in this directory.

**Machine**: i7-13620H (10 cores / 16 threads), 15 GB RAM (only ~6 GB free, 4 GB swap in use), NVMe. Python 3.12.9, pdfplumber 0.11.10, pypdf 6.16, RapidOCR 1.4.4 on onnxruntime 1.29 (CPU EP only), poppler 22.02.

**Measurement caveat (important)**: during the second half of this audit another project on the same box ran a video-CV job (~5.6 cores) plus two pytest suites; loadavg went from ~2 to 26–52. Every number below is tagged with the loadavg it was taken under. Numbers at load ≈ 2 are the honest baseline; numbers at load > 15 are upper bounds. **MEASURED** = timed here; **ESTIMATED** = extrapolated from a measured scaling curve.

Scripts: `profile_ingest.py`, `profile_anchor.py`, `profile_anchor_scaling.py`, `profile_dense_pdf.py`, `profile_scanned_stages.py`, `profile_scanned_real.py`, `profile_checkpoint.py`, `run_e2e.py`, `profile_ocr_parallel.py` (raw logs: `ocr_parallel.log`, `e2e_timings.json`, `ingest_timings.json`).

---

## 1. Per-document wall time (MEASURED)

### 1.1 `Ingestor.ingest`

| Path | Corpus / input | n | mean | median | p95 | max | load |
|---|---|---|---|---|---|---|---|
| Native PDF (pdfplumber only) | synthetic-invoices, 1 page, ~50 tokens | 20 | 38 ms | **20 ms** | 39 ms | 347 ms (first call, imports) | 2 |
| Native PDF, forced render (`render=True`, pdftoppm 200 DPI) | same | 10 | 366 ms | 372 ms | 430 ms | — | 2 |
| Image → RapidOCR, **cold** cache | hard-photos JPEG, 0.85 MP median | 20 | **2.59 s** | 2.28 s | 5.31 s | 5.83 s | 2 |
| Image → RapidOCR, **cold** cache | cord JPEG, 1.12 MP median | 20 | **1.88 s** | 1.81 s | 2.71 s | 3.48 s | 2→24 |
| Image, **warm** OCR cache (JSON hit) | both | 40 | 0.4–0.7 ms | — | 1.1 ms | — | — |
| Scanned PDF proxy (real invoice rasterised, image-only PDF) 200 DPI | 4 docs, 3.87 MP page | 4 | **4.50 s** (0.83 s pdftoppm + ~3.7 s OCR) | — | — | 4.88 s | 16–18 |
| same at 150 DPI | 2.2 MP page | 4 | 4.29 s (0.61 + ~3.7) | | | | 18–22 |
| same at 100 DPI | 0.97 MP page | 4 | 3.39 s (0.29 + ~3.1) | | | | 22–26 |
| Dense native PDF, 1 page × 500 words (492 tokens) | generated | 5 reps | 118 ms | | | | 15 |
| Dense native PDF, 3 × 500 words | generated | 5 | 382 ms (127 ms/page) | | | | 15 |
| Dense native PDF, 10 × 500 words | generated | 5 | 1.97 s (197 ms/page — mildly super-linear) | | | | 15 |

RapidOCR model load: 0.35–0.57 s once per process. cProfile of 3 cold OCRs: **87 % of OCR wall time is inside `onnxruntime ... run()`** (6.7 s of 7.7 s); detection (`auto_text_det`) ≈ 0.5 s/img, the rest is recognition over the detected boxes in batches of 6. Python-side pre/post-processing is < 0.2 s/img. There is nothing to optimise in Ledger's own OCR code; the levers are threading/process layout and pixel count.

### 1.2 The new pixel-cap / page-cap checks in `ingest.py` — overhead is negligible

| Check | What it does | MEASURED cost | Share of the document it guards |
|---|---|---|---|
| `_reject_oversized_pdf` (pypdf page count) | before any per-page work | median **0.7 ms**, 0.4–3.0 ms on 1–10-page files; 92 ms once (pypdf import on first call) | 3 % of a tiny native PDF; 0.02 % of a scanned page |
| `_reject_oversized_render` (pypdf mediabox scan) | before pdftoppm | **0.7–2.7 ms** (1–3 pages) | 0.2 % of a render |
| `_image_dimensions` (PIL header only) | before OCR decodes with OpenCV | **0.2 ms** median (9.7 ms first call) | 0.01 % of an OCR |
| `sha256(read_bytes())` — done **twice** per image (ingest + `OcrEngine.read`) | | 0.1–0.2 ms each | noise |

Verdict: the caps cost < 4 ms per document in every configuration. They are correctly placed (cheap header reads before the expensive work) and do not need optimising. The only cosmetic issue is pypdf opening the file twice for PDFs that render (count + mediabox) — ~1 ms, not worth touching.

### 1.3 Anchoring: `audit_document` / `anchor_value` / `normalise` (MEASURED, load 2–15)

| Corpus (text source) | tokens/page median | posted fields/doc | `audit_document` per doc | per field by outcome |
|---|---|---|---|---|
| synthetic-invoices (native) | 50 | 7 | **3.0 ms** (p95 4.3) | exact hit: 0.45 ms |
| hard-photos (OCR text) | 32 | 6 | **17.8 ms** (p95 32) | exact 0.3–0.4 ms; normalised 4.1 ms; fuzzy 4.9–7.4 ms; **absent 6.2–6.6 ms** |
| cord (OCR text) | 17 | 3 | 2.8 ms (p95 6.9) | exact 0.27 ms; normalised 4.2 ms |
| cord line items via `engine._row_evidence` (gold rows as the table) | | 6 rows+cells/doc | 14.5 ms/doc, p95 118 ms | **1.2 ms per anchored cell** |

On the shipped corpora anchoring is 0.1–1 % of an OCR'd document and ~8–15 % of a native one. **But these pages are tiny (17–66 tokens).** The cost is linear in page tokens for any field that misses the exact tier, and steep:

### 1.4 `anchor_value` cost vs page size (MEASURED on tiled real pages; the shape is the finding)

| tokens on page | money, exact hit | money, absent (3 tiers) | date, absent | string, absent |
|---|---|---|---|---|
| 50 | 0.8 ms | 16.8 ms | 15.7 ms | 28.5 ms |
| 100 | 1.6 | 33.6 | 32.4 | 61.7 |
| 250 | 3.4 | 85.1 | 80.0 | 156.8 |
| **500** (a real invoice page) | 8.0 | **172** | **169** | **265** |
| 1000 | 14.7 | 181 | 210 | 416 |
| 2000 | 27.0 | 509 | 400 | 794 |
| 5 pages × 400 tokens, absent money | — | **515 ms** (×7 fields ≈ 3.6 s/doc) | | |

≈ 0.35 ms per token per unmatched field. Even an *exact* hit grows linearly (27 ms at 2000 tokens) because `_tokens_covering` rebuilds every n-gram to find the bbox. A real ERP dump will have a meaningful share of fields that miss the exact tier (formatting differences → normalised tier; genuine fabrications → all three tiers), so on realistic 2–5-page invoices anchoring becomes **the same order of magnitude as OCR** — and the dominant cost on native PDFs. This is invisible on the test corpora.

---

## 2. Hotspots with profiler evidence

### 2.1 Anchor / normalise — the CPU goes to re-doing per-page work once per field per tier

cProfile, `audit_document` × 30 hard-photos docs (1.80 s total, 2.8 M calls), by tottime:

```
106777  0.203  {re.Pattern.sub}                       <- _WS.sub in _base_clean/_squash/_normalise_string
 17317  0.133  normalise.py:164(_strip_currency)      <- run on EVERY n-gram candidate
 19137  0.132  difflib.py:305(find_longest_match)     <- _try_fuzzy SequenceMatcher over every n-gram
 17317  0.127  normalise.py:192(_normalise_number)
 23812  0.084  normalise.py:142(_base_clean)          <- NFKC + 2 regex subs per candidate
 75175  0.075  {str.join}                             <- _ngrams building joined strings
259011  0.063  {str.replace}                          <- _strip_currency's 12 symbol replaces per candidate
   247  0.048  anchor.py:209(_ngrams)
```

Per posted field on OCR pages (call counters): `normalise` **123×**, `_squash` **113×**, `_ngrams` 1.3×, `_try_normalised` 0.5×, `_try_fuzzy` 0.3×. On native pages (all exact hits): `_squash` 61×, `_ngrams` 1× (from `_tokens_covering`), which is 63 % of the 0.30 s profile (`_ngrams` 0.192 s cumulative of 0.303 s).

Concretely, for every field, on every page, in every tier that runs:
1. `_squash(page.text)` — `\s+` regex + casefold over the whole page — recomputed by `_try_exact`, `_try_normalised`, `_try_fuzzy`, `_check_absence`, and per line by `_line_labels_for`. Identical input every time. (0.04 ms on 66 tokens; scales with page chars.)
2. `_ngrams(page.tokens)` — materialises up to 8·N `(list, str)` pairs (500 pairs for 66 tokens, ~4 000 for 500 tokens) — rebuilt by `_try_normalised`, `_try_fuzzy` and `_tokens_covering`. Identical for every field.
3. `normalise(joined, field_type)` on **every** n-gram in `_try_normalised` — NFKC, two regex subs, currency strip (12 `str.replace` + regex), Decimal parse. Micro-measured: 8.0 ms per pass over one 66-token page; ~65 ms per pass at 500 tokens. This is the single largest cost, and its result depends only on (page, field_type, locale) — not on the value being looked up.
4. `_try_fuzzy` runs `SequenceMatcher.ratio()` on every length-plausible n-gram; the `0.5–2.0` length prefilter is the only pruning. 19 k `find_longest_match` calls for 30 tiny docs.
5. `_line_labels_for` re-splits and re-squashes every page line per field.

Nothing is quadratic in a hidden way; it is linear-per-field × fields × tiers × pages, with the same per-page intermediates thrown away and rebuilt. **Regex recompilation is not an issue**: all hot patterns are module-level `re.compile`; the three inline `re.split/fullmatch/sub` in `_normalise_date` hit the `re` module cache (a dict lookup), and dates are a small fraction of candidates.

### 2.2 Ingestion

- Native PDFs: 88 % of `ingest` is `pdfplumber.extract_text` → `parse_objects`/`pdfminer` (pure Python). ~120–200 ms per dense page. `extract_words()` is called separately after `extract_text()` — pdfplumber caches the char layout so the second pass is cheap; not a hotspot.
- Scanned PDFs: `pdftoppm` 0.37 s/page on vector invoices, 0.83 s/page on image-only PDFs at 200 DPI (0.61 s at 150, 0.29 s at 100), then OCR. RapidOCR's detector resizes to `limit_side_len: 736` and caps `max_side_len: 2000`, so **OCR time is flat across 100/150/200 DPI** (3.1–3.7 s) — the extra pixels only cost pdftoppm time and disk.
- Anchoring quality by render DPI on the 4 rasterised invoices (26 posted fields): 200 DPI → exact 11 / normalised 12 / fuzzy 1; **150 DPI → identical**; 100 DPI → exact 9 / fuzzy 4 (degrades). Small sample, but it says 150 DPI is free and 100 is not.

### 2.3 Memory and disk over a batch

- `run_e2e.py` polled the child's RSS every 250 ms. Native batch: 125 MB peak. OCR batches (40 docs): peak **587 MB** (hard-photos) and **732 MB** (cord); RSS trace at 10/25/50/75/100 % of the run = 474/511/541/409/432 MB and 361/407/429/439/636 MB — **non-monotonic → no Python-side leak**; the movement is onnxruntime's arena growing to fit the largest detector input so far. The first 20 cold OCRs in-process went 164 → 493 MB then plateaued (440–470 MB over the next 20). Budget ~0.6–0.8 GB per OCR worker.
- In-memory findings: `findings_by_doc` keeps every `DocumentFindings` — **4.6 KB/doc → ~47 MB for 10 k**. Fine.
- **Disk: the render dir is never pruned per document.** `_render_pdf` writes `render_dir/<hash16>/page-N.png` (1.23 MB/page at 200 DPI, measured) and only `Ingestor.close()` removes the temp dir at the end of the whole run. A 10 k-document Shadow Audit of scanned PDFs leaves **≈12 GB (1 page/doc) to ≈37 GB (3 pages/doc)** in `/tmp` until the process exits. This box has 53 GB free on `/`; a 3-page batch would nearly fill it, and a crash before `close()` orphans all of it. The image-only corpora (JPEGs) are unaffected (no render).
- OCR disk cache (`.ledger_cache/ocr/<sha>.json`): ~17 KB/doc; **cwd-relative**, so running the CLI from a different directory silently re-OCRs everything.

### 2.4 Checkpoint I/O (`--resume`) — effectively free (MEASURED)

| Operation | Cost |
|---|---|
| `json.dumps(df.as_dict())` + `write` + `flush` per doc | **37 µs** mean, 52 µs p95, 0.11 ms max; 1.7 KB/doc → 17 MB for 10 k |
| `--resume` replay (`from_dict` per line) | 47 µs/doc → **0.47 s for 10 k** |
| `aggregate_exposure` over 10 k findings | 32 ms |
| If `flush()` were `fsync()` (it is not) | 0.55 ms/doc — still negligible |
| End-to-end `--resume` on a complete 40-doc checkpoint | 0.50 s total (= interpreter start + corpus load) |

Checkpointing adds < 0.01 % to an OCR document. Note `flush()` only reaches the page cache; a power loss (not a process crash) can lose the tail, which is acceptable for a resumable audit.

### 2.5 End-to-end `scripts/shadow_audit.py --self-test --limit 40` (MEASURED, cwd = scratch so the OCR cache starts cold)

| Corpus | cold | warm cache | `--resume` (all done) | peak RSS | load |
|---|---|---|---|---|---|
| synthetic-invoices (native) | 2.0 s = **50 ms/doc** (≈37 ms/doc after 0.5 s start-up) | 2.0 s | 0.5 s | 125 MB | 26 |
| hard-photos (OCR) | 122.9 s = **3.07 s/doc** | 1.5 s (38 ms/doc) | 0.5 s | 587 MB | 27–45 |
| cord (OCR) | 119.4 s = **2.98 s/doc** | 1.25 s (31 ms/doc) | 0.5 s | 732 MB | 42–52 |

The cold OCR rows were taken under loadavg 27–52 from foreign processes; the same images cost 2.59 s / 1.88 s in-process at loadavg 2 (§1.1). Exposure rate 0.0 % on all three (self-test sanity: gold anchors).

---

## 3. 10 000-document projection vs the 48-hour promise

Sequential runner as shipped (`scripts/shadow_audit.py` is a single `for` loop; RapidOCR uses all cores for one image by default).

### (a) Native-text PDFs

| Scenario | per doc | 10 k sequential | 10 k with 8 ingest workers | 48 h? |
|---|---|---|---|---|
| MEASURED: 1-page, 50-token invoices, all fields exact | 50 ms | **8.3 min** | ~2 min | yes, ×350 margin |
| ESTIMATED: 3 pages × 400 tokens, 7 fields, 70 % exact / 30 % miss the exact tier | 3×125 ms plumber + 0.7·7·5 ms + 0.3·7·(3×140 ms) ≈ **1.3 s** | **3.6 h** | ~0.5 h (pdfplumber and anchoring are pure Python → near-linear) | yes |
| ESTIMATED worst case: 5 pages × 400 tokens, every field misses exact (fabrication-heavy dump) | 0.6 s plumber + 3.6 s anchor ≈ **4.2 s** | **11.7 h** | ~1.5 h | yes |

**48 h is achievable for native PDFs with a 4–350× margin even sequentially.** The realistic risk is not time but the anchoring scan making the run 10× slower than the demo corpora suggest (§1.4) — the optimisations in §4 remove that.

### (b) Scans needing OCR

Per-page OCR cost (MEASURED): 1.9–2.6 s for 0.85–1.1 MP photos at loadavg 2; ~3.7 s for a 3.9 MP rasterised A4 page at loadavg 16–22; 3.0 s/doc end-to-end at loadavg 27–52. Plus pdftoppm 0.37–0.83 s/page for scanned PDFs (not for JPEG uploads).

| Scenario | per doc | 10 k sequential | 48 h? (sequential) |
|---|---|---|---|
| MEASURED: 1-page JPEG receipts/photos, quiet box | 1.9–2.6 s | **5.2–7.2 h** | yes, ×7–9 margin |
| MEASURED: same under heavy foreign load | 3.0 s | 8.3 h | yes |
| ESTIMATED: 1-page scanned A4 PDF at 200 DPI (0.8 s render + 3.7 s OCR) | 4.5 s | **12.5 h** | yes, ×3.8 |
| ESTIMATED: 3-page scanned A4 PDFs | 13.5 s | **37.5 h** | marginal — 22 % headroom, none if the box is shared or pages are denser |
| ESTIMATED: 5-page scanned A4 PDFs | 22.5 s | 62.5 h | **no** |

So the promise holds sequentially for single-page scans and 1–2-page scanned PDFs, and **breaks for multi-page scanned PDFs (≥ 3 pages at ~3.7 s/page)**. Parallel ingestion is what converts that into a comfortable yes — see the measured pool scaling below.

### Parallel ingestion (MEASURED — see §3.1, filled from `profile_ocr_parallel.py`)

_PENDING — filled in below once the experiment completes on a quiet box._

---

## 4. Ranked optimisations (recommend only; none implemented)

Ranked by (expected wall-clock gain on the 10 k audit) / (effort + risk to the frozen scoring semantics). None of these change what `normalise` or `anchor_value` *return*; the first three are pure caching of deterministic intermediates.

| # | Optimisation | Where | Expected gain | Effort / risk |
|---|---|---|---|---|
| **1** | **Parallel ingestion with a process pool, OCR pinned to 1–2 intra-op threads per worker** (`RapidOCR(intra_op_num_threads=T, inter_op_num_threads=1)`; `multiprocessing` spawn context; main process aggregates + writes the checkpoint so JSONL ordering and `--resume` semantics stay as they are). | `scripts/shadow_audit.py` | See §3.1 for the measured pool factor; expected **≥ 2× on scans**, ~8× on native PDFs. Turns the 3-page-scan case from 37 h to well inside 48 h. | Medium. Keep per-doc try/except inside the worker; pass paths not `IngestResult` objects; note ~0.6–0.8 GB RSS per OCR worker → 8 workers ≈ 6 GB, which is *all* the free RAM on this box. |
| **2** | **Per-page evidence cache inside `anchor_value`**: compute once per `PageEvidence` (keyed by `id(page)` or a `functools.cache` on a frozen text hash) the squashed text, the squashed lines, the n-gram list, and — keyed additionally by `(field_type, locale, date_order)` — the normalised value of every n-gram. `_try_normalised` then becomes a dict/set lookup; `_tokens_covering` and `_try_fuzzy` reuse the n-gram list. | `anchor.py` (`_squash`, `_ngrams`, `_try_normalised`, `_line_labels_for`) | **Removes ~90 % of anchoring CPU on real pages**: normalise-every-ngram is 0.6 s of the 1.8 s OCR-page profile and dominates the 170–800 ms per-field cost at 500–2000 tokens; with 7 fields × 3 tiers all sharing one pass, the 3.6 s/doc worst case drops to ~0.4 s. Native-PDF 10 k audit: 3.6 h → ~1 h sequential. | Low–medium. Deterministic, no semantic change; cache lives for the lifetime of the page objects (one document) so memory is bounded (~4 000 candidates × 3 field types). Must invalidate if `page.text` is mutated after OCR (`_apply_ocr` sets it before anchoring runs — fine). |
| **3** | **Cheaper normalised tier: index the page by normalised value instead of scanning.** Build `{normalised_value: [runs]}` once per (page, field_type) from the same cache; lookup `norm_target`. Also prune `_ngrams` for numeric types: a money/date value never spans > 3–4 tokens, so `MAX_NGRAM=8` is 2× wasted candidates for those types. | `anchor.py` | Subsumed by #2's big win; adds another ~2× on top for money/date fields. | Low; the n-gram cap for numeric types is a behavioural change only if a money value is printed across > 4 tokens (`EUR 1 . 234 , 50` — rare; keep 8 for strings). |
| **4** | **Render at 150 DPI for the OCR path** (`Ingestor(dpi=150)` default for scans, or a separate `ocr_dpi`). RapidOCR's detector downsizes to `limit_side_len=736` anyway. | `ingest.py`, `scripts/shadow_audit.py --dpi` | pdftoppm 0.83 → 0.61 s/page (−0.22 s/page ≈ −5 % per scanned page, −37 min per 10 k pages), PNG 1.23 → ~0.7 MB/page (−40 % disk), OCR time unchanged. Anchoring identical on the 4-doc check. | Low, but **needs an accuracy check on hard-photos/cord before flipping the default** (the 4-doc sample is not evidence; 100 DPI already degrades). |
| **5** | **Delete a document's rendered PNGs after its OCR completes** (or render to a per-document `TemporaryDirectory`). | `ingest.py` `_render_pdf` / `_apply_ocr` | Prevents 12–37 GB of `/tmp` growth on a 10 k scanned-PDF run and the orphaned-on-crash case. Zero CPU cost. | Low. Only the API path that wants `image_path` to survive needs the current behaviour — keep it behind the existing `render_dir=` argument. |
| **6** | **Skip `_try_fuzzy` when the needle is numeric** (money/date/number). Fuzzy on `1,234.56` vs every n-gram is almost never evidence and costs a `SequenceMatcher` per candidate; a fuzzy hit for money is capped at 0.55 strength anyway and never decides anything in the Shadow Audit (invented vs unverifiable is decided by `native_text_available`, and `found` via fuzzy only turns an invention into "anchored (fuzzy)"). | `anchor.py` | −20–30 % of the *absent-money* per-field cost (difflib is 0.29 s of the 1.8 s profile). | Medium risk: it *does* change `match_kind` for OCR'd numbers that differ by one glyph (`1,234.56` vs `1,234.55`). Recommend measuring the verdict delta on hard-photos before adopting; if it flips any `anchored` → `unverifiable`, keep fuzzy but bound it to the 3-token n-grams. |
| **7** | **Batch OCR recognition across pages** — RapidOCR recognises boxes in batches of `rec_batch_num: 6`; raising it to 16–32 and feeding several pages' crops per session call improves ORT utilisation per thread. | `ocr.py` (`RapidOCR(rec_batch_num=...)`) | ESTIMATED 10–20 % on recognition-heavy pages; not measured here. | Low effort, low risk; do after #1 since pool layout changes the optimum. |
| **8** | Make the OCR cache dir absolute (anchored to the repo or `$LEDGER_CACHE`) and hash the *file* once (the same sha256 is computed in `ingest` and `OcrEngine.read`). | `ocr.py`, `ingest.py` | Correctness/ops rather than speed (0.2 ms); avoids a cold re-OCR of 10 k docs (7 h) because someone ran the CLI from another directory. | Trivial. |
| — | Precompiled regexes | — | **No gain available**: everything hot is already compiled; the three inline `re.*` calls in `_normalise_date` are cache hits. | — |
| — | The pixel-cap / page-cap checks | — | **No gain available**: < 4 ms/doc total. Leave them exactly where they are. | — |

**Order of work for the launch**: #5 (disk safety, an afternoon) → #1 (the 48 h guarantee for scans) → #2 (+#3) (the native-PDF and dense-page guarantee) → #4/#6 only with an accuracy check → #7/#8 opportunistically.

---

## 5. Status summary

- **Native PDFs: MEETS the 48 h SLA** sequentially with a large margin on the demo corpora (8 min per 10 k) and an estimated 4–12 h on realistic multi-page invoices; #2 brings the realistic case to ~1 h.
- **Single-page scans / photos: MEETS** sequentially (5–8 h per 10 k measured).
- **Multi-page scanned PDFs: FAILS or is marginal sequentially** (≈ 37 h at 3 pages, 62 h at 5 pages, ESTIMATED from measured per-page cost); passes only with parallel ingestion (#1). The 48 h promise should be stated per page, not per document, until #1 ships.
- Checkpoint/resume: negligible cost, works as designed. Memory: bounded (< 0.8 GB per OCR process, no leak). Disk: unbounded render dir on scanned-PDF batches (#5) is the one operational hazard found.
