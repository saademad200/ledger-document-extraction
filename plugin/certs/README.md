# Certificates

No certificate is current, so this folder holds none. Every field Ledger reads goes to your
review, with the page and position it came from.

A certificate released with a later version of the plugin goes here: the default set in this
folder, and a set for native-text PDFs in `native/`. `ledger extract --certificate-dir` reads
a document under the native set only when that set's certificate covers every page of it.
