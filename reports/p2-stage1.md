# P2 stage 1: the three calibration splits, 2026-12-16

This is stage 1 of the pre-registration in
[`docs/preregistration/P2-native-invoices.md`](../docs/preregistration/P2-native-invoices.md).
It ran the three pre-registered `ledger bench --calibrate-only` commands from `main` at
`7b3e126`, one after the other, through the Claude CLI on a subscription. No API key was used.
Each run read its corpus's calibration splits and nothing else, so this page makes no accuracy
claim.

## Decisions, as the procedure gave them

| Corpus | Decision | Tier | α, δ | Threshold | Coverage | Observed risk | Fields (documents) | Design effect, n_eff |
|---|---|---|---|---|---|---|---|---|
| `native-invoices` | Certificate issued, `45823a6451c1d6bd` (`certs/native/invoice.v1.json`) | `tier1_practical` | 0.05, 0.05 | 0.6754 | 1.000 | 0.000 (0 of 252) | 252 (36) | 7.00, 36 |
| `hard-photos` | Certificate issued, `d6d94d3addcbf2d4` (`certs/invoice.v1.json`) | `tier1_practical` | 0.05, 0.05 | 0.9545 | 1.000 | 0.024 (5 of 210) | 210 (30) | 1.31, 161 |
| `cord` | Scalar certificate issued, `830e9f09a99cf6eb` (`certs/cord_receipt.v2.json`); line items refused | `tier1_practical` | 0.05, 0.025 | 0.9070 | 1.000 | 0.021 (4 of 192) | 192 (32) | 2.50, 77 |

Each certificate is an expectation bound: at most α of the fields it auto-accepts are expected
to be wrong. It is not a PAC guarantee. On every corpus Tier 3 (Learn-then-Test) was attempted
first and declined: p=0.157779 on native-invoices and p=0.057505 on hard-photos, both against
δ=0.05, and p=0.193711 on CORD against δ=0.025. Tier 1 was issued under the pre-registered
`--allow-tier1`. CORD's δ is split two ways because line items were attempted on the same
split. The line-item attempt failed three gates: `tie_mass` (47 distinct scores across 92
fields, 50 needed), `no_threshold` and `tier3_not_reachable`. Line items on CORD remain
uncertified.

Each report lists its certificate's flags. Besides the Tier 3 refusal, native-invoices carries
two. Its design effect, 7.00, is above the 3.0 flag line. Its confidence model kept its prior
weights, because the fit split had no incorrect field to learn from.

The two certificates in `certs/` replace the August certificates `d664766642dfacab` and
`d971d2778216da3b`, which Ledger has refused since 0.1.2 because they were calibrated before
it isolated its Claude calls. The August files are kept unchanged in `certs/superseded/`.

## Run records

| Corpus | Started (UTC) | Finished (UTC) | Claude Code | Served models | Calls (cached / live) | Report |
|---|---|---|---|---|---|---|
| `native-invoices` | 2026-12-16 10:21:13 | 10:24:41 | 2.1.348 | hunter `claude-sonnet-5`, mapper `claude-haiku-4-5` | cal-fit 0 / 70, cal-thresh 0 / 66 | `native-invoices-calibration-0dfdbf81` |
| `hard-photos` | 2026-12-16 10:26:42 | 10:29:18 | 2.1.348 | the same | cal-fit 0 / 64, cal-thresh 0 / 60 | `hard-photos-calibration-9a575bca` |
| `cord` | 2026-12-16 10:29:44 | 10:38:47 | 2.1.348 | the same | cal-fit 0 / 78, cal-thresh 0 / 64 | `cord-calibration-eeda3545` |

No run was stopped by a non-answer or by the usage limit.

**The Claude Code version.** The 0.1.2 isolation check ran on Claude Code 2.1.347
(2026-12-15). The CLI had moved to 2.1.348 before stage 1, and native-invoices ran on 2.1.348.
The isolation check was re-run on 2.1.348 before the hard-photos and CORD runs, and every check
passed ([`isolation-check-2026-12-16.md`](isolation-check-2026-12-16.md)).

## Checks on the scoring

Before any zero or any error was reported, the transcripts of the documents below were
replayed from the cache, with the backend pointed at `/bin/false` so that a cache miss could not
become a live call. Each value was then compared with its gold value.

- **native-invoices.** On six documents drawn at random from the threshold split, all 42 values
  match gold character for character, so on those documents the zero errors do not come from a
  lenient scorer.
- **hard-photos.** All five wrong fields are misreadings of the photograph. Three euro amounts
  came back with the decimal comma read as a dot (`€6.576.90` for `€6.576,90`). One invoice
  number has two wrong characters (`IN50918-01` for `IN50816/01`), and one amount has a wrong
  last digit (`£2,115.79` for `£2,115.76`).
- **CORD.** Receipt `0148` prints no subtotal, and the model returned 30.000, the receipt's
  total, as one. The other three wrong fields are on receipt `0047`, whose till prints a raised
  dot before each amount (`·20,000`). The model copied the dot, and the frozen normalisation
  spec (`75fa10e0ebd5e84c`) counts `.20,000` as different from `20,000`. The amounts are
  otherwise right. The spec does not change after registration, so these count as errors here,
  and counting them can only raise the observed risk. Whether a leading dot should normalise
  away is a candidate for a separately registered spec change, with old and new hashes in the
  CHANGELOG.

## Next

Stage 2 runs the same three commands on the test splits. Calibration replays from the cache, so
each threshold must equal stage 1's, and any difference is reported. Then the 41 held-out
scenarios from the ZUGFeRD corpus run through the released engine with the certificate in
`certs/native/`. Until stage 2 runs, the test-split figures in
[`docs/RESULTS.md`](../docs/RESULTS.md) are from the August runs, under the August
certificates.

### Open issue: correct fields sent to review by the label rule

*Recorded 2026-12-16. Open, and parked with stage 2. No engine change in P4.*

**Seen.** In the plugin's live check
([`reports/plugin-live-check-2026-12-16.md`](plugin-live-check-2026-12-16.md)), Ledger read
one native-text invoice from the train split under `45823a6451c1d6bd`. All seven fields were
correct. Four of them (`invoice_number`, `invoice_date`, `supplier_name`, `subtotal`) went to
review with scores of 0.69 to 0.78, above the threshold of 0.6754. One document is not a
measurement of how often this happens.

**Why.** Each value was on the page, but never under a label the field recognises, so the
anchor marks it `ambiguous_placement` (`src/ledger/anchor.py`, line 90). The decision layer
then sends the field to review whatever its score (`src/ledger/engine.py`, the
`signals_weak_enough_to_block` branch), and gives that reason. This is by design: a correct
value in review costs less than a wrong one accepted.

**Open questions, for a decision before any work.**
- How often the rule sends a correct field to review on the test splits. Stage 2's metrics
  are pre-registered and do not change; a count like this could only be reported as an
  extra, clearly labelled, if it is decided before stage 2 runs.
- Whether some fields need more aliases. Aliases are part of the schema, which every
  certificate binds, so any change means a new calibration under a new pre-registration.

The plugin README states the limit: a field can go to review even when its value is right.
