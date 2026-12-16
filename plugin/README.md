# Ledger: document extraction with provenance

Ledger reads invoices and receipts, as PDFs or images, and returns each field's value with
the page and position it was read from. It accepts a field only under a current calibration
certificate. Every other field goes to your review, with the reason.

![Ledger's result for one generated invoice photo: seven fields, each with the value returned, the decision and the reason. Two are accepted under the certificate and five go to review, including the one misread value.](images/demo.png)

## Certificates

Three certificates ship with this version. Each is Tier 1: an expected-error bound, not a PAC
guarantee. At most α of the fields it accepts are expected to be wrong. All three were
calibrated on 2026-12-16 with Claude Code 2.1.348, and no held-out test has run under them yet.

| Schema | Certificate | Calibrated on | α | δ |
|---|---|---|---|---|
| `invoice` | `45823a6451c1d6bd`, native set | Generated native-text PDF invoices | 0.05 | 0.05 |
| `invoice` | `d6d94d3addcbf2d4` | Generated invoice images, rotated, blurred and compressed | 0.05 | 0.05 |
| `cord_receipt` | `830e9f09a99cf6eb` | Public CORD-v2 receipts | 0.05 | 0.025 |

Line items on CORD receipts are not certified. Ledger reads a document under the native set
only when that set's certificate covers every page, and under the default set otherwise.
[`certs/README.md`](certs/README.md) gives each certificate's threshold and calibration figures.

## What it adds to Claude Code

| Tool or command | What it does |
|---|---|
| `extract_document` | Reads one document. Returns each field's value, page, position and decision: accepted under a certificate, or for your review with the reason. Saves the full result only when you give a path, and never overwrites a file. |
| `ledger_check` | Reports what is installed and what is missing. Changes nothing. |
| `ledger_install` | Installs the pinned Ledger release into the plugin's own data folder. |
| `ledger_purge` | Deletes cached transcripts and OCR results, and any OCR text Ledger 0.2.0 left. Nothing else. |
| `/ledger-setup` | Runs the check, and offers the install if something is missing. |
| `/ledger-purge [days]` | Deletes cached transcripts and OCR results: all of them, or those older than `days`. |

The `extract-document` skill tells Claude to keep accepted fields apart from fields for
review, and to present review fields as unverified.

## Setup

You need Python 3.11 or later, poppler (`pdftoppm`) and a signed-in `claude` CLI. The plugin
passes `claude plugin validate` on Claude Code 2.1.348. On that version, with the plugin loaded
from the v0.2.1 tag by `--plugin-dir`, `/ledger-setup` installed Ledger 0.2.1 and
`extract_document` read the generated invoice photo shown above
([the check](https://github.com/saademad200/ledger-document-extraction/blob/stable/reports/plugin-live-check-0.2.1.md)). The v0.2.0 tag passed the same check on
a native-text invoice ([report](https://github.com/saademad200/ledger-document-extraction/blob/stable/reports/plugin-live-check-2026-12-16.md)). The marketplace
install itself has not been tried, and no other Claude Code version has. Install it
from this repository's marketplace:

```
/plugin marketplace add saademad200/ledger-document-extraction
/plugin install ledger-extract@ledger-document-extraction
```

The marketplace installs the plugin from this repository's `stable` branch, which moves only
to a release.

Then run `/ledger-setup`. The install step downloads the Ledger wheel from this repository's GitHub
release, checks it against the SHA-256 pinned in the plugin, and installs its dependencies
from PyPI, each pinned by hash. Everything goes into the plugin's data folder.

## How a document is read

Ledger reads each document with `claude -p` calls through your own `claude` CLI, under your
account. The calls use the models the certificate names, or `claude-sonnet-5` and
`claude-haiku-4-5` when there is no certificate. They are separate from your Claude Code
session, so the model you chose for the session does not change them.

A field is accepted only when the certificate covers the call. Ledger checks that the models
that served the call, the configuration and the kinds of page match the certificate. When one
does not, the field goes to review, with the reason. If your Claude Code version differs from
the one the certificate was calibrated with, the result carries a warning naming both
versions. It is a warning, not a refusal, because the calibration procedure does not bind the
CLI version.

## Your data

Claude Code adds your account email, the date, the model's name and environment details (the
folder the call runs in, the platform, the shell and the OS version) to the calls Ledger makes
through it, and sends them to Anthropic under your account. Ledger keeps out your Claude Code
memory, your user, project and local settings files with their hooks, `~/.claude/CLAUDE.md`,
and the `CLAUDE.md` and `CLAUDE.local.md` files in your project and in the folders above the
one each call runs in. Managed settings, set by an administrator, may still apply. Each call is
a `claude -p` run, so Claude Code keeps its own small records of it as for any session; Ledger
passes `--no-session-persistence`, so no transcript is saved.

*Measured on 2026-12-15 with Claude Code 2.1.347 on Linux, by
[`scripts/check_cli_isolation.py`](https://github.com/saademad200/ledger-document-extraction/blob/stable/scripts/check_cli_isolation.py). It makes a Ledger call
from a folder holding planted `CLAUDE.md`, `CLAUDE.local.md` and settings files, asks the
model to repeat every piece of context it received, and checks the echo. The method is in the
script's header.*

Ledger's own code opens no network connection while it reads a document: a test fails if a
module on that path imports a network library. Only setup downloads anything.

Ledger caches each answer, and the text OCR reads off photographed or scanned pages, so
reading the same document again makes no new call. The cache sits in the plugin's data folder
(`~/.claude/plugins/data/…`), in a folder that is owner-only and git-ignored. Entries older
than 7 days are deleted each time the plugin starts; the `retention_days` setting changes
this. With the `cache` setting off, neither is written. `/ledger-purge` deletes the cache at
any time.

Ledger 0.2.0 wrote the OCR text to `.ledger_cache/ocr/` in the data folder whatever the
`cache` setting, with the default file permissions rather than owner-only, and never deleted
it. `/ledger-setup` reports that folder if it is there, and `/ledger-purge` deletes it.

[`PRIVACY.md`](PRIVACY.md) sets out what each call sends, what is kept out of it, and what
is stored, with how each point was checked.

## Limits

- Two schemas: `invoice` (supplier invoices) and `cord_receipt` (till receipts).
- Line items on CORD receipts are not certified.
- A field can go to review even when its value is right. In the 0.2.0 live check, four of
  seven correct fields went to review with scores above the threshold, because each value
  was on the page but not under a label the field recognises; Ledger gave that reason on
  each one. In the demo above, four correct fields went to review: Ledger did not find three
  of them in the OCR text of the blurred photo, and the fourth was not under a label the
  field recognises.
- Tested on Linux. The server needs `python3` on your PATH.

MIT licence. Source, results and method:
[github.com/saademad200/ledger-document-extraction](https://github.com/saademad200/ledger-document-extraction).
