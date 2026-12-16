# Ledger v0.2.1

**A privacy fix: OCR page text is no longer written to disk with the cache off.**

Every release up to and including 0.2.0 wrote the text OCR read off a photographed or scanned
page to `.ledger_cache/ocr/` in the folder Ledger ran from, whatever `--cache` or `--no-cache`
said, and in the HTTP service with transcript persistence off. The files took their
permissions from the umask, so under a common umask such as 002 other users could read them.
The folder had no `.gitignore`, and nothing deleted it. The plugin runs Ledger from its data
folder, so 0.2.0 wrote the text there even with its `cache` setting off.

## What 0.2.1 does

- OCR results are kept only in the transcript cache's `ocr` subfolder, `<cache>/ocr`, and only
  when a page needs OCR. Ledger creates the folder owner-only (`0700`, entries `0600`), with a
  `.gitignore` holding `*` and a `CACHEDIR.TAG`.
- With `--no-cache`, or with persistence off in the service, OCR results stay in memory and
  nothing is written.
- `ledger cache purge` deletes OCR results under the same age rule as transcripts.
- In the plugin, retention and `/ledger-purge` cover them. `/ledger-setup` reports a folder
  0.2.0 left in the plugin's data folder, and `/ledger-purge` deletes it. Ledger never
  deletes anything outside the plugin's data folder on its own.

## If you ran 0.2.0 or earlier

Look for a `.ledger_cache/ocr` folder in each folder you ran the Ledger CLI or service from:

```bash
find ~ -type d -path '*/.ledger_cache/ocr' 2>/dev/null
```

Each `.json` file in it holds the text of one page image. Delete the folder, and the
`.ledger_cache` folder above it if nothing else is in it. If Ledger ran inside a git
repository, `git log --all --oneline -- ':(glob)**/.ledger_cache/**'` prints nothing when the
folder was never committed.

Plugin users: update the plugin, run `/ledger-setup` to install 0.2.1, then `/ledger-purge`.

## What does not change

No extraction result and no certificate. OCR reads the same text whether or not it is kept.
The hard-photos calibration was run again from its cached transcripts, with every page OCR'd
afresh by 0.2.1 and no `claude` CLI on the path, so no live call could be made. It gave the
stage-1 report's 210 calibration outcomes and its threshold, 0.9545402759305851, exactly. The
62 OCR files it wrote are byte-identical to the files 0.2.0 wrote for the same images. The
three certificates of 0.2.0 ship unchanged, and no held-out test has run under them yet.

## The plugin

The install step downloads the wheel attached to this release,
`ledger_extract-0.2.1-py3-none-any.whl`, and refuses it unless its SHA-256 is the one pinned in
`plugin/server/install.json`:

```
040a6dda1b008a6ec491bc9c0bd70911cfcc9556a5f3c672e5defbfce97d3f4d
```

The plugin also has an icon now, drawn in code from `design/icon/icon.svg`.

The full list is in `CHANGELOG.md`, under 0.2.1.
