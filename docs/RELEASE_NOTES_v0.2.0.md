Known issue: page text from OCR is written to disk even with the cache off; fixed in 0.2.1.

# Ledger v0.2.0

**A Claude Code plugin, and three certificates recalibrated with isolated calls.**

Ledger 0.1.2 refused both published certificates, because they were calibrated before Ledger
isolated its Claude CLI calls. On 2026-12-16, stage 1 of the pre-registration in
`docs/preregistration/P2-native-invoices.md` recalibrated both corpora, calibrated a third
corpus of native-text invoices, and issued a certificate for each. This release ships them, in the
repository and in a Claude Code plugin, `ledger-extract`. No held-out test has run under them
yet. The accuracy figures in the README and `docs/RESULTS.md` are still the August test runs,
under the August certificates.

## Certificates

Each is Tier 1 (`tier1_practical`): an expected-error bound, not a PAC guarantee. At most α of
the fields a certificate accepts are expected to be wrong. Tier 3, the PAC bound, was attempted
first on each and declined. As `plugin/certs/README.md` states them:

**`45823a6451c1d6bd`** (`native/invoice.v1.json`, schema `invoice.v1`, native set). α 0.05,
δ 0.05. Calibrated on `native-invoices`, generated native-text PDF invoices. Threshold 0.6754;
0 errors in 252 calibration fields from 36 documents. Its design effect, 7.00, is above the 3.0
flag line, and its confidence model kept its prior weights because the fit split had no
incorrect field. Held-out test not yet run.

**`d6d94d3addcbf2d4`** (`invoice.v1.json`, schema `invoice.v1`, default set). α 0.05, δ 0.05.
Calibrated on `hard-photos`, generated invoice images that were then rotated, blurred and
compressed. Threshold 0.9545; 5 errors in 210 calibration fields from 30 documents. Held-out
test not yet run.

**`830e9f09a99cf6eb`** (`cord_receipt.v2.json`, schema `cord_receipt.v2`, default set). α 0.05,
δ 0.025, because δ is divided between this certificate and the line-item attempt, which used
the same calibration split. Calibrated on `cord`, public CORD-v2 receipts. Threshold 0.9070;
4 errors in 192 calibration fields from 32 documents. Line items not certified, because their
calibration was refused on three gates (`tie_mass`, `no_threshold`, `tier3_not_reachable`). Held-out test not yet run.

Ledger reads a document under the native set only when that set's certificate covers every
page of it, and under the default set otherwise.

The three runs, their run records and a check of every error the scorer counted are in
`reports/p2-stage1.md`.

## The Claude Code plugin

```
/plugin marketplace add saademad200/ledger-document-extraction
/plugin install ledger-extract@ledger-document-extraction
```

Then run `/ledger-setup`. The install step downloads the wheel attached to this release,
`ledger_extract-0.2.0-py3-none-any.whl`, and refuses it unless its SHA-256 is the one pinned in
`plugin/server/install.json`:

```
dd2c81d4f1b655721ff2519a25bc22273a2d4c23c29938af27e12a244ae44e19
```

It installs the dependencies from `plugin/server/requirements.lock`, each pinned by hash, into
the plugin's own data folder. The plugin has four tools: `ledger_check` (read-only),
`ledger_install`, `extract_document` and `ledger_purge`. It reports the engine's refusals as the
engine gives them. Its only warning of its own is for a Claude Code version that differs from
the one the certificate was calibrated on. Transcripts are cached in the plugin's data folder,
owner-only, and entries older than 7 days (by default) are deleted when the server starts. The
plugin passes `claude plugin validate` on Claude Code 2.1.348; no earlier version has been
tried.

## Other changes

- `ledger extract --certificate-dir` chooses between the default and native-text certificate
  sets, as the HTTP service does. `ledger cache purge` and `ledger --version` are new.
- The transcript cache folder is created owner-only, with a `.gitignore` and a `CACHEDIR.TAG`.
  Each entry is written owner-only.
- In `ledger bench`, a call that gets no answer now stops the run (exit `4`) instead of being
  scored as wrong fields. The subscription's usage limit is recognised and never retried.
  `--calibrate-only` issues or refuses certificates without reading a test document, and every
  report carries a run record.
- `certs/native/` holds certificates calibrated on native-text pages only (D-39).
- `ledger_install` deletes an existing `venv/` only if the plugin made it.
- `LICENSE` and the package metadata name the holder in full, Syed Saad Hasan Emad.

The full list is in `CHANGELOG.md`, under 0.2.0.

## Not in this release

- No held-out test under the new certificates. Stage 2 of the pre-registration has not run.
- Line items on CORD receipts are not certified.
- No package on PyPI. The wheel is attached to this release.
