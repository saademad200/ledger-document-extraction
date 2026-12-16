# Plugin live check for 0.2.1, 2026-12-16

The `ledger-extract` plugin from the v0.2.1 tag (`d9cbae1`) was loaded into a Claude Code
2.1.348 session on Linux, the same way as the 0.2.0 check
([`plugin-live-check-2026-12-16.md`](plugin-live-check-2026-12-16.md)). `/ledger-setup`
found Ledger missing, `ledger_install` installed Ledger 0.2.1 after the user agreed, and
`extract_document` read one generated invoice photo. This run also made the plugin's demo
image. The plugin was loaded with `--plugin-dir`, so the marketplace install has still not
been tried.

## How it was run

`git archive v0.2.1 plugin` unpacked the tagged plugin into an empty scratch folder. One
`claude -p` session then sent three turns, from an empty working folder:

```
CLAUDE_CODE_PLUGIN_CACHE_DIR=<scratch>/plugins \
claude -p --plugin-dir <scratch>/src/plugin --setting-sources "" --tools "" \
  --allowedTools <the plugin's tools> --no-session-persistence --model claude-haiku-5-5 \
  --input-format stream-json --output-format stream-json --verbose
```

The flags do what they did in the 0.2.0 check: the plugin's data folder sits in the scratch
folder, the plugin loads for this session only (as `ledger-extract@inline`, version 0.2.1),
and only the plugin's tools are allowed.

## Setup, install and one extract

1. `/ledger-extract:ledger-setup`. `ledger_check` reported `[missing] Ledger is not
   installed`, Python 3.12.9, poppler, Claude Code 2.1.348 and the three certificates.
2. "Yes, install it." `ledger_install` reported "Installed Ledger 0.2.1 … (wheel SHA-256
   040a6dda1b008a6ec491bc9c0bd70911cfcc9556a5f3c672e5defbfce97d3f4d checked; dependencies
   pinned by hash)". The wheel came from the v0.2.1 GitHub release. `ledger_check` then
   reported `[ok] Ledger 0.2.1`.
3. `extract_document` on `data/corpora/hard-photos/documents/inv-0002.jpg`, a generated
   invoice photo from the train split, so no document from a calibration or test split was
   read.

Ledger read the photo under `d6d94d3addcbf2d4` (threshold 0.9545). Both calls were made
live: the Hunter on `claude-sonnet-5` and the Mapper on `claude-haiku-4-5`, each on Claude
Code 2.1.348. The result carried no warnings. "Correct" below is Ledger's own comparison,
`ledger.normalise.values_equal`, against the corpus's generated values.

| Field | Value returned | Generated value | Decision | Correct |
|---|---|---|---|---|
| invoice_number | IN74270/03 | IN74270/03 | review | yes |
| invoice_date | 4 October 2024 | 4 October 2024 | review | yes |
| supplier_name | Orion Fabrication SARL | Orion Fabrication SARL | auto_accept | yes |
| subtotal | €15,578.25 | €15.578,35 | review | no |
| tax_amount | €2,959.89 | €2.959,89 | review | yes |
| total_amount | €18,538.24 | €18.538,24 | auto_accept | yes |
| purchase_order_number | PO-77576 | PO-77576 | review | yes |

Both accepted fields are correct. The misread subtotal went to review, and so did four correct
fields. Ledger did not find the invoice number, the date, the subtotal or the tax amount in the
OCR text of the blurred photo, and sent each to review as "value could not be located anywhere
in the document text (possible hallucination)". The purchase order number was on the page,
but not under a label the field recognises. One document shows the plugin running end to end. It is not an accuracy
measurement.

The fix in 0.2.1 held: the OCR text went to `cache/ocr/` in the plugin's data folder, written
`-rw-------` in a `drwx------` folder, and no `.ledger_cache` folder was created.

The result as returned, the photo and its generated values are in `design/demo/`.

## What the run wrote outside the scratch folder

Every file under `~/.claude` was listed, with its size and modification time, before and
after the run.

Unchanged: `settings.json`, `plugins/installed_plugins.json`,
`plugins/known_marketplaces.json` and `~/.claude/CLAUDE.md` (same SHA-256), the
`plugins/data/` folder, and the credentials file's modification time.

Changed, all Claude Code's own records: one empty project folder for the scratch working
folder, holding an empty `memory/` folder; session records (`session-env/`, `sessions/`);
the model catalogue cache; and the built-in plugins' store records. No transcript was
written: neither the session nor Ledger's calls saved one. Changes made at the same time by
other Claude Code sessions on the machine (their file history and session records) are not
listed here.

## Not tested

- The marketplace install (`/plugin marketplace add`, then `/plugin install`). Since 0.2.2
  the marketplace takes the plugin from the `stable` branch through a `git-subdir` source,
  which no install has used yet.
- Any Claude Code version but 2.1.348, and any platform but Linux.
