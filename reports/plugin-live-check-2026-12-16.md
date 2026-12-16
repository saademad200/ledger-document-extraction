# Plugin live check, 2026-12-16

The `ledger-extract` plugin from the v0.2.0 tag (`3c5865b`) was loaded into a Claude Code
2.1.348 session on Linux. `/ledger-setup` found Ledger missing, `ledger_install` installed
Ledger 0.2.0 after the user agreed, and `extract_document` read one native-text invoice. All
seven values it returned match the corpus's gold values. The plugin was loaded with
`--plugin-dir`, not installed from the marketplace, so the marketplace install has not been
tried.

## How it was run

Two `claude -p` sessions were run from an empty scratch folder. Apart from their input and
output formats, both used:

```
CLAUDE_CODE_PLUGIN_CACHE_DIR=<scratch>/plugins \
claude -p --plugin-dir <checkout of v0.2.0>/plugin --setting-sources "" --tools "" \
  --allowedTools <the plugin's tools> --no-session-persistence --model claude-haiku-5-5
```

- `CLAUDE_CODE_PLUGIN_CACHE_DIR` moves Claude Code's plugin folder, and with it the plugin's
  data folder, into the scratch folder, so Ledger's venv and cache were not written under
  `~/.claude`.
- `--plugin-dir` loads the plugin for that session only. It loaded as
  `ledger-extract@inline`, version 0.2.0.
- `--setting-sources ""` kept the operator's settings, hooks and installed plugins out of the
  session.
- `--tools ""` removed every built-in tool, and `--allowedTools` allowed only the plugin's
  tools.
- `--no-session-persistence` keeps the session's transcript off disk.
- `claude-haiku-5-5` drove the session. Ledger's own calls use the models its certificate
  names, whatever model the session uses.

The account's claude.ai connectors attached to the first session; the second session's start
listed only the plugin's server. No connector tool was allowed, and none was called.

## The gate: `ledger_check` only

The first session could call only `ledger_check`, which changes nothing. It called it once
and reported Python 3.12.9, pdftoppm, Claude Code 2.1.348, Ledger not installed, the three
bundled certificates with their tier, α, δ and corpus, and the data folder
`<scratch>/plugins/data/ledger-extract-inline`. The install was to go ahead only if that
folder was in the scratch folder, and it was.

## Setup, install and one extract

The second session had three user turns, each sent after the previous one finished, and
could call the plugin's four tools.

1. `/ledger-extract:ledger-setup`. The session ran `ledger_check`, showed its report and
   asked before installing.
2. "Yes, install it." `ledger_install` reported: "Installed Ledger 0.2.0 into
   `<scratch>/plugins/data/ledger-extract-inline/venv` (wheel SHA-256
   dd2c81d4f1b655721ff2519a25bc22273a2d4c23c29938af27e12a244ae44e19 checked; dependencies
   pinned by hash)". `ledger_check` then reported `[ok] Ledger 0.2.0`.
3. `extract_document` on `data/corpora/native-invoices/documents/nat-0000.pdf`, a generated
   native-text invoice from the train split, so no document from the calibration or test
   split was read.

Ledger read the invoice under the native certificate `45823a6451c1d6bd` (threshold 0.6754).
Both of its calls were made live, with no cache hit: the Hunter on `claude-sonnet-5` and the
Mapper on `claude-haiku-4-5`, each on Claude Code 2.1.348. The result carried no warnings.

| Field | Value | Gold | Decision |
|---|---|---|---|
| invoice_number | INV14341 | INV14341 | review |
| invoice_date | 09/06/2026 | 09/06/2026 | review |
| supplier_name | Sable & Rowe LLP | Sable & Rowe LLP | review |
| subtotal | £59,248.08 | £59,248.08 | review |
| tax_amount | £11,849.62 | £11,849.62 | auto_accept |
| total_amount | £71,097.70 | £71,097.70 | auto_accept |
| purchase_order_number | (none) | (none) | auto_accept |

The four fields in review scored 0.69 to 0.78, above the threshold. They went to review
because each value is on the page but not under any label the field recognises, and Ledger
gives that reason on each one.

One document shows the plugin running end to end. It is not an accuracy measurement.

## What the run wrote outside the scratch folder

Every file under `~/.claude` was listed, with its size and modification time, before and
after each session. Claude Code sessions the operator already had open were writing there at
the same time, so each change below is attributed by its time and its session id.

Unchanged: `settings.json`, `plugins/installed_plugins.json`,
`plugins/known_marketplaces.json` and `~/.claude/CLAUDE.md` (same SHA-256), the
`plugins/data/` folder, and the modification times of `history.jsonl` and the credentials
file. No transcript was written by either session or by Ledger's calls, which also pass
`--no-session-persistence`.

Written:

- By each session: `session-env/<session id>/starter` (empty) and
  `file-history/<session id>/starter.json`. The first session also made an empty
  `projects/<scratch folder>/` folder, with an empty `memory/` folder inside.
- When the second session started: a new backup of `~/.claude.json` in `backups/`. Claude Code
  keeps a rotating set there, and an older backup was removed. The modification time of
  `~/.claude.json` itself is the moment that session ended. The open sessions also write
  that file, so the run's own change to it cannot be separated, but it holds no entry for
  the scratch folder.
- During the extract, by one of Ledger's calls: a 92-byte usage record that a built-in
  Claude Code plugin keeps, `plugins/store/cc-plugin-agents-md_builtin-b049b47b3618.json`.
  It now names that call's session. Ledger passes the CLI only an allowlisted environment,
  so `CLAUDE_CODE_PLUGIN_CACHE_DIR` did not reach its calls, and they used the default plugin
  folder.

## Not tested

- The marketplace install (`/plugin marketplace add`, then `/plugin install`). It writes
  `known_marketplaces.json` and `installed_plugins.json`, which this check left untouched.
- An interactive session. Both sessions were `claude -p`.
- Any Claude Code version other than 2.1.348, and any platform other than Linux.
- Any document but one native-text invoice: no image page, and no `cord_receipt` document.
