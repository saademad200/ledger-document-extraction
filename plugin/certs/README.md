# Certificates

This folder holds the certificates this plugin version ships, copied byte for byte from the
repository's `certs/` folder. Stage 1 of the pre-registration in `docs/preregistration/P2-native-invoices.md` issued
all three on 2026-12-16, on Claude Code 2.1.348, from calibration splits only. Each is Tier 1
(`tier1_practical`): an expected-error bound, not a PAC guarantee. At most α of the fields a
certificate accepts are expected to be wrong. Tier 3, the PAC bound, was attempted first on
each and declined.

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

`calibration.json` names each certificate's calibration report and copies the run's start, end
and Claude Code version from that report's run record. It also records that no held-out test
has run and, for CORD, that line items are not certified. A test checks it against the
reports.
