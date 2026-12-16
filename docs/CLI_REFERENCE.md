# CLI reference

Everything the `ledger` command and the Shadow Audit script accept, derived from
`src/ledger/cli.py` and `scripts/shadow_audit.py` as shipped. For the concepts behind the
flags (certificates, tiers, splits) see `docs/ARCHITECTURE.md` and `docs/ACCURACY_SPEC.md`.

```
ledger extract          extract one document
ledger bench            calibrate and measure a corpus
ledger validate-schema  check a schema and print its JSON Schema
ledger corpus-info      show splits and verify a corpus's integrity
ledger cache purge      delete cached transcripts and OCR results from a cache folder
python scripts/shadow_audit.py   judge an incumbent's posted values against the page
```

`ledger --help` and `ledger <command> --help` print the same flags with the same defaults.
`ledger --version` prints the installed version.

---

## Exit codes

Exit codes are part of the contract, so a shell pipeline or CI job cannot read past a result
it should have stopped on.

| Command | Exit | Meaning |
|---|---|---|
| `extract` | `0` | every required field auto-accepted (`straight_through`) |
| `extract` | `2` | at least one field still needs a human |
| `bench` | `0` | run completed with no release-blocking kill criterion tripped |
| `bench` | `1` | a **release-blocking** kill criterion tripped (K3, K4, or K8 for the affected class) |
| `bench` | `4` | a call got no answer (a timeout, a reported error, the usage limit) or a document could not be read; the run stopped with no report, and no certificate was published or withdrawn. Run the same command again to resume from the transcript cache |
| `corpus-info` | `0` | corpus integrity clean |
| `corpus-info` | `1` | integrity problems: no measurement from this corpus is valid |
| any | `1` | a file was not found or an argument was invalid (`error: ...` on stderr) |
| any | `130` | interrupted |

---

## Flags shared by `extract` and `bench`

| Flag | Default | What it does |
|---|---|---|
| `--backend {claude_cli,anthropic_sdk}` | `claude_cli` | `claude_cli` runs on a Claude subscription through the Claude Code CLI and needs no API key. `anthropic_sdk` runs on `ANTHROPIC_API_KEY` (needs the `[sdk]` extra) and adds prompt caching and the Batch API. |
| `--hunter-model MODEL` | `claude-sonnet-5` | Model for the field-guided reading. In `extract`, the default is the model the certificate was calibrated with, and `claude-sonnet-5` without a certificate. |
| `--mapper-model MODEL` | `claude-haiku-4-5` | Model for the document-guided cross-check. In `extract`, the default is the certificate's model, and `claude-haiku-4-5` without a certificate. |
| `--cache DIR` | `.ledger_cache` | Content-addressed transcript cache. A re-run of an unchanged document or corpus is a cache hit and costs nothing. Ledger creates the folder owner-only (`0700`), writes each entry owner-only (`0600`), and puts a `.gitignore` holding `*` and a `CACHEDIR.TAG` in it. An existing folder gets the same treatment only when it already holds nothing but cache entries; any other folder is left as it is. The text OCR reads off a photographed or scanned page goes in the folder's `ocr` subfolder under the same rules, created only when a page needs OCR. |
| `--no-cache` | off | Disable the cache: no transcript and no OCR result is written. **Use this on client documents**: the cache writes extracted field values, the model's reasoning and OCR page text to disk in plaintext. Up to and including 0.2.0, Ledger wrote OCR text to `.ledger_cache/ocr` in the working folder even with `--no-cache` (see the CHANGELOG for 0.2.1). |
| `--single-pass` | off | Skip the Mapper cross-check. Cheaper, and weaker confidence. |
| `--no-fast-path` | off | Always run both readings, even when a native-text document's first read anchors exactly and validates cleanly. |
| `--dpi N` | `200` | Rendering resolution for pages without a text layer. |

### How `claude_cli` calls are isolated

