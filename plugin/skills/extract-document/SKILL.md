---
name: extract-document
description: Use when the user asks to extract, read or pull fields out of an invoice, receipt or similar document (PDF or image) and wants values they can check against the page. Runs Ledger's extract_document tool and keeps accepted fields apart from fields for review.
---

# Extracting a document with Ledger

1. Call `extract_document` with the document's absolute path. Use `schema: "cord_receipt"`
   for a till receipt and `schema: "invoice"` (the default) for a supplier invoice. Pass `out`
   only when the user asks for the result saved; it must be a path that does not exist yet.
2. If the tool says Ledger is not installed, tell the user to run `/ledger-setup`. Do not
   read the document yourself and present the values as Ledger's.
3. Present the result in this order:
   - The certificate line exactly as the tool gives it. When it says no certificate is
     current, say that every field is for review.
   - Fields accepted under the certificate, with their page.
   - Fields for review, with the page, position and reason the tool gives. Call them
     unverified. Never call them verified, confirmed or checked, and do not round, reformat
     or correct their values.
   - Any warning the tool gives, word for word.
4. If the user asks you to fix a value, say what the page shows and that the change is
   theirs. Ledger's output stays as Ledger produced it.
