---
description: Check Ledger's setup, and install Ledger if it is missing
---

Run the `ledger_check` tool and show its report as it is.

- If it reports Ledger missing or a different version, offer to run `ledger_install`, and run
  it only after the user agrees. It downloads the pinned Ledger wheel from GitHub and its
  dependencies from PyPI into the plugin's own data folder. Then run `ledger_check` again.
- If pdftoppm (poppler) or the claude CLI is missing, give the install hint from the report.
  Do not install system packages yourself.