Each call runs in an empty folder Ledger owns: `cli-context` in Ledger's data folder, which is
`$LEDGER_DATA_DIR` if set, `$CLAUDE_PLUGIN_DATA` inside a Claude Code plugin, and otherwise
`$XDG_DATA_HOME/ledger` (default `~/.local/share/ledger`) on Linux,
`~/Library/Application Support/ledger` on macOS and `%LOCALAPPDATA%\ledger` on Windows. The
folder is created with mode 0700. A call refuses to start if the folder holds anything: empty
it and run again. The CLI receives only the variables in `ledger.backends.CLI_ENV_ALLOWLIST`
plus `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, and runs with `--setting-sources ""`.
`--setting-sources ""` is what keeps `CLAUDE.md` and `CLAUDE.local.md` files out, from the
working folder and every folder above it. `python scripts/check_cli_isolation.py` checks this
against the real CLI with two short calls; `--compare` adds one call made the 0.1.1 way.

---

## `ledger extract`

```bash
ledger extract DOCUMENT --schema SCHEMA.json [--certificate CERT.json | --certificate-dir DIR]
                        [--model-file MODEL.json] [--out PATH] [--json] [--redact-pii]
                        [shared flags]
```

Extracts one document (`.pdf`, or an image: `.png .jpg .jpeg .gif .webp .tif .tiff .bmp`)
against one schema.

| Flag | What it does |
|---|---|
| `DOCUMENT` | The file to extract. |
| `--schema PATH` | Required. A schema file, for example `configs/invoice.json`. |
| `--certificate PATH` | A calibration certificate for this schema, for example `certs/invoice.v1.json`. **Without one the schema is `UNCALIBRATED` and nothing is auto-accepted**; the output says so on every result. |
| `--certificate-dir DIR` | A certificate folder, read as the HTTP service reads it: the document is read under the native-text set (`DIR/native/`) when that set's certificate covers every page kind of the document, and otherwise under `DIR`'s own set. The choice uses `engine.evidence_gap`, the function the engine's evidence check uses, so a mixed document is never read under the native set (D-39). The certificate's scoring model is the `.model.json` beside it. stderr names the certificate applied, or says there is none. Not with `--certificate`. |
| `--model-file PATH` | A fitted confidence model (`<schema_id>.model.json` from a benchmark run). Defaults to the `.model.json` beside `--certificate` when one exists. A certificate is admitted only when its model hash equals this model's; otherwise the run is `UNCALIBRATED` and says why. |
| `--json` | Print the full `DocumentResult` as JSON instead of the human table. |
| `--out PATH` | Also save the result as JSON. |
| `--redact-pii` | Hide the values of fields flagged `"pii": true` in the schema (and table columns flagged the same way, as `<table>.<column>`) in the JSON output and the saved file. Values become `[REDACTED]`; the export records `"redacted": true`. The shipped invoice and receipt schemas (`configs/invoice.json`, `configs/cord_receipt.json`) mark no field, so with them it hides nothing. |

### Human output

```
invoice.pdf  (1 page(s), schema invoice.v1)

  ✓ invoice_number         INV-2026-0871                     0.986  p1  exact
  ✓ invoice_date           14/03/2026                        0.987  p1  exact
  ✓ supplier_name          ACME SUPPLIES LTD                 0.986  p1  exact
  ✓ total_amount           €17.041,61                        0.976  p1  exact
  ? purchase_order_number  —                                 0.935  p1  null_corroborated
      └ score 0.935 below certified threshold 0.951

  straight-through: True   review queue: 1/7   cost: $0.0182   two-pass
