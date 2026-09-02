# Ledger — full-codebase correctness review (pre-launch)

**Date:** 2026-09-02 · **Scope:** every module in `src/ledger/` + `tests/` · **Mode:** read-only
**Baseline:** full suite green (`.venv/bin/python -m pytest`), ruff/mypy not re-run.
**Method:** six parallel module readers; every blocker below was re-executed by me against the
working tree with a concrete input before it was ranked. Severity: 🔴 blocker · 🟡 suggestion · 💭 nit.

> **Working tree moved during the review.** `src/ledger/drift.py` (new, untracked) and edits to
> `bench.py`, `cli.py`, `report.py` appeared at ~23:25 while the review ran; `calibrate.py`'s
> uncommitted diff had already been committed by the time the calibration slice diffed it.
> Findings are against on-disk state at read time. Re-verify line numbers against HEAD.

The ethos is "the worst failure is confident wrong data". Ranking is by that rule: anything that
produces an auto-accepted wrong value, a certificate that should not exist, or a clean audit
verdict on a wrong value ranks above anything that crashes.

---

## Ranked table

| # | Sev | Where | One-line defect | Wrong-number class |
|---|---|---|---|---|
| 1 | 🔴 | `bench.py:446-480`, `cli.py:114-148`, `api.py:101-104`, `engine.py:209` | Certificate τ is applied to **prior-weight** scores; the fitted `ConfidenceModel` is never persisted and the certificate carries no model identity | Every production accept/reject is on a scale the bound never described |
| 2 | 🔴 | `calibrate.py:291,402,424,471` | `k_eff = round(errors/deff)` discards errors (banker's rounding); the shipped D-31 flagship Tier-3 certificate exists only because 2 errors became 1 | Certificate that should have been refused |
| 3 | 🔴 | `anchor.py:483-501` | Exact tier is a raw substring test: `368.00` anchors **exact, unique, q=1.0** on `1,368.00` | Truncated number gets the strongest provenance signal |
| 4 | 🔴 | `anchor.py:276-285` | D-22 label-conflict defence only runs on the raw string; skipped for every `normalised`/`fuzzy` hit (`1140.00` vs page `1,140.00`) | Wrong-field read (subtotal-as-total) passes unflagged |
| 5 | 🔴 | `anchor.py:524-532,565-575`, `normalise.py` | N-grams + space-stripping concatenate adjacent numbers: `2500` anchors `normalised` on `2 500.00`; `2024-05-03` on `Ref 3\nMay 2024` | Invented table total gets a positive anchor |
| 6 | 🔴 | `engine.py:434-441, 471-495` | Table rows auto-accept on `c >= τ_table` alone — ignores `covered` (evidence drift), UNCALIBRATED scalar state, `hunter.failed` | `accepted_tables` + `certified:true` on out-of-scope docs |
| 7 | 🔴 | `backends.py:438-464`, `extract.py:284-303` | `_salvage_json` returns any dict in prose (`{}` included); no schema-key check → refusal becomes a non-failed all-None record → `null_corroborated` → **auto-accepted ABSENT** | Confident-wrong null |
| 8 | 🔴 | `engine.py:183-217`, `api.py:89-104`, `cli.py:45-47` | No certificate scoping check: `schema_version`, `normalisation_spec_hash`, `model`, `scope` are recorded, never compared | Stale/mis-slotted certificate silently applied |
| 9 | 🔴 | `cli.py:114-148` | `_publish_certificates` leaves a stale `<id>.line_items.json` when a later run refuses line items | Rows auto-accept against evidence that no longer exists |
| 10 | 🔴 | `ingest.py:328` → `shadow_audit.py:180` | Text-layer probe is `text.strip()`; a 1-glyph layer is "native", ungating the D-30 invention verdict | Shadow Audit tells a prospect they fabricated a value that is on the page |
| 11 | 🔴 | `shadow_audit.py:201-226` | Any positive tier incl. `fuzzy` and substring-exact → "anchored/clean" (`350.00` on `1,350.00`; `12/03/2020` fuzzy on `12/03/2024`) | Wrong posted value reported clean |
| 12 | 🟡 | `calibrate.py:593-595` | LTT **or** Holm on the same thresh split, each at full δ → level 2δ | Stated δ is not the achieved δ |
| 13 | 🟡 | `calibrate.py:581,594` | λ* depends on `deff` measured on thresh-split labels; pre-registration claim false; the guard test uses default deff=1.0 | Weak selection leak |
| 14 | 🟡 | `bench.py:588-611`, `metrics.py:175,260` | Published coverage/risk/STP computed on `conf >= τ`, not on engine `AUTO_ACCEPT` (which has 5 pre-threshold review overrides) | Headline numbers on the wrong population |
| 15 | 🟡 | `bench.py:321-334,409-414` | A doc that raises vanishes from every denominator while `n_documents` still counts it | Optimistic bias; shrinks cal sample behind the gate |
| 16 | 🟡 | `extract.py:175` | `images[:20]` silently drops pages; ingest admits 200; nothing records truncation | Unlabelled field on p.23 → `null_corroborated` ABSENT |
| 17 | 🟡 | `engine.py:272-278,372-374,421-422` | Failed Mapper scored as "Mapper returned null everywhere"; tables get neutral 0.85 corroboration on `rows: None` | Signal regime calibration never saw |
| 18 | 🟡 | `output.py:110-126` | `write_json` ignores `accepted_only` (records `true` in header, emits every reviewed value) | Contract violation; no test |
| 19 | 🟡 | `review.py:224` | `was_wrong` is raw string compare; `1,368.00` confirmed as `1368.00` → "corrected", lowers `field_priors` | Feeds a confidence feature wrongly |
| 20 | 🟡 | `tables.py:166-181` | Positional fallback tries only the FIRST leftover gold row → one misread charged as invented + 2 missed | Pessimistic instrument bias (D-26 class) |
| 21 | 🟡 | `normalise.py:396-427` | `spec_hash` omits `_MONTH_NAMES`, bool sets, `_TERMINAL_PUNCT`, `MAX_MAGNITUDE_EXPONENT`, regexes | Rule change without hash change |
| 22 | 🟡 | `scripts/shadow_audit.py:134,114-148` | Missing doc id → `{}` record → "0 posted fields, 0.0% exposure"; `--resume` replays stale checkpoints across incumbents/splits | Confident-clean by key mismatch |
| 23 | 🟡 | `shadow_audit.py:198,216-226,201,169,269` | Unparseable typed value → `anchored (null_contradicted)`; list value → invented; `doc_id` always `"doc"`; exposure denominator includes unverifiable | Wrong/uncitable audit output |
| 24 | 🟡 | `backends_sdk.py:196-201`, `backends.py:253-263` | Cache-creation/read billed at full input rate (1.25×/0.1× actual); cache hits report original cost, "cache hits = 0" | Published cost/1k wrong |
| 25 | 🟡 | `ocr.py:132-133` vs `anchor.py:686-690` | OCR boxes in render pixels, native in points; spatial coherence normalised by absolute point constants | Feature is noise on scans |
| 26 | 🟡 | `validate.py:285-310, 223-231, 319-321` | `N/A` in money field = `error`; `equals` type-blind; enum check punct-mismatch | Correct nulls penalised, fast path lost |
| 27 | 🟡 | `anchor.py:445-455` | `_check_absence` same-line test on newline-collapsed text, first occurrence only | Correct null → `null_contradicted` |
| 28 | 🟡 | `drift.py:95-110` (new) | KS two-sample D mishandles ties: identical tied samples → D=1.0; fused scores have heavy tie-mass | Published KS is wrong |
| 29 | 🟡 | `cli.py:159-169` (new) | `cmd_drift` reads `doc["fields"]`; `write_json` envelope skipped silently → n_docs=0, exit 3, no message | Silent inconclusive |
| 30 | 🟡 | `ingest.py:36`, `api.py:54,275` | TIFF/BMP pass ingest/API allowlist, `image_block` raises `ValueError` → 500; `PageTooLarge` → 500 not 413 | Crash |
| 31 | 🟡 | `report.py:158-160`, `calibrate.py:615-627` | M1 wording not applied to a Tier-1 *line-item* cert; refusal text says "clears the single-threshold bar" unconditionally; diagnostic quotes δ/2 (or δ/4) bar | D-29-class misleading text |
| 32 | 🟡 | `corpus.py:189-195,213-253` | `verify()` misses duplicate `doc_id`s; `from_manifest` silently recomputes `split` | Double-counting |
| 33 | 🟡 | `output.py:174-188` | Parquet crashes on heterogeneous scalar columns (`"0042"` vs `42`) | Crash at end of run |
| 34 | 💭 | `bench.py:329-330`, `backends.py:268`, `ocr.py:144` | `evidence_mix`/`done` mutated from threads unlocked; non-atomic cache writes | Lost counts / torn read |
| 35 | 💭 | `anchor.py:549`, `normalise.py:255,216-244` | `USD 1,368.00` counts occ=2 (fast path refused); `NaN1` → `Decimal('NaN1')`; `1.234.5` → 12345 | Minor |
| 36 | 💭 | `engine.py:628-665, 879-889`, `confidence.py:94-95,203-216`, `tables.py:309,335`, `ingest.py:512-524` | `_conflict_is_a_shared_value` cannot change a decision (comment false); dead code; `ingest()` leaks a tempdir; `agreement_pattern` on raw str | Dead / misleading |
| 37 | 💭 | tests | Tautologies (`split_for_hash(h)==split_for_hash(h)`, `spec_hash()==spec_hash()`, `test_threshold_monotonicity`), vacuous `if`-guarded asserts in adversarial suite, `assume()` masking the D-32 class, `test_api.make_client` fake backend never wired, property test re-implements the `round()` defect | Suite cannot see #1,#2,#3,#6,#7 |

---

## Details — blockers

### 1. Certificate τ applied to an unfitted score scale
`bench.fit_and_certify` fits `ConfidenceModel` on `cal_fit` (bench.py:446), scores `cal_thresh`
and test with it, and selects τ on that scale. Nothing saves the model: `_publish_certificates`
(cli.py:114-148) writes `<id>.json`, `<id>.line_items.json`, `<id>.scores.json` only; `certs/`
contains no `*.model.json`; `CalibrationCertificate` has no weights or model hash. `SchemaRegistry`
loads the cert and `LedgerEngine.__init__` falls back to `ConfidenceModel()` prior weights
(engine.py:209). `docs/API_REFERENCE.md:72` claims the model file comes from a bench run — it does not.
**Scenario:** start the service with the shipped `certs/invoice.v1.json` (Tier-3, τ=0.9723 on the
fitted scale). A field under prior weights scores up to ~0.998 → `AUTO_ACCEPT`, `certified:true`,
certificate id in `audit`. The PAC bound describes an accept set that never runs. The new
`ledger drift` inherits it (prior-weight batch vs fitted reference → meaningless PSI).
**Fix:** (a) `BenchReport` carries the fitted model; `_publish_certificates` writes `<id>.model.json`;
(b) add `confidence_model_hash = sha256(model.as_dict())` to the certificate, set in `fit_and_certify`;
(c) `LedgerEngine.__init__` → `certificate=None` + warning when hash mismatches or model is unfitted;
(d) `SchemaRegistry._load` drops the cert when the model file is missing; (e) test: cert without model
→ nothing auto-accepts.

### 2. `round()` on the deflated error count
calibrate.py:291,402,424,471: `k_eff = round(errors / deff)`, while `n_eff = int(n / deff)` floors.
The two deflations point in opposite directions — the sample shrinks conservatively, the errors
shrink optimistically. `reports/tier3/hard-photos-test-85d66195.json`: 163 accepted, **2 errors**,
deff 1.6442 → `round(1.216) = 1` → p = 0.0387 ≤ 0.05, certified. With `ceil` (or the fractional
regularised-beta tail) k=2 → p = **0.1225** → refused. The D-31 "first genuine Tier-3 certificate" and
the deck claim rest on this rounding. `tests/test_prop_calibrate.py:198` re-implements `round()`, so
the suite encodes the defect (D-22 pattern). **Fix:** `math.ceil(errors / deff)` in all four places
(or continuous tail at fractional k); fix the property test; re-run and re-state D-31 honestly.

### 3–5. Anchor false positives (reproduced)
```
'368.00'     on 'TOTAL DUE: 1,368.00'                 -> exact       occ=1 q=1.00
'100'        on 'Total 1000.00'                       -> exact       occ=1 q=1.00
'1.5'        on 'Qty 11.50'                           -> exact       occ=1 q=1.00
'1,140.00'   on 'Subtotal: 1,140.00\nTOTAL DUE: …'    -> exact       conflict=subtotal q=0.12   (D-22 fires)
'1140.00'    on same page                             -> normalised  conflict=None     q=0.90   (D-22 skipped)
'2500'       on 'Widget 2 500.00 1000.00'             -> normalised  occ=1 q=0.90
'2024-05-03' on 'Ref 3\nMay 2024 statement'           -> normalised  occ=1 q=0.90
```
`_try_exact` (anchor.py:483-501) is `needle in hay`; `anchor_value` (276-285) passes `raw` to
`_detect_label_conflict_by_line`, which by definition is not on the page for a normalised hit;
`_normalise_number` strips all spaces and `_ngrams` joins up to 8 tokens across lines. Anchor quality
is the dominant fused-score weight and clears `_fast_path_clears`. Models emit canonical numbers, so
#4 disables the "single worst defect" fix for the common case; #5 defeats invention detection
exactly on tables (D-23).
**Fix:** exact tier: token-bounded regex for NUMBER/MONEY/DATE
`(?<![\d])(?<![\d][.,'])needle(?![\d])(?![.,'’]\d)`; carry `matched_text` on `Anchor` and pass it
to the conflict check; only strip spaces in thousands-grouping position (`^\d{1,3}( \d{3})+([.,]\d+)?$`),
stop numeric/date n-grams at line boundaries, cap n≈3. Regression tests for each row above.

### 6. Table rows bypass the document-level guards
engine.py:434-441: `row_decisions = ["auto_accept" if table_threshold and c >= table_threshold …]`.
No reference to `covered`, `hunter.failed`, or the scalar certificate. Verified by the engine
reader: scalar cert `evidence_mix={"ocr":50}` on a native PDF → every scalar `review`, warning
"OUT OF CALIBRATION", rows `['auto_accept','auto_accept']`, `required_tables=[]` → API emits
`accepted_tables` with `certified:true`. Same with `certificate=None` (UNCALIBRATED warning says
"no field can be auto-accepted") plus a table cert. **Fix:** compute `covered` against
`table_certificate.evidence_mix` as well and force `"review"` for every row when not covered, when
`hunter.failed`, or when the scalar certificate is absent; make the warning text conditional.

### 7. Salvaged JSON becomes a confident null record
`_salvage_json('I cannot help with that. {"note":"x"}') → {'note':'x'}`; `'{}' → {}`. Neither
`extract()` (extract.py:284-303) nor the engine checks that the schema's required keys are present,
so the Extraction is not `failed`; `hunter.values.get(name)` is `None` for every field; a field whose
label is not on the page becomes `null_corroborated` (0.88) → auto-accepted ABSENT — the exact path
the extract.py:265-267 docstring forbids. `stop_reason` (`max_tokens`, `refusal`) is captured and
never read. **Fix:** require `set(json_schema["required"]) <= set(result.structured)` else
`failed=True`; treat `stop_reason in {"max_tokens","refusal"}` as `BackendError`.

### 8. No certificate scoping beyond `evidence_mix`
engine.py only stamps `schema_version` and `normalisation_spec_hash` into the result; it never
compares them (or `model`, `scope`) with the certificate. D-32 changed the spec hash; an old cert on
disk is applied. Passing `<id>.line_items.json` as `--certificate` applies a row τ to scalars.
**Fix:** in `LedgerEngine.__init__` and `SchemaRegistry._load`, any mismatch → `certificate=None`
with a warning naming the field.

### 9. Stale line-item certificate
Run N certifies both; run N+1 (new spec/corpus) certifies scalars only → overwrites `<id>.json` and
`<id>.scores.json`, leaves the old `<id>.line_items.json`. Service keeps auto-accepting rows.
**Fix:** delete/rename the sibling when line items were *attempted* and refused; at load, reject a
line-item cert whose `schema_version`/`normalisation_spec_hash`/`split_manifest_hash` differ from the
scalar cert's.

### 10–11. Shadow Audit false verdicts
ingest.py:328: `text_layer="native"` if `text.strip()`; verified a PDF whose only glyph is `x`
sets `native_text_available=True` and skips OCR. Sparse layers (stamped header, watermark, partial
vendor OCR) ungate the D-30 invention verdict — correct posted values reported **invented**.
shadow_audit.py:201-226: any positive tier is "anchored": `350.00` on `1,350.00`, `0.00`, fuzzy
`12/03/2020` on `12/03/2024`, `AC` on `ACME` → clean. **Fix:** density-based "native" (or
`native_sparse` excluded from `native_text_available`); audit treats `fuzzy` as `unverifiable` and
requires token-bounded hits for typed fields (shares the fix in #3).

---

## Details — selected suggestions

- **#12/#13 (calibrate):** `t3 = t3_ltt or tier3_threshold(...)` is a union of two level-δ tests
  → 2δ; make LTT exclusive when a fit split exists. λ* selection takes `deff=design_effect(outcomes)`
  (thresh labels); verified two distinct λ* across deff 1–3 on the same fit data; use
  `design_effect(fit_outcomes)` for selection.
- **#14 (bench):** `_decide_field` routes to review before τ on invention/wrong-field/unverifiable/
  weak-signal/miss; the report's coverage/risk/STP use `conf >= τ`. Report both, labelled.
- **#15 (bench):** `one()` returns `None` on exception; outcomes skip it; `n_documents=len(documents)`.
  Add `n_failed`/ids to `SplitRun` and treat failed docs' required fields as not-accepted.
- **#16 (extract):** `images[:max_pages]` (20) vs ingest cap 200; surface `pages_sent < n_pages` and
  route agreed-nulls on truncated docs to review.
- **#18 (output):** `write_json` computes nothing from `accepted_only`; no writer has an
  `accepted_only` test. Null non-accepted values/rows, keep decision+confidence.
- **#19 (review):** compare `normalise(original) == normalise(new_value)`.
- **#20 (tables):** for each unmatched pred pick the leftover gold with max `SequenceMatcher` ratio.
- **#21 (normalise):** interpolate every rule table and regex `.pattern` into `_spec_rules`.
- **#22/#23 (shadow audit script/module):** count and print unmatched incumbent ids, exit if zero
  matched; checkpoint header with incumbent sha256/split/spec, refuse mismatched resume; add
  `n_errored` to `ExposureReport`; `unverifiable` for unparseable/non-scalar; real `doc_id`.
- **#24 (cost):** `in_rate*(input + 1.25*creation + 0.1*read)`; propagate `Extraction.cached` and
  label "cost this run" vs "cost to produce".
- **#25 (ocr):** scale boxes by `72/dpi` in `_apply_ocr`; normalise spatial coherence by page dims.
- **#28 (drift, new):** advance both KS pointers past ties before computing D
  (`while i<na and j<nb: v=min(a[i],b[j]); while i<na and a[i]==v: i+=1; while j<nb and b[j]==v: j+=1; d=max(...)`).
  KS does not drive the verdict, but it is published. Also `MIN_SCORES` missing from `__all__`.
- **#29 (cli drift):** unwrap `documents` envelope; warn on skipped files.
- **#31 (report/diagnostic):** reuse tier-conditional wording for the line-item cert; branch the
  refusal sentence on `best_clears_single_threshold_bar`; add the LTT bar (`delta`) to the diagnostic.

## Test quality
547 `def test_` across 25 files; assertions are real almost everywhere. Specific weaknesses: two
tautologies (`test_corpus.py:38`, `test_normalise.py:269`), `test_engine.py:349-359` asserts
`accepted <= len(fields)`, `test_adversarial_regressions.py:150-151,188-189` assert inside `if`
guards, `test_prop_normalise.py:393-401` `assume()`s away the D-32 class, `test_prop_calibrate.py:198`
re-implements the `round()` defect, `test_api.make_client` never installs its fake backend, and the
CI hypothesis profile is derandomised (no new examples across runs). Zero tests for `backends.py`,
`backends_sdk.py`, `PageTooLarge`, `scripts/shadow_audit.py`, or any `accepted_only` writer path.
None of blockers #1–#7 is visible to the suite — every one passes green.

## Where the code is solid
- **calibrate:** `binomial_cdf` exact; Tier-1 add-one formula and `>=` at τ consistent with engine;
  Holm indices and δ/2 budget right; deff estimator standard with conservative zero-error fallback;
  D-25 δ split decided by *attempted* rows; fit/thresh strictly disjoint, model fitted once, never refit.
- **metrics/bench:** invention denominators shared-scope (D-20); STP = accepted AND correct; ECE bins;
  scalar-scope overwrite uses `.get()`; row outcomes kept out of scalar outcomes; results re-ordered.
- **corpus:** split is a pure sha256 function, buckets disjoint/exhaustive, order-independent;
  `assert_promptable` wired at all three prompt boundaries and tested.
- **api:** `hmac.compare_digest`, fails closed on empty key; chunked upload cap before buffering;
  temp file cleaned on every path; unhandled exceptions → 500 never 200; `accepted ∩ needs_review = ∅`;
  fresh engine+ingestor per request; both startup guards tested in all four env combinations.
- **review:** parameterised SQL; per-call connections; purge is complete and doc-scoped.
- **output redaction:** value, provenance `context`, `bbox`, table cells all redacted in JSON/CSV/Parquet.
- **normalise:** all-Decimal, no float; EU/EN/id grouping, parens, refusals (`1234-`, `1 kr 50`,
  `2 x 4`), NBSP/NFKC, Arabic-Indic/full-width digits, D-32 fix — all verified.
- **engine:** override ordering, asymmetric row smoothing, hard zero on no located cells, min-row
  table confidence, `_fast_path_clears` guards; `LedgerEngine` holds no per-call mutable state, so
  sharing across bench/API threads is safe.
- **backends:** cache key is canonical JSON over base64 bytes, system, schema, model, backend,
  few-shot; `Usage.total` sums all four fields; CLI parses `assistant` blocks; no shell in subprocess;
  page and pixel caps fire (verified).
- **shadow audit:** per-doc-max exposure, D-30 gate document-level and conservative on mixed PDFs,
  `_field_labels`/`_competing_labels` byte-identical to engine.py (duplication risk only).

## Suggested order of work
1. #2 (one-line fix, then re-run Tier-3 and re-state D-31 — the deck claim depends on it)
2. #1 + #8 + #9 together (certificate identity: model hash, schema/spec hash, sibling cleanup)
3. #3 + #4 + #5 + #11 together (anchor boundaries; one fix serves engine and audit)
4. #6, #7, #10
5. Suggestions, then the test-suite gaps so #1–#7 can never pass green again.
