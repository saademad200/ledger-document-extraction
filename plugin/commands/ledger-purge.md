---
description: Delete Ledger's cached transcripts and OCR results (all, or those older than N days)
argument-hint: "[days]"
---

Call the `ledger_purge` tool.

- If the argument is a number, pass it as `older_than_days`: $ARGUMENTS
- If there is no argument, or it is `all`, pass `all: true`.

Report what the tool says it deleted and kept. It touches nothing but cached transcripts, OCR
results, and the OCR page text Ledger 0.2.0 left in the plugin's data folder.
