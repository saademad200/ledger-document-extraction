# Contributing to Ledger

Ledger's product is a claim: *of the fields it auto-accepts, at most alpha are wrong, and here
is the evidence*. Every contribution is judged against whether it keeps that claim true and
checkable. This guide covers the mechanics (setup, checks, branching) and the one rule that
is not mechanical.

---

## 1. Development setup

**Prerequisites:** Python 3.11 or newer (CI runs 3.12), [`uv`](https://github.com/astral-sh/uv),
and `poppler-utils` for page rendering (`apt-get install poppler-utils`).

```bash
make setup        # uv venv .venv + pip install -e ".[dev]"
make check        # ruff, mypy --strict, pytest
```

`make check` is exactly what CI's `quality` job runs. The unit suite makes **no model calls**
and finishes in well under a minute; as of 2026-09-02 it is over 560 tests, all passing.

Optional extras, installed into the same venv as needed:

| Extra | Gives you | Needed for |
|---|---|---|
| `ocr` | RapidOCR (local, free) | anchoring on scanned or photographed pages |
| `api` | FastAPI, uvicorn, python-multipart | the HTTP service (`make serve`) |
| `sdk` | the Anthropic SDK | the `anthropic_sdk` backend |
| `parquet` | pyarrow | Parquet export |

```bash
uv pip install --python .venv/bin/python -e ".[dev,ocr,api]"
```

No API key is needed for development. The default `claude_cli` backend runs on a Claude
subscription through the Claude Code CLI, and the transcript cache (`.ledger_cache`, gitignored)
makes re-runs of unchanged documents free. Running a benchmark costs quota; running the tests
does not.

Useful targets: `make lint`, `make types`, `make test`, `make corpus` (deterministic synthetic
invoices), `make corpus-hard` (degraded photographs), `make bench-cord`, `make serve`,
`make help`.

---

## 2. The claim-discipline rule

**No number appears anywhere in this repository unless it came from a committed report in
`reports/`, produced under the current normalisation spec (`spec_hash 75fa10e0ebd5e84c`).**

That means, concretely:

- **Trace it.** Every accuracy, coverage, risk, invention, cost or test-count figure in the
  README, `PRODUCT.md`, `docs/`, or a commit message must be readable off a file in `reports/`
  (or, for the test count, off `make test`). If you cannot name the file, do not write the
  number.
- **Do not round up.** 97.3% is 97.3%, not "over 97%" and not "~98%". 0.0250 is 0.0250.
- **Do not add claims.** Line items are measured (94.9% cells, 84.2% rows on CORD) and **not
  certified**. CORD certificates are Tier 1 (`tier1_practical`, an expectation bound); a genuine
  Tier-3 PAC certificate ships on the photos corpus via Learn-then-Test (D-31). CORD does **not** hold at alpha=0.01 (K3 trips). Handwriting and
  multi-document pages are **unmeasured**. Those limits are part of the product's voice; a
  contribution that quietly drops one is a regression.
- **Attribute honestly.** When a number moves because the scorer was fixed rather than the
  extractor improved, say so (D-19, D-26). The repository has twice found its own instrument
  blind in the direction that made the model look worse; the write-up of a gain must say which
  part was the model.
- **Changing what "equal" means re-runs everything.** Any change to `ledger.normalise` changes
  `spec_hash`. Record the old and new hash in `CHANGELOG.md`, re-run every published number
  under the new hash, and refresh `reports/BASELINE.json`. `scripts/check_regression.py`
  refuses to compare reports across a hash boundary, and CI's `harness-integrity` job fails if
  the hash moves without the pinned test being updated.
- **Kill criteria are pre-registered** (`docs/ACCURACY_SPEC.md` §5). A criterion is never
  rewritten because it tripped. If one trips, write the disposition down (as K8's is) and let
  the number stand.

If you are unsure whether something is a claim, it is.

---

## 3. Adding a schema (a new document type)

A new document type is a schema and labelled samples, not engine code. Full authoring guidance
is in `docs/SCHEMA_GUIDE.md`; the mechanics:

1. Create `configs/<name>.json` with an `id` of the form `<name>.v1`. The `id` becomes the
   `schema_id` the HTTP service and certificate files use (`certs/<id>.json`,
   `certs/<id>.line_items.json`).
2. Write field `description`s first; they are prompt text. Add `aliases` from real documents so
   absence can be verified. Mark 3 to 6 fields `required`. Keep `nullable: true` unless a field
   is on every document. Flag PII fields with `"pii": true` so `--redact-pii` hides them.
3. `ledger validate-schema configs/<name>.json` until it is clean.
4. `ledger extract <one real document> --schema configs/<name>.json` and read every anchor kind.
   An `absent` anchor on a correct value usually means a missing alias or a locale problem.
5. Build a corpus manifest (`docs/CLI_REFERENCE.md`, "Corpus manifest format") with gold
   values. Never commit documents; commit the manifest only, and only when its licence allows.
6. `ledger bench --corpus ... --schema ... --allow-tier1 --publish-certs certs/` and read
   section 4 below before quoting anything.
7. Ship the schema, the report and the certificate in the same PR, with the numbers stated at
   exactly the tier and scope the report gives them.

Certification needs roughly 40 calibration documents, which is roughly 200 labelled documents
at the 60/20/20 split; the measurement is `reports/calibration_size_study.json`. Below that
the schema stays `UNCALIBRATED`, which is the engine working as designed.

---

## 4. Running and interpreting the benchmark

```bash
ledger bench --corpus data/corpora/cord/manifest.json --schema configs/cord_receipt.json \
    --concurrency 6 --allow-tier1          # = make bench-cord; costs quota
```

What happens: splits are derived from each document's content hash (60/20/20, frozen in
`ACCURACY_SPEC` §3). The confidence score is fitted on one half of `cal`, the threshold chosen
on the disjoint other half, both split **by document**, and the headline is measured on `test`.
A `cal` or `test` document reaching a prompt raises `LeakageError`; that is enforcement, not
policy.

Read the report in this order:

1. **Headline.** The tier, alpha and delta in words. `tier1_practical` means "of the fields
   auto-accepted, at most alpha are *expected* to be wrong". It is not a PAC bound; do not
   describe it as one. If the run says `UNCERTIFIED`, the gate failures tell you why, and the
   diagnostic names what would fix it (usually: more labelled calibration documents).
2. **Field coverage vs document straight-through.** Different numbers. Coverage is fields
   accepted; straight-through is documents whose every required field was accepted **and
   correct**. Quote both or neither.
3. **Observed selective risk on `test`.** Must be at or below alpha. If it is not, K3 tripped
   and certification is broken; that is a P0 defect, not a tuning knob.
4. **Calibration health.** Tier 1 and Tier 3 thresholds side by side (Tier 3 reads `n/a` when
   it did not certify: it never has, at current corpus sizes, and D-29 explains why), the
   measured design effect, effective sample size, distinct score values and calibration
   document count.
5. **Line items, separately.** Scalar fields and table rows are separate populations with
   separate certificates and are never averaged. A row is correct only when every cell in it
   is correct.
6. **Kill criteria.** K3 and K4 are release blockers; K8 blocks the class it trips in; the rest
   narrow the claim. `ledger bench` exits `1` on a release blocker so CI fails rather than
   logging it.
7. **Cost per 1,000 documents.** Measured from all four token usage fields, never projected.

Refreshing a published number: commit the new `reports/<corpus>-test-<hash>.{md,json}`, update
`reports/HEAD_TO_HEAD*.md` if the comparison changed, update `reports/BASELINE.json` when the
new run is the baseline, and then, and only then, edit the prose.

---

## 5. CI, and the measuring-instrument-integrity job

`.github/workflows/ci.yml` runs four jobs on every push to `main` or `develop` and every PR.

| Job | What it proves |
|---|---|
| `quality` | ruff, mypy `--strict`, the full pytest suite with coverage |
| `harness-integrity` | the things that would make every published number meaningless are still impossible (below) |
| `packaging` | the wheel builds and imports from **outside** the source tree with a clean interpreter, and `ledger --help` runs; the pinned `spec_hash` is asserted there too |
| `benchmark-regression` | `scripts/check_regression.py` against `reports/BASELINE.json`: a merge that lowers a published number, or changes the engine without re-running, fails |

**`harness-integrity` is not ordinary testing.** Each step names specific test classes by
string and asserts a specific guard still holds:

- the normalisation spec hash is unchanged (`TestSpecHash`);
- held-out data cannot reach a prompt (`TestLeakageGuard`);
- the calibration halves stay disjoint (`TestCalibrationHalves`);
- the confident-wrong defences hold: hallucination is blocked, validation cannot certify alone,
  an uncalibrated schema refuses (`TestHallucinationIsBlocked`, `TestValidationCannotCertifyAlone`,
  `TestUncalibratedRefusal`);
- an uncertified row cannot reach `accepted` in the API, and the table certificate is enforced;
- line-item certification stays honest: row granularity, delta split across the two
  certificates, K8 catching what the pooled rate hides.

Two consequences for contributors. **If you rename or move one of those test classes, update
`ci.yml` in the same commit.** pytest exits `4` on an unmatched selector, so the step fails
loudly rather than passing vacuously; that is deliberate (D-21). And **if you add a new guard
that a published number depends on, add a named step for it** rather than leaving it inside
the general test count. A guard that only lives in the count is one refactor away from being
deleted without anyone noticing.

The benchmark itself never runs in CI (it needs live model access and costs quota). The
regression gate works against committed reports, which is why committing them is part of the
change, not an afterthought.

---

## 6. Branching and commits (gitflow)

- **`develop`** is the default and integration branch. All work lands here first.
- **`feature/<topic>`** branches are cut from `develop` and merged back by pull request once
  `make check` is green and the docs are updated.
- **`main`** means *released*. It receives a merge from `develop` only when there is a release
  to make. Today it holds the initial commit, deliberately: merging to look finished would be
  cosmetic (`docs/WBS.md`).

Commit messages follow the existing log: a type prefix and a sentence that says what changed
and why it matters. Types in use: `feat:`, `fix:`, `docs:`, `measure:` (a benchmark or
verification run whose reports are committed), `security:`, `ci:`, `chore:`, `report:`,
`demo:`. Examples from the history:

```
fix: the scorer could not read `1 x` or `@21,000`, and charged the model for it
measure: re-run every published number under spec 4250bb3146941889
security: API-key auth and stop persisting client PII to disk (P0)
```

**Authorship is the owner's.** Commits carry the repository owner's name and email and nothing
else: no `Co-Authored-By` trailers, no tool or agent attribution, no bylines in documents.
This is a hard rule of the repository.

A pull request is complete when it contains, together:

- the code change and its tests (a fix for a found defect carries a regression test written
  from the reproduction that found it);
- the documentation change (`README.md`, `docs/`, `CHANGELOG.md`) in the same PR; code
  without docs is incomplete;
- for anything that changes a published number: the re-run reports;
- for a design decision: a new `D-nn` entry in `docs/DECISIONS.md` stating the decision, the
  evidence, and what it rules out.

---

## 7. Data and licences

Corpora are never committed; only manifests and hashes are. Respect the corpus licences: CORD
is CC BY-SA 4.0, SROIE and DocILE are MIT, and FUNSD is **excluded** because it is
non-commercial only (D-13). Client documents never enter the repository, logs or the
transcript cache of a shared machine; use `--no-cache` on anything that is not a public or
synthetic corpus.

---

## 8. Where to read next

| | |
|---|---|
| `docs/ARCHITECTURE.md` | the pipeline and the three decisions that carry the design |
| `docs/DECISIONS.md` | D-01 to D-30, each with its evidence and what it rules out |
| `docs/ACCURACY_SPEC.md` | the frozen measurement spec and the kill criteria |
| `docs/SCHEMA_GUIDE.md` | authoring a schema |
| `docs/CLI_REFERENCE.md`, `docs/API_REFERENCE.md` | every flag, every endpoint |
| `docs/VPC_RUNBOOK.md` | deploying inside a client's environment |
| `docs/ELEVATION_PLAN.md` | what is shipped, what is partial, what is open |