```

Columns: decision mark (`✓` auto-accepted, `?` review, `✗` extraction failed), field, value,
confidence, page, anchor kind. Reasons are printed under every field that is not
auto-accepted. Without a certificate the header carries
`UNCALIBRATED — no certified threshold exists for this schema.` The footer shows whether the
native-text fast path or the full two-pass run was used, and any warnings follow it.

### JSON output (`--json`, `--out`)

`--json` prints one `DocumentResult` object. Top-level keys: `doc_id`, `doc_hash`,
`schema_id`, `schema_version`, `calibrated`, `certificate_id`, `threshold`, `model`,
`backend`, `models`, `configuration`, `normalisation_spec_hash`, `sampling_control`, `n_pages`,
`straight_through`, `required_tables_block_straight_through`, `n_review`, `cost_usd`, `tokens`,
`duration_ms`, `fast_path`, `tables`, `warnings`, `created_at`, `fields`. `configuration` is
what a certificate is bound to (backend, requested models, prompt hash, switches); `models`
gives, per call, the model requested and the model the backend reported serving it.

Each entry of `fields` carries `name`, `value`, `decision` (`auto_accept` | `review` |
`failed`), `confidence`, `signals`, `provenance` (page, character span, bbox, `match_kind`,
`label_conflict`), `agreement`, `validated`, `required`, `reasons`.

With `--redact-pii`, `--out` writes the export envelope
`{"accepted_only": false, "redacted": true, "n_documents": 1, "documents": [...]}`; without
it, `--out` writes the bare `DocumentResult`.

### Examples

```bash
# Certified extraction with the committed hard-photos certificate
ledger extract invoice.pdf --schema configs/invoice.json --certificate certs/invoice.v1.json

# Machine-readable, cache off (client document); --redact-pii hides only fields flagged pii
ledger extract invoice.pdf --schema configs/invoice.json --certificate certs/invoice.v1.json \
    --json --redact-pii --no-cache --out out/invoice.json

# Use the exit code
ledger extract invoice.pdf --schema configs/invoice.json --certificate certs/invoice.v1.json \
    && echo "posted unattended" || echo "needs review"
```

---

## `ledger bench`

```bash
ledger bench --corpus MANIFEST.json --schema SCHEMA.json
             [--split {train,cal,test}] [--alpha A] [--delta D] [--few-shot N]
             [--tier {tier3_rigorous,tier1_practical}] [--allow-tier1]
             [--concurrency N] [--out DIR] [--publish-certs DIR] [--calibrate-only]
             [shared flags]
