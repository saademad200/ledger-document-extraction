# Privacy: the Ledger plugin

This page covers `ledger-extract`, the Claude Code plugin for Ledger, from version 0.2.2. It
says what the plugin sends, to whom, what it keeps on your computer, and for how long.

## In short

Ledger runs on your computer. It sends each document you ask it to read to Anthropic, through
your own `claude` CLI and under your own Claude account, and to no one else. It keeps the
model's answers and the text OCR reads off photographed or scanned pages in the plugin's data
folder, owner-only, for 7 days unless you change that. Nothing is sent to the plugin's author.

## What a call sends, and to whom

When Claude reads a document with the plugin, Ledger makes one or two `claude -p` calls: a
first reading, and a second unless the first is corroborated. It repeats a call that fails.
Each call sends:

- the document: a PDF with a text layer is sent whole, titled with its file name; any other
  document is sent as images of its pages, at most 20;
- the list of fields to find, with their descriptions, and Ledger's instructions.

The calls go through your `claude` CLI to Anthropic, under your account, and Anthropic's terms
and privacy policy for your account apply to them.

Claude Code adds your account email, the date, the model's name and environment details (the
folder the call runs in, the platform, the shell and the OS version) to each call. This was
measured on 2026-12-15 with Claude Code 2.1.347 on Linux, by
[`scripts/check_cli_isolation.py`](https://github.com/saademad200/ledger-document-extraction/blob/stable/scripts/check_cli_isolation.py).

## What Ledger keeps out of a call

- **Your memory and instructions.** Your Claude Code memory, `~/.claude/CLAUDE.md`, and the
  `CLAUDE.md` and `CLAUDE.local.md` files in your project and in the folders above the one
  each call runs in. Measured by the same script. Ledger also sets
  `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`.
- **Your settings files and their hooks.** Ledger passes `--setting-sources ""` and never
  passes `--settings` ([`src/ledger/backends.py`](https://github.com/saademad200/ledger-document-extraction/blob/stable/src/ledger/backends.py#L570-L582), lines 570–582).
  On Claude Code 2.1.348, a hook in a project settings file did not run in a call made with
  Ledger's flags, while the same hook passed with `--settings` did. The same flag excludes
  your user and local settings files, as Claude Code's documentation describes it. Managed
  settings, which an administrator sets for a computer or an organisation, may still apply
  to Ledger's calls, and so may their hooks.
- **Tools.** Each call runs with `--tools ""` and `--strict-mcp-config`, so the model has no
  tools and no MCP servers in it.
- **Your environment.** Ledger passes a call only the environment variables on a fixed list
  ([`src/ledger/backends.py`](https://github.com/saademad200/ledger-document-extraction/blob/stable/src/ledger/backends.py#L357), from line 357): the path, the
  home folder, your Claude sign-in, locale, proxy and certificate settings, and a few that
  macOS and Windows need. No other variable is passed, so an `ANTHROPIC_API_KEY` in your
  environment never reaches the calls.
- **A transcript.** Each call is a `claude -p` run, so Claude Code keeps its own small records
  of it as for any session; Ledger passes `--no-session-persistence`, so no transcript is
  saved.

## What is stored on your computer

The plugin keeps its files in the data folder Claude Code gives it,
`~/.claude/plugins/data/…`:

| Folder | What it holds |
|---|---|
| `venv/` | Ledger and its dependencies, installed by `/ledger-setup`. |
| `downloads/` | The Ledger wheel that setup downloaded. |
| `cache/` | One file per call: the field values the model returned and its reasoning, in plaintext, with token counts, the model's name and timing. The reasoning can quote the document, names included. The document itself is not stored. |
| `cache/ocr/` | For a photographed or scanned page, the text OCR read off it, with each word's position. |
| `cli-context/` | The empty folder each call runs in. |

Ledger creates the cache folders owner-only, with a `.gitignore` holding `*`, and writes
each entry owner-only. Entries older than 7 days are deleted each time the plugin starts; the
`retention_days` setting changes this. `/ledger-purge` deletes them at any time. With the
`cache` setting off, no answer and no OCR text is kept.

A PDF read as page images is rendered into a temporary folder, which Ledger deletes when it
finishes reading.

The result comes back to Claude in your conversation, so Claude Code keeps it with the rest
of the conversation. The plugin saves it to a file only when you give a path. It writes that
file owner-only and never overwrites an existing one.

Ledger 0.2.0 wrote the OCR text to `.ledger_cache/ocr/` in the data folder whatever the
`cache` setting, with the default file permissions rather than owner-only, and never deleted
it. `/ledger-setup` reports that folder if it is there, and `/ledger-purge` deletes it.

## What the plugin downloads

Only setup downloads anything. `/ledger-setup` fetches the Ledger wheel from this
repository's GitHub release and refuses it unless its SHA-256 matches the one pinned in the
plugin. It installs the dependencies from PyPI, each pinned by hash. GitHub shows the author
how many times the wheel has been downloaded, as it does for every release; the author sees
nothing else about you.

Ledger's own code opens no network connection while it reads a document: a test fails if a
module on that path imports a network library. The `claude` CLI it starts is what connects
to Anthropic.

## Personal data

Invoices and receipts can hold personal data, such as names, addresses, and contact or
payment details. Ledger reads only the documents you ask it to read. The whole document goes
to Anthropic in each call, as described above, so everything printed on it is sent. Ledger
does not redact: neither of the plugin's schemas marks a field as personal data.

## Deleting what Ledger keeps

`/ledger-purge` deletes the cached answers and OCR text. Deleting the plugin's data folder
removes everything the plugin keeps there, Ledger included. A result you saved to a path
of your own stays until you delete it. What Anthropic received under your account is kept
under Anthropic's terms; Ledger cannot delete it.

## Contact

Questions and problems: [the repository's issues](https://github.com/saademad200/ledger-document-extraction/issues).
The plugin is published by Syed Saad Hasan Emad under the MIT licence.

## Changes to this page

This page changes only in a release, and `CHANGELOG.md` records each change. The plugin's
listing links to the copy on the `stable` branch, which moves only to a release.
