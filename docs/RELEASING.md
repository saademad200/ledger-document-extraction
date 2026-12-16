# Releasing

## The plugin's wheel pin

`plugin/server/install.json` pins the Ledger wheel that `ledger_install` downloads, by URL and
SHA-256. The plugin refuses any other file, so the pinned hash must describe the uploaded file
byte for byte. Build the wheel once and never rebuild it after hashing:

1. Set the version in `pyproject.toml`, `uv.lock` (the `ledger-extract` entry),
   `src/ledger/api.py`, `plugin/.claude-plugin/plugin.json` and `plugin/server/install.json`.
   `test_one_version_everywhere` fails while they differ.
2. Build once: `uv build --wheel`. Keep this file; it is the release.
3. Hash it: `sha256sum dist/ledger_extract-<version>-py3-none-any.whl`.
4. Write the URL
   (`https://github.com/saademad200/ledger-document-extraction/releases/download/v<version>/<wheel name>`)
   and the hash into `plugin/server/install.json`. Commit.
5. Tag `v<version>` on that commit and push the branch and the tag by explicit refspec.
6. Create the GitHub release for the tag and upload the same file from step 2.
7. The `release check` workflow runs when the release is published. It downloads the attached
   wheel and fails if its SHA-256 differs from the pin. Run it by hand with
   `LEDGER_RELEASE_CHECK=1 pytest -m release`.
8. After the release PR is merged into `main`, move `stable` to the tag (below).

If the check fails, do not replace the asset with a rebuild: pin the hash of the file that is
attached, or start again from step 2 with a new version.

## The `stable` branch

`stable` sits at the latest release tag. Two things read it:

- the marketplace, which installs the plugin from `plugin/` on `stable`
  (`.claude-plugin/marketplace.json`, a `git-subdir` source with `"ref": "stable"`);
- the plugin's listing, whose `homepage`, `documentationUrl` and `privacyPolicyUrl` in
  `plugin.json` point at `stable`.

So a change merged into `main` reaches plugin users and the listing only at the next release.

Move `stable` only forward, only to a release tag, and only after that release's check has
passed:

```bash
git push origin "v<version>^{commit}:refs/heads/stable"
```

A plain push like this fails unless it is a fast-forward. Never force-push `stable`, and
never point it at a commit without a release tag.

One exception to waiting: if a listing text, such as the plugin README, `PRIVACY.md`, a
description in `plugin.json` or a tool's description, is found to be false, cut a patch
release for it rather than wait for the next planned one.

Release branches may be named `release/v<version>`. The portal branch is `stable`, not
`release`, because git cannot hold a branch `release` beside branches `release/...`.

## The bundled certificates

`plugin/certs/` holds byte copies of `certs/` and `certs/native/`, and a test fails if they
differ. When a certificate in `certs/` is replaced, copy the new files into `plugin/certs/` in
the same commit and rewrite its entry in `plugin/certs/calibration.json` from the new
calibration report. When a held-out test runs
under a certificate, change `held_out_test` in `calibration.json`, the test that expects
`not yet run`, `plugin/README.md` and `plugin/certs/README.md` together, in one commit.

## Before announcing a release

Install the plugin from the marketplace in a Claude Code session and run `/ledger-setup` and
one `extract_document`. Put the Claude Code version this was done on in the setup line of
`plugin/README.md`.

**Open: the marketplace install.** The 0.2.0 check ran on 2026-12-16 on Claude Code
2.1.348, with the plugin loaded from the v0.2.0 tag by `--plugin-dir`, so that the operator's
`~/.claude` settings and plugin records stayed untouched
([report](../reports/plugin-live-check-2026-12-16.md)). The marketplace route,
`/plugin marketplace add` and then `/plugin install`, writes `known_marketplaces.json` and
`installed_plugins.json`, and has not been tried for any release. Run it where those writes
are acceptable, then update the setup line and close this item. Since 0.2.2 the
marketplace takes the plugin from the `stable` branch through a `git-subdir` source.
`claude plugin validate --strict` accepts that source on 2.1.348, but no install has used it
yet.