```

Calibrates on the corpus's `cal` split and measures the chosen split. **This costs model
quota.** The threshold never comes from the split being measured: the confidence score is
fitted on one half of `cal` (`cal_fit`), the threshold chosen on the disjoint other half
(`cal_thresh`), and the headline reported on `test`. Halves are split **by document**, never
by field.

| Flag | Default | What it does |
|---|---|---|
| `--corpus PATH` | required | A corpus `manifest.json` (format below). |
| `--schema PATH` | required | The schema to benchmark. |
| `--split` | `test` | Which split to measure. `test` is the only one that produces a publishable number. |
| `--alpha A` | `0.05` | The risk budget: of the fields auto-accepted, at most `alpha` may be wrong. |
| `--delta D` | `0.05` | The failure probability for a Tier-3 (PAC) certificate. When both a scalar and a line-item certificate are attempted, each is issued at `delta/2` so the joint claim holds at `delta`. |
| `--few-shot N` | `0` | Few-shot examples, drawn from the `train` split only. A `cal` or `test` document reaching a prompt raises `LeakageError`. |
| `--tier` | `tier3_rigorous` | The certificate to attempt. `tier3_rigorous` certifies `P(risk > alpha) <= delta` (PAC). `tier1_practical` bounds expected risk only, `E[risk] <= alpha`. |
| `--allow-tier1` | off | Tier 3 is attempted first (Learn-then-Test, D-31); if it is unreachable, a Tier 1 certificate is issued instead, **labelled `tier1_practical` in every artifact it touches** — a weaker guarantee, explicitly chosen, never silently substituted. Because Tier 3 now succeeds on the photos corpus, this flag yields the Tier-3 certificate there; pass `--tier tier1_practical` when you want the max-coverage Tier-1 bound on purpose. CORD still falls back to Tier 1 honestly. |
| `--concurrency N` | `4` | Parallel documents. |
| `--out DIR` | `reports` | Where the run's report is written. |
| `--calibrate-only` | off | Calibrate and stop: issue or refuse the certificates, read no test document, and write a calibration report with no accuracy figure. `--split` is ignored. The certificates are the ones a full run would issue. |
| `--publish-certs DIR` | unset | Write what this run certified into `DIR` under the names the HTTP service expects: `<schema_id>.json` (carrying `confidence_model_hash`), `<schema_id>.model.json` (the fitted scoring model the certificate is bound to — the engine refuses a certificate without it), `<schema_id>.scores.json` (the drift reference) and `<schema_id>.line_items.json`. **Anything this run did not re-issue is withdrawn from `DIR`** and the withdrawal is printed: a stale certificate is worse than none, because the service would keep applying it. A folder named `native` is the native certificate set (D-39): only a calibration whose pages were all native text may publish there, and such a calibration may publish nowhere else. A mismatch is refused before anything is written or withdrawn. |

### What a run produces

- `DIR/<corpus>-<split>-<8 hex>.md` and `.json`: the accuracy report. The Markdown headline
  states the tier, `alpha` and `delta` in words; the "Calibration health" table shows the
  Tier-1 and Tier-3 thresholds side by side (Tier 3 reads `n/a` when it did not certify), the
  measured design effect, effective sample size, distinct score values and calibration
  document count. Line items get their own section and are never averaged with scalars.
- A console summary: field exact match, false-invention rate, and, if certified, coverage at
  the chosen risk, document straight-through, observed selective risk and the certificate's
  summary line. If not certified: `UNCERTIFIED — no guarantee` followed by the gate failures.
- The kill-criteria verdicts. A tripped criterion prints as `TRIPPED (RELEASE BLOCKER)` or
  `TRIPPED (narrows the claim)`, and a release blocker makes the command exit `1`.

### Reading the result honestly

- **Coverage** is the fraction of fields auto-accepted; **document straight-through** is the
  fraction of documents whose every required field was accepted and correct. They are
  different numbers, and the second is what a client experiences.
- **Observed selective risk** on `test` must be at or below `alpha`; if it is not, K3 has
  tripped and certification is broken (a P0 defect, not a tuning problem).
- A `tier1_practical` certificate is an expectation bound. It is not a PAC bound and carries
  no meaningful `delta`; do not describe it as one.
- Every report carries the normalisation-spec hash (`75fa10e0ebd5e84c` today) and the split
  manifest hash. Two reports with different hashes are not comparable, and
  `scripts/check_regression.py` refuses to compare them.

### Examples

```bash
# The committed CORD run (Makefile target `bench-cord`)
ledger bench --corpus data/corpora/cord/manifest.json --schema configs/cord_receipt.json \
    --concurrency 6 --allow-tier1

# Certify a client's corpus and hand the certificates to the service
ledger bench --corpus client/manifest.json --schema configs/invoice.json \
    --alpha 0.05 --allow-tier1 --publish-certs /certs
# then start the service with LEDGER_CERT_DIR=/certs

# Attempt a genuine PAC certificate with no fallback (issues on photos via Learn-then-Test, D-31; refuses honestly on CORD)
ledger bench --corpus data/corpora/hard-photos/manifest.json --schema configs/invoice.json \
    --tier tier3_rigorous
```

---

## `ledger validate-schema`

```bash
ledger validate-schema SCHEMA.json
```

Loads the schema, prints its id and version hash, the count of fields, tables and rules, the
required fields, and then the generated JSON Schema. Catches duplicate names, rules that
reference fields or columns the schema does not declare (which would otherwise never fire and
look exactly like rules that always pass), and malformed rule shapes. Warns when no field is
required, because document straight-through cannot then be measured.

See `docs/SCHEMA_GUIDE.md` for authoring guidance.

---

## `ledger corpus-info`

```bash
ledger corpus-info MANIFEST.json
```

Prints the corpus name and size, the split counts, the split manifest hash, and the sizes of
the two disjoint calibration halves. Then verifies integrity: every document's content hash
against the file on disk, and that `cal` and `test` are non-empty. Any problem exits `1` with
`INTEGRITY PROBLEMS — no measurement from this corpus is valid`.

### Corpus manifest format

Documents are never committed; the manifest is the only thing under version control, and it
is verified against the files it names on every load.

```json
{
  "name": "client-invoices",
  "documents": [
    {
      "doc_id": "inv-0001",
      "path": "docs/inv-0001.pdf",
      "doc_hash": "<sha256 of the file bytes>",
      "gold": {"invoice_number": "INV-2026-0871", "total_amount": "17.041,61"},
      "meta": {}
    }
  ]
}
```

`path` is relative to the manifest's directory. **Splits are not stored**: each document's
split (`train` / `cal` / `test`, 60 / 20 / 20) is derived from its content hash, so anyone can
recompute the assignment without trusting the manifest. `scripts/make_corpus.py` and
`scripts/build_cord_corpus.py` write manifests in this format.

---

## `scripts/shadow_audit.py`

```bash
python scripts/shadow_audit.py --corpus MANIFEST.json --schema SCHEMA.json
       (--incumbent FILE [--id-column COL] | --self-test [--inject-errors])
       [--split S] [--limit N] [--out PATH] [--checkpoint PATH] [--resume]
       [--dpi N] [--no-ocr]
