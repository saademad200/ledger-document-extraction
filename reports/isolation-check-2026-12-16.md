# Isolation check on Claude Code 2.1.348

Run on 2026-12-16 at 10:26 UTC (start), on the same machine and subscription as stage 1, with
`scripts/check_cli_isolation.py` from commit `7b3e126`. Claude Code reported `2.1.348`. It had
moved from `2.1.347`, the version the 0.1.2 isolation check ran on (2026-12-15), before the
native-invoices calibration run, which ran on 2.1.348. The check was re-run on 2.1.348 before
the hard-photos and CORD runs. Exit code `0`.

```
Ledger's call, run in ~/.local/share/ledger/cli-context  (input tokens: 578)
  PASS  positive control: the echo names the folder the call ran in
  PASS  no canary from the project's CLAUDE.md, CLAUDE.local.md or settings
  PASS  no mention of the project folder
  PASS  no line of the user's ~/.claude/CLAUDE.md (3 compared)
  PASS  no Claude Code memory index
  PASS  no settings notice

Ledger's call with CLAUDE.md files in /tmp/ledger-isolation-k0rwfyuu/above/project  (input tokens: 584)
  PASS  positive control: the echo names the folder the call ran in
  PASS  no canary from the CLAUDE.md and CLAUDE.local.md in the folder above
```

On 2.1.347 the same check took 578 and 583 input tokens (CHANGELOG, 0.1.2).
