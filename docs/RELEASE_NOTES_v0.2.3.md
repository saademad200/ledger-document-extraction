# Ledger v0.2.3

**A plugin release: no link in the plugin's README or privacy page points outside the plugin
folder any more. Ledger's own code is unchanged apart from its version number.**

## What changes for plugin users

- **Links that leave the plugin folder are absolute.** Claude's plugin directory reads only
  this repository's `plugin/` folder, so six relative links from the plugin's README and
  privacy page into the rest of the repository could break in the listing: the two
  live-check reports, `scripts/check_cli_isolation.py` (twice) and `src/ledger/backends.py`
  (twice). Each is now a GitHub URL on the `stable` branch, which moves only to a release.
  The two into `backends.py` open at the lines the privacy page cites, 570–582 and 357.
- **Tests keep it that way.** A new test fails if a link in `plugin/` leads outside the
  folder, or if a link to a file of this repository does not go through `stable`; it also
  checks that each target exists. The privacy page's test now checks that each line anchor
  names the lines the text cites.

## What does not change

The 0.2.3 wheel differs from the 0.2.2 wheel only in the version number, in `ledger/api.py`
and the wheel's metadata. No extraction result or schema changes. The three certificates
ship unchanged, and no held-out test has run under them yet.

## The plugin

The install step downloads the wheel attached to this release,
`ledger_extract-0.2.3-py3-none-any.whl`, and refuses it unless its SHA-256 is the one pinned in
`plugin/server/install.json`:

```
bc6d5affa0acbf0b22d2c5a118d8204cdf8b981a9c2e3d5403fe67d06124dd71
```

Plugin users: update the plugin, then run `/ledger-setup`, which replaces the Ledger it
installed before with 0.2.3.

The full list is in `CHANGELOG.md`, under 0.2.3.