```

The Shadow Audit judges the values a prospect's **current** tool posted against each
document's own pixels. It needs **no labels and no model calls**: ingestion (rasterising and,
where needed, local OCR) is the only cost, and it is local. Its output is an **exposure
estimate, not a certified accuracy number**, and the report says so in its own words.

| Flag | Default | What it does |
|---|---|---|
| `--corpus PATH` | required | A corpus manifest (format above). |
| `--schema PATH` | required | The schema whose fields and rules judge the posted values. |
| `--split S` | `test` | Which split of the corpus to audit. Splits are assigned by content hash (60/20/20), so the default audits roughly a fifth of the manifest; pass `--split train` for the largest slice. There is no "all" option today. |
| `--incumbent FILE` | | What the prospect's current tool posted. **JSON**: `{"<doc_id>": {"<field>": "<posted value>", ...}, ...}`. **CSV**: one row per document; the `--id-column` column holds the document id and every other column is a posted field. Empty cells are treated as "nothing posted". |
| `--id-column COL` | `doc_id` | CSV only: the column holding the document id. The script stops with an error if the column is missing. |
| `--self-test` | off | Use each document's **own gold** as the incumbent record. Gold values are on the page by definition, so any `invented` verdict here is a false positive; this is the precision check to run before trusting the audit on real data. |
| `--inject-errors` | off | With `--self-test`: on a fraction of documents, fabricate `total_amount` (`9,999,999`, a value on no page) and swap `subtotal_price` / `total_price`, so you can see the audit catch a fabrication and a misplacement. Deterministic (seeded). |
| `--limit N` | `0` (all) | Audit only the first N documents of the split. |
| `--out PATH` | `reports/shadow_audit.md` | The Markdown report. A `.json` twin is written beside it. |
| `--checkpoint PATH` | `<out>.jsonl` | Per-document JSONL checkpoint, appended as each document completes. |
| `--resume` | off | Skip documents already in the checkpoint and reuse their findings, so a 10k-document audit survives a crash without re-ingesting what it already processed. |
| `--dpi N` | `200` | Rendering resolution for pages without a text layer. |
| `--no-ocr` | off | Disable local OCR. Scanned pages then have no readable text and every posted value on them is `unverifiable`. |

One unreadable file does not abort the batch: it is counted as an error, printed, and skipped.
Progress prints every 25 documents.

### Verdicts

Ordered worst-first. Only the first two count as **exposure**.

| Verdict | Meaning |
|---|---|
| `invented` | the posted value appears nowhere on any readable page: a fabrication |
| `contradicted` | the posted value is on the page but under a **different** field's label: a subtotal posted as the total, a due date posted as the invoice date |
| `validation_failure` | the posted record fails the schema's own arithmetic (`subtotal + tax != total`); no page needed |
| `unverifiable` | declined to judge: the page had no readable text, **or** it is a scan with no native text layer and the value did not match the OCR |
| `anchored` | found on the page under its own label; no finding |

**The invention verdict is only trusted on a native text layer (D-30).** OCR mangles printed
totals, dates and currency, so on a scanned or photographed page a value that fails to anchor
is reported `unverifiable`, not `invented`. Telling someone they fabricated a value that is
really on the page is the one thing this product must never do. Contradiction and validation
failure do not depend on this and are reported on scans too. Practically: the invention verdict
is strongest on digital or emailed PDFs.

### Output

The console summary and the Markdown report give: documents examined, posted fields
examined, a count per verdict, the **exposure rate** (invented + contradicted, over fields
examined), and **money at risk**. Money at risk is the **largest exposed money value per
affected document, summed**, never the sum of every exposed money field, because subtotal,
tax and total on one invoice are overlapping views of the same transaction and summing them
would produce a headline a prospect falsifies by checking one document. Up to 20
page-citable examples follow. Every report carries the normalisation-spec hash and the
disclaimer that this is an exposure estimate, not a bound.

### Examples

```bash
# Precision check on native-text PDFs, then prove recall with injected errors
make corpus   # deterministic synthetic invoices under data/corpora/synthetic-invoices
python scripts/shadow_audit.py --corpus data/corpora/synthetic-invoices/manifest.json \
    --schema configs/invoice.json --self-test --out reports/shadow_self_test.md
