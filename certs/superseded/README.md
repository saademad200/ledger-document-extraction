# Superseded certificates

These are the certificates that `certs/` carried in Ledger 0.1.0, kept unchanged. They were
replaced on 2026-12-15, with the same numbers, because they do not name the extraction
configuration they were calibrated under. From 0.1.1 the engine refuses any certificate that
does not, with the reason `Re-issue needed`, so these files no longer auto-accept anything.

The defect: 0.1.0 checked a certificate against the schema version, the normalisation spec and
the scoring model's weights, and nothing else. A cached `claude-sonnet-5` transcript relabelled
as `claude-sonnet-5-5`, `claude-opus-5-5` or a model id that does not exist auto-accepted 21 of
35 fields under the `claude-sonnet-5` certificate, and nothing was refused. The prompts, the
mapper model and the switches that move scores were not checked either. A certificate is now
valid only for the exact configuration it names: the backend, the requested hunter and mapper
models, a hash of everything Ledger sends to the model apart from the document, and the switches
(second reading, fast path, DPI, OCR, worked examples, field priors). Changing any of them voids
it until it is recalibrated. See `docs/DECISIONS.md` D-37.

## How they were re-issued

Both headline runs were replayed from the transcript cache with the `claude` binary replaced by
a stub that logs and exits, so a cache miss would have failed the run rather than make a model
call. The stub logged no calls. The commands were the ones that produced the published runs:

```
ledger bench --corpus data/corpora/hard-photos/manifest.json --schema configs/invoice.json \
  --allow-tier1 --concurrency 6 --publish-certs certs/
ledger bench --corpus data/corpora/cord/manifest.json --schema configs/cord_receipt.json \
  --allow-tier1 --concurrency 6 --publish-certs certs/
```

The CORD run exits 1, as the published run does: kill criterion K8 (false-invention rate above
5% in any field class) trips on line items at 0.0553 (11 of 199). Line items on CORD are not
certified, and no line-item certificate is published.

The replayed test-split reports are in `reports/reissue-2026-12-15/`. Compared with the
published reports (`reports/certified/hard-photos-test-5ea0d50f.json`, 1,052 values;
`reports/certified/cord-test-94f80d51.json`, 1,031 values), each differs in 12 values: the 10
new binding keys and the 2 new flags of its certificate. Run ids, timestamps and the
certificate id are left out of the comparison, because they differ on every run.

## Numbers before and after

Every field of both certificates is identical apart from the id, the issue time, the new
`binding` and `reported_models` fields, and two flags appended after the existing ones. The
fitted scoring models (`<id>.model.json`) are byte-identical and were not replaced. The drift
references (`<id>.scores.json`) are identical apart from the certificate id they name.

### `invoice.v1`: `5c5a53e5af8331a2` → `d664766642dfacab`

Corpus `hard-photos`: synthetic degraded photographs of generated invoices.

| | superseded | re-issued |
|---|---|---|
| tier | `tier1_practical` | `tier1_practical` |
| α | 0.05 | 0.05 |
| δ | 0.05 | 0.05 |
| threshold | 0.959218916412324 | 0.959218916412324 |
| coverage | 1.0 | 1.0 |
| observed risk | 0.014285714285714285 | 0.014285714285714285 |
| calibration documents | 30 | 30 |
| calibration fields | 210 | 210 |
| accepted | 210 | 210 |
| design effect | 1.6442 | 1.6442 |
| effective n | 127.72 | 127.72 |
| evidence mix | `{"ocr": 30}` | `{"ocr": 30}` |
| scoring model hash | `04e9e003459268f6` | `04e9e003459268f6` |

Bound to backend `claude_cli`, hunter `claude-sonnet-5`, mapper `claude-haiku-4-5`, prompt hash
`8843c8a1dbe3d5f1`, mapper on, fast path on, no worked examples, DPI 200, OCR on, no field
priors.

### `cord_receipt.v2`: `79ab12d94b1d1b86` → `d971d2778216da3b`

Corpus `cord`: public CORD-v2 receipts (CC BY-SA 4.0).

| | superseded | re-issued |
|---|---|---|
| tier | `tier1_practical` | `tier1_practical` |
| α | 0.05 | 0.05 |
| δ | 0.025 | 0.025 |
| threshold | 0.9183291706793414 | 0.9183291706793414 |
| coverage | 1.0 | 1.0 |
| observed risk | 0.020833333333333332 | 0.020833333333333332 |
| calibration documents | 32 | 32 |
| calibration fields | 192 | 192 |
| accepted | 192 | 192 |
| design effect | 2.5038 | 2.5038 |
| effective n | 76.68 | 76.68 |
| evidence mix | `{"ocr": 32}` | `{"ocr": 32}` |
| scoring model hash | `4a8239605c286c46` | `4a8239605c286c46` |

Bound to backend `claude_cli`, hunter `claude-sonnet-5`, mapper `claude-haiku-4-5`, prompt hash
`b23853ab7c7887df`, mapper on, fast path on, no worked examples, DPI 200, OCR on, no field
priors.

## What the re-issued certificates cannot pin

The transcripts these runs replay were cached before Ledger recorded which model the backend
reported serving each call, so all 62 (invoice) and 71 (CORD) calibration calls per role report
none. Each certificate says so in its flags, and `reported_models` is empty. The engine then
checks the one thing it can: a call that reports a model other than the requested id it binds
is out of the certificate. A certificate calibrated from new transcripts records the reported
ids and requires every call to report one of them.

This has a limit even for new certificates. The Claude CLI reports the canonical model name it
was asked for (`claude-sonnet-5`), not a dated snapshot. A change the provider makes behind that
name is therefore invisible to this check. Drift monitoring (`ledger drift`, against
`<id>.scores.json`) is the defence for that case.

The prompt hash covers what Ledger sends, not what the Claude CLI adds to each call (D-37).
The calibration calls these certificates replay were recorded on 2026-08-25 and 2026-08-26,
before the repository's Claude Code memory folder held any file and while
`~/.claude/CLAUDE.md` was empty, so neither was in them. The cache does not record what else
that version of the CLI added.

## From 0.1.2

Ledger 0.1.2 isolates every Claude CLI call from the operator's Claude Code context, and the
transcript cache key of an isolated call differs from the key of the same call made before
(D-38). Replaying the runs above therefore needs Ledger 0.1.1 (`git checkout v0.1.1`); under
0.1.2 the replay would make live calls. The re-issued certificates in `certs/` are refused by
0.1.2, because they were calibrated before Ledger isolated its calls, and they are left
unchanged until they are recalibrated.

## Replaced on 2026-12-16

`invoice.v1.d664766642dfacab.*` and `cord_receipt.v2.d971d2778216da3b.*` are the certificates
`certs/` carried from 2026-12-15 to 2026-12-16, kept unchanged with their scoring models and
drift references. Ledger 0.1.2 refuses them because they were calibrated before Ledger isolated
its calls. On 2026-12-16 stage 1 of the P2 pre-registration recalibrated both corpora with
isolated calls and issued `d6d94d3addcbf2d4` (`invoice.v1`) and `830e9f09a99cf6eb`
(`cord_receipt.v2`) in their place. Unlike the re-issue above, these are new calibrations from
live calls. The scoring models were refitted, and the thresholds moved: `invoice.v1` from 0.9592
to 0.9545, `cord_receipt.v2` from 0.9183 to 0.9070. See `reports/p2-stage1.md`.
