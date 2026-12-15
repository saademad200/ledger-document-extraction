# Ledger v0.1.2

**Each Claude CLI call is isolated from the operator's own Claude Code context.**

Ledger 0.1.1 let the Claude CLI add the operator's own context to every call: the user's
`~/.claude/CLAUDE.md`, the working folder's `CLAUDE.md` and `CLAUDE.local.md`, notices from the
user's settings and the Claude Code memory index. From 0.1.2 each call runs with no settings
sources, with auto-memory off, with an allowlisted environment and in an empty folder Ledger
owns. No settings sources (`--setting-sources ""`) is what keeps the `CLAUDE.md` files out,
from the working folder and every folder above it; the empty folder is a second guard. Checked
against Claude Code 2.1.347 with `scripts/check_cli_isolation.py`: Ledger's call took 578 input
tokens and carried none of that context, while the same call made the 0.1.1 way took 1,084 and
carried the project's `CLAUDE.md`, the user's `CLAUDE.md` and a settings notice.

## Nothing auto-accepts until the next calibration

Ledger 0.1.2 refuses both published certificates, `certs/invoice.v1.json` and
`certs/cord_receipt.v2.json`, because they were calibrated before Ledger isolated its calls.
When those calls were recorded, the Claude Code memory index did not exist and
`~/.claude/CLAUDE.md` was empty, but not everything the August CLI added was recorded. Every
field goes to review, with the reason on the output, until they are recalibrated; `make demo`
does the same. The published accuracy numbers are unchanged.

## Changes

- **Isolation.** `--setting-sources ""`, `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, only the
  environment variables in `ledger.backends.CLI_ENV_ALLOWLIST` (each with its reason), and an
  empty 0700 folder in Ledger's data folder (`LEDGER_DATA_DIR`, else `CLAUDE_PLUGIN_DATA`, else
  the platform's per-user data folder) as the working folder. A call refuses to start if that
  folder holds anything.
- **Cache.** An isolated call is never answered from a transcript recorded without isolation.
  Older entries keep their keys and stay readable; replaying a run recorded before 0.1.2 needs
  Ledger 0.1.1.
- **Certificates.** A certificate's binding records `context_isolation`, and a certificate
  calibrated before isolation is refused with that reason.
- **Correction to 0.1.1.** The 0.1.1 notes say a `CLAUDE.md` in the working folder was not
  loaded. After the CLI was reinstalled later on 2026-12-15, still reporting 2.1.347, it was.
  No such file is in the repository, its history or its parent folders.
- **Binding.** `context_isolation` is taken from the backend, so a backend that declares none
  binds 0 and its certificate claims no isolation. Both shipped backends declare 1; the
  Messages API receives exactly the request Ledger builds.
- **Tests.** `tests/test_cli_isolation.py` (21 tests, run in CI) and
  `scripts/check_cli_isolation.py` for the real CLI, including a call with `CLAUDE.md` files in
  the folder above (it uses quota, so CI does not run it).

## Known limitations

- **What the CLI still adds cannot be removed on a subscription:** the account email, the
  date, a line naming the model, and environment details (the isolation folder's path, the
  platform, the shell, the OS version).
- Everything listed under "Known limitations" in `docs/RELEASE_NOTES_v0.1.1.md` still applies.

The full account is in `CHANGELOG.md` and `docs/DECISIONS.md` (D-38).
