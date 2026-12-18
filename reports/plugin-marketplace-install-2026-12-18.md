# Plugin marketplace install, 2026-12-18

The first install of `ledger-extract` from this repository's own marketplace, on Claude Code
2.1.352 on Linux. Every earlier check loaded the plugin with `--plugin-dir`
([0.2.0](plugin-live-check-2026-12-16.md), [0.2.1](plugin-live-check-0.2.1.md)). This one
tested the step those skipped: the marketplace fetching `plugin/` from the `stable` branch.

The marketplace added and the plugin installed, from `stable` at `3a1152f` (v0.2.3). The
installed files are byte-identical to `plugin/` at that commit. No session was started, so no
tool of the plugin ran and no model call was made. The plugin directory listing is not part
of this: the founder decided on 2026-12-18 to stay off it.

## How it was run

Claude Code ran with both of its storage folders pointed at an empty scratch folder, so the
marketplace, the plugin and their records went there and not under `~/.claude`:

```
export CLAUDE_CONFIG_DIR=<scratch>/cfg CLAUDE_CODE_PLUGIN_CACHE_DIR=<scratch>/cfg/plugins
claude plugin marketplace add saademad200/ledger-document-extraction --json
claude plugin install ledger-extract@ledger-document-extraction --json
claude plugin list --json
claude plugin configure ledger-extract@ledger-document-extraction
```

The folder held no sign-in, and none of these commands asked for one.

## What a new user sees

| Step | Time | Result |
|---|---|---|
| `marketplace add` | 15.7 s | "SSH not configured, cloning via HTTPS: https://github.com/saademad200/ledger-document-extraction.git", then "Successfully added marketplace: ledger-document-extraction (declared in user settings)". |
| `install` | 4.7 s | "Successfully installed plugin: ledger-extract@ledger-document-extraction (scope: user)", then "2 userConfig options not yet set — run /plugin configure ledger-extract@ledger-document-extraction in Claude Code, or pass --config KEY=VALUE." |
| `configure` | — | "cache — Cache transcripts (optional, not set)" and "retention_days — Days to keep cached transcripts (optional, not set)". |

Both commands exited 0 and wrote nothing to standard error.

## What was installed

- `installed_plugins.json` records version `0.2.3` and `gitCommitSha`
  `3a1152f8d6fa759668431da17fb3d34ed44680ef`. That is `stable`, so the `git-subdir` source
  resolved `"ref": "stable"`.
- The plugin sits in `cache/ledger-document-extraction/ledger-extract/0.2.3/`. Its 26 files
  are identical to `plugin/` at `3a1152f` (`diff -r` against `git archive 3a1152f plugin`).
  The one extra file, `.in_use`, is Claude Code's own.
- `claude plugin list` shows it enabled, with its MCP server `ledger` and the
  `ledger-extract` namespace.

## The two unset options

The install message reports two options not set: `cache` and `retention_days`. The server
reads an unset or unsubstituted value as no value (`_setting` in `server/ledger_mcp.py`), so
it uses its defaults, cache on and 7 days, the same defaults as `plugin.json`. Whether Claude
Code starts the server while these options are unset was not tested, because no session was
started.

## What was written outside the scratch folder

`~/.claude` was listed before and after (names, sizes and times), and its config files were
hashed:

- the settings files, `installed_plugins.json`, `known_marketplaces.json`, `CLAUDE.md` and
  `plugins/data/` did not change;
- no path under `~/.claude` names the marketplace, the plugin or the test, before or after;
- `~/.claude.json` held one entry matching the search before and one after;
- what did change belongs to other sessions running at the same time, and to the session
  that ran the test: their transcripts, file history and session folders, a `.claude.json`
  backup rotation, a guard file and one built-in plugin's store record.

Nothing was deleted.

## Not tested

- A session after the install: `/ledger-setup`, `ledger_install` and `extract_document`
  from the marketplace copy, and the time from install to the first tool answer. The
  server's behaviour after loading was checked live on 0.2.1 with `--plugin-dir`.
- Starting the server with both options unset.
- Any Claude Code version but 2.1.352, and any platform but Linux.