python scripts/shadow_audit.py --corpus data/corpora/synthetic-invoices/manifest.json \
    --schema configs/invoice.json --self-test --inject-errors --out reports/shadow_recall.md

# A prospect's export, resumable
python scripts/shadow_audit.py --corpus client/manifest.json --schema configs/invoice.json \
    --incumbent client/posted.csv --id-column invoice_id \
    --out out/shadow_audit.md --resume
```

The Docker form of the prospect run is in `docs/VPC_RUNBOOK.md` §6.

## `ledger drift` — does the certificate still apply to this batch?

A calibration certificate describes one population: the documents whose fused scores chose
the threshold. `ledger bench --publish-certs DIR` therefore writes that population's score
distribution beside the certificate as `<schema_id>.scores.json`, carrying the certificate's
id so the two cannot be paired wrongly. `ledger drift` compares a live batch to it.

```bash
ledger drift --reference certs/invoice.v1.scores.json --results out/batch/   # dir of extract --out files
ledger drift --reference certs/invoice.v1.scores.json --results result.json --json
```

| Flag | Meaning |
|---|---|
| `--reference` | the `<schema_id>.scores.json` published beside the certificate |
| `--results` | one `DocumentResult` JSON (from `extract --out`) or a directory of them |
| `--json` | machine-readable verdict |

It reports **PSI** on a fixed 20-bin grid and two-sample **KS D**, with **pre-registered**
thresholds (PSI < 0.10 stable · 0.10–0.20 moderate shift, still applies but re-check a labelled
sample · ≥ 0.20 shifted, **do not apply the certificate**; route the batch to review and
re-calibrate). Fewer than 30 scores on either side is **inconclusive**, which is *not* a pass.

Exit codes: `0` the certificate applies · `3` it must not be applied (shifted or inconclusive),
so a pipeline cannot ignore the verdict. PSI/KS are distribution-free heuristics with
conventional thresholds, stated as such — the guarantee lives in the certificate; the monitor
only says whether the certificate is still talking about the documents in front of it (D-33).

---

## `ledger cache purge`

```bash
ledger cache purge --cache DIR (--older-than DAYS | --all) [--json]
```

Deletes cached transcripts and OCR results from `DIR` and nothing else. It refuses a `DIR`
that is a symbolic link, never follows a link inside it, and deletes only regular files named
like a cache entry: `<64 hex characters>.json` directly in the folder, `<32 hex
characters>.json` in its `ocr` subfolder, or an unfinished write of either. An `ocr` subfolder
that is a symbolic link is left alone and reported. Any other file stays. `--cache` has no default, so the folder is always named on purpose; a benchmark's
replay cache lives in the same format, and purging it means the next run pays for every call.

| Flag | What it does |
|---|---|
| `--cache DIR` | Required. The cache folder. |
| `--older-than DAYS` | Delete entries last written more than `DAYS` days ago. |
| `--all` | Delete every entry. |
| `--json` | Print `{folder, deleted, deleted_bytes, kept, refused_links}`. |
