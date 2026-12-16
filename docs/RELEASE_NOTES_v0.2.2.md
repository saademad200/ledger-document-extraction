# Ledger v0.2.2

**A plugin release: one option removed, a new install source, a privacy page and a corrected
claim. Ledger's own code is unchanged apart from its version number.**

## What changes for plugin users

- **`redact_pii` is removed.** The plugin's `redact_pii` option hid nothing with the shipped
  schemas, because neither marks a field as personal data; removed. A call that still passes
  it is refused with that reason, so a request for redaction never comes back unredacted
  without saying so. The CLI keeps `--redact-pii` for schemas that flag fields `pii`.
- **The marketplace installs from `stable`.** The plugin now comes from `plugin/` on the
  `stable` branch, a `git-subdir` source with `"ref": "stable"`, instead of from the default
  branch. `stable` sits at the latest release tag and moves only forward to the next one, so
  a change merged into `main` reaches you at the next release. `claude plugin validate
  --strict` accepts this source on Claude Code 2.1.348; no marketplace install has used it
  yet.
- **A privacy page.** `plugin/PRIVACY.md` sets out what each call sends and to whom, what
  Ledger keeps out of a call, what is stored on your computer and for how long, and what setup
  downloads. The listing links to it.
- **A corrected claim.** The README's "Your data" said Ledger keeps out "your Claude Code
  memory and settings". That was too broad. It now names your user, project and local
  settings files, and says that managed settings, which an administrator sets, may still
  apply to Ledger's calls.

## Also in the plugin

- The README shows one real run on the v0.2.1 tag: a generated invoice photo read under
  certificate `d6d94d3addcbf2d4`. It is one document, not an accuracy measurement; the run is
  in `reports/plugin-live-check-0.2.1.md`.
- A new limit in the README: a field can go to review even when its value is right.
- `plugin.json` gains `documentationUrl`, `supportUrl` and `privacyPolicyUrl`, and `homepage`
  now points at `stable`.

## What does not change

The 0.2.2 wheel differs from the 0.2.1 wheel only in the version number, in `ledger/api.py`
and the wheel's metadata. No extraction result or schema changes. The three certificates ship
unchanged, and no held-out test has run under them yet.

## The plugin

The install step downloads the wheel attached to this release,
`ledger_extract-0.2.2-py3-none-any.whl`, and refuses it unless its SHA-256 is the one pinned in
`plugin/server/install.json`:

```
89191efd237b2970045486a9ed241c9a12d0fd86990ffc48e5657e7c8161ba80
```

Plugin users: update the plugin, then run `/ledger-setup`, which replaces the Ledger it
installed before with 0.2.2.

The full list is in `CHANGELOG.md`, under 0.2.2.
