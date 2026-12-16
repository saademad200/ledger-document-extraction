# Changelog

All notable changes to Ledger. Any change to the normalisation spec or the split policy is
recorded here with the old and new hash, because those two things decide whether two accuracy
numbers are comparable at all.

## [Unreleased]

## [0.2.3] — 2026-12-16

### The plugin's links no longer leave `plugin/`

The directory reads and scans only `plugin/`, so six relative links from the plugin's README
and privacy page into the rest of the repository could break in the listing: the two
live-check reports, `scripts/check_cli_isolation.py` (twice) and `src/ledger/backends.py`
(twice). Each is now an absolute GitHub URL on `stable`, and the two into `backends.py` carry
line anchors (`#L570-L582`, `#L357`). `stable` and its `backends.py` always come from the
same release, and a test checks that the anchors name the lines the text cites.

A new test fails if a Markdown link under `plugin/` resolves outside it, or if a link to a
file or folder of this repository does not go through `/blob/stable/` or `/tree/stable/`.
The repository's front page and its issues page are the two other addresses allowed. The
test also checks that each target exists, and that a line anchor stays within its file.

`docs/LISTING_PACK.md`: step 3 of the hand-off now asks only that the demo image shows.
*Corrected:* its checklist gave the plugin README as 1,112 words; it has been 1,148 since the
0.2.2 listing changes.

Ledger's code changes only in its version number.

## [0.2.2] — 2026-12-16

### 2026-12-16 — the plugin's listing: privacy page, links, demo image, `stable` branch

**Removed.** The plugin's `redact_pii` option hid nothing with the shipped schemas, because
neither marks a field as personal data; removed. A call that still passes it is refused with
that reason, so a request for redaction never comes back unredacted without saying so. The CLI
keeps `--redact-pii` for schemas that flag fields `pii`, and `docs/CLI_REFERENCE.md` now says
the shipped schemas flag none.

**The `stable` branch.** The marketplace installs the plugin from `plugin/` on `stable`, a
`git-subdir` source with `"ref": "stable"`, instead of `./plugin` on the default branch.
`stable` sits at the latest release tag and moves only forward to the next one
(`docs/RELEASING.md`), so a change merged into `main` reaches plugin users at the next
release. `plugin.json`'s `homepage`, `documentationUrl` and `privacyPolicyUrl` point at
`stable`; `supportUrl` is the repository's issues page.

**Privacy page.** `plugin/PRIVACY.md` sets out what each call sends and to whom, what Ledger
keeps out of it, what is stored where and for how long, and what setup downloads. On hooks it
states what was tested: on Claude Code 2.1.348, a hook in a project settings file did not run
in a call made with Ledger's flags, while the same hook passed with `--settings` did.
Managed settings may still apply.

**Plugin README.** A demo image from one real run on the v0.2.1 tag, and a setup line that
names that run (`reports/plugin-live-check-0.2.1.md`). A new limit: a field can go to review
even when its value is right. "Your data" links the privacy page and says that no transcript
is saved. *Corrected:* it said Ledger keeps out "your Claude Code memory and settings";
it now names the user, project and local settings files, and says managed settings may still
apply.

Also new: `docs/LISTING_PACK.md`, the directory checklist with its evidence and draft portal
answers; `design/demo/`, the script and inputs that render the demo image; and an open-issue
note in `reports/p2-stage1.md` on correct fields that the label rule sends to review. No
change to the engine, the schemas or the certificates.

### 2026-12-16 — the root README's cache line and Services line

No code change. Under "Use", the README now says where `ledger extract` caches (`.ledger_cache`
in the folder it runs from, and the OCR text of photographed or scanned pages in
`.ledger_cache/ocr`), what an entry holds, that both folders are owner-only and git-ignored,
that entries stay until `ledger cache purge` deletes them, that `--no-cache` keeps no answer
and no OCR text, and that 0.2.0 and earlier wrote the OCR text even with `--no-cache`. A
"Services" section links the author's work-with-me page.

`docs/RELEASE_NOTES_v0.2.0.md` now opens with the known-issue line that heads the v0.2.0
release on GitHub, so the two match.

## [0.2.1] — 2026-12-16

### Privacy fix: OCR page text was written to disk whatever the cache setting

Every release up to and including 0.2.0 wrote the text OCR read off a photographed or scanned
page, with each word's position on the page, to `.ledger_cache/ocr/` in the folder Ledger ran
from: one file per page image, named `<32 hex characters>.json`. It did so whatever `--cache`
or `--no-cache` said, and in the HTTP service with transcript persistence off. The folder was
created on every read, even of a native-text PDF, so an empty one is common. Files and folders
took their permissions from the umask, so under a common umask such as 002 they were readable
by other users (`-rw-rw-r--`, `drwxrwxr-x`). The folder held no `.gitignore`, so it could be
committed when Ledger ran inside a repository, and `ledger cache purge` did not delete it.

The plugin runs Ledger from its data folder. There, 0.2.0 wrote the text to
`.ledger_cache/ocr/` in `~/.claude/plugins/data/…` with the `cache` setting off, and neither
retention nor `/ledger-purge` deleted it.

Since 0.2.1, OCR results are kept only in the transcript cache's `ocr` subfolder,
`<cache>/ocr`, and only when a page needs OCR. Ledger creates the folder owner-only (`0700`,
entries `0600`), with a `.gitignore` holding `*` and a `CACHEDIR.TAG`. With `--no-cache`, or
with persistence off in the service, OCR results stay in memory and nothing is written.
`ledger cache purge` deletes them under the same age rule as transcripts. In the plugin,
retention and `/ledger-purge` cover them, `ledger_check` reports a folder 0.2.0 left in the
plugin's data folder, and `ledger_purge` deletes it. Ledger never deletes anything outside
the plugin's data folder on its own.

**If you ran the Ledger CLI or service, 0.2.0 or earlier**, look for a `.ledger_cache/ocr`
folder in each folder you ran it from:

```bash
find ~ -type d -path '*/.ledger_cache/ocr' 2>/dev/null
```

Each `.json` file in it holds the text of one page image. Delete the folder, and the
`.ledger_cache` folder above it if nothing else is in it. If Ledger ran inside a git
repository, check that the folder was never committed:
`git log --all --oneline -- ':(glob)**/.ledger_cache/**'` prints nothing when it was not.

No extraction result or certificate changes: OCR reads the same text whether or not it is
kept. To check this, the hard-photos calibration was run again from its cached transcripts,
with every page OCR'd afresh by 0.2.1 and no `claude` CLI on the path, so no live call could be
made. All 124 calls came from the cache. The 210 calibration outcomes (document, field, score
and whether it was correct) are identical to those in the stage-1 report, and so is the
threshold, 0.9545402759305851. The 62 OCR files it wrote are byte-identical to the files 0.2.0
wrote for the same images.

For code that uses Ledger as a library: `Ingestor` and `OcrEngine` now keep OCR results in
memory unless given a folder (`ocr_cache_dir`, `cache_dir`). `TranscriptCache.ocr_dir` and
`ledger.backends.ocr_cache_dir(backend)` name the folder that follows a cache. The benchmark
keeps its OCR results where it always has, in `.ledger_cache/ocr` under the default `--cache`.
The research scripts follow their transcript cache, and `scripts/ocr_baseline.py` keeps
`.ledger_cache/ocr`. `scripts/shadow_audit.py` makes no model call and has no transcript
cache, so it now keeps OCR results in memory.

**Corrected.** The plugin's `cache` setting said "Off: nothing is written", and the plugin
README said the same. `docs/CLI_REFERENCE.md`, `docs/API_REFERENCE.md`, `SECURITY.md` and
`docs/VPC_RUNBOOK.md` described the cache without the OCR text. Each now says what 0.2.1
writes, and where earlier releases differed.

### 2026-12-16 — the plugin's icon

No change to Ledger or to the plugin's server. `plugin/.claude-plugin/icon.png` is the plugin's icon, 1024 x 1024 px,
named by `icon` in `plugin.json`: a ledger page with one value framed by a bounding box. It
is rendered from `design/icon/icon.svg` by `design/icon/render.py`; `design/DESIGN.md` holds
its colours and shapes, and `design/design-notes.md` what was tried. `claude plugin validate
--profile directory` no longer warns ICON_MISSING. A test checks the directory's rules: a
square PNG of 512 to 2048 px, under 2 MB, and no SVG or WebP in the plugin.

### 2026-12-16 — the plugin checked live on Claude Code 2.1.348

No code change. `reports/plugin-live-check-2026-12-16.md` records a live run of the v0.2.0
plugin, loaded with `--plugin-dir` into Claude Code 2.1.348 on Linux, with its data folder
outside `~/.claude`. `/ledger-setup` found Ledger missing, `ledger_install` installed 0.2.0
after checking the wheel's SHA-256, and `extract_document` read one generated native-text
invoice from the train split under certificate `45823a6451c1d6bd`. All seven values matched
gold: three auto-accepted, four in review. The plugin README's setup line now says this, and
that the marketplace install has not been tried; `docs/RELEASING.md` keeps the marketplace
install as an open item.

## [0.2.0] — 2026-12-16

### 2026-12-16 — the plugin's install command; release 0.2.0

**Fixed (plugin README).** The setup section gave `/plugin install ledger-extract --marketplace
…`, and `claude plugin install` has no `--marketplace` option. It now gives the two steps:
`/plugin marketplace add saademad200/ledger-document-extraction`, then
`/plugin install ledger-extract@ledger-document-extraction`. A test ties both to the names in
`.claude-plugin/marketplace.json`.

**Release.** Version 0.2.0 in `pyproject.toml`, `ledger.api` and the plugin. The wheel is
attached to the GitHub release and pinned by SHA-256 in `plugin/server/install.json`, in the
order `docs/RELEASING.md` gives.

### 2026-12-16 — `ledger_install` deletes only a venv it made; the licence holder's full name

No normalisation-spec, split-policy or calibration change: spec hash `75fa10e0ebd5e84c`. No
model call was made.

**Fixed (plugin).** `ledger_install` deleted `venv/` in the plugin's data folder whenever it
existed. That folder can be set by `LEDGER_PLUGIN_DATA`, so a `venv` that belonged to someone
else could have been deleted. It now removes an existing `venv/` only if it is a real folder,
not a link, holding a `ledger-install.json` that names this plugin. Anything else is refused
with a message, and nothing is installed. The marker is written as soon as the venv is
created, so a venv left by an install that was killed part-way is still recognised and
replaced. Tests cover a foreign venv, a foreign marker, a linked venv, the plugin's own venv
and a killed install.

**Changed.** `LICENSE` and the package's author field name the holder in full, Syed Saad Hasan
Emad, as `plugin/LICENSE` does. D-40 records that the plugin's display name leaves out
"certified" until a stage-2 held-out test has run under a bundled certificate and its result is
published.

### 2026-12-16 — a Claude Code plugin; a private, git-ignored transcript cache

No normalisation-spec, split-policy or calibration change: spec hash `75fa10e0ebd5e84c`. No
model call was made.

**Added (plugin).** `plugin/` is a Claude Code plugin, `ledger-extract`, listed by
`.claude-plugin/marketplace.json` as the `ledger-document-extraction` marketplace. Its MCP
server uses only the Python standard library, so it answers before anything is installed.
It has four tools: `ledger_check` (read-only), `ledger_install`, `extract_document` and
`ledger_purge`, plus the `/ledger-setup` and `/ledger-purge` commands and an
`extract-document` skill. `ledger_install` puts Ledger in the plugin's data folder. It
downloads the wheel attached to the GitHub release, checks it against the SHA-256 the plugin
pins, and installs dependencies from `plugin/server/requirements.lock`, each pinned by hash.
A build that pins no release refuses to install; 0.2.0 pins its own wheel. `extract_document` runs
`ledger extract --certificate-dir` on the plugin's bundled certificates. It caches in the
plugin's data folder, never in the user's project, and writes a result file only when given a
path that does not exist. It warns, without refusing, when the Claude Code version differs
from the one a certificate's calibration ran on, comparing bare version numbers
(`claude-code 2.1.348` and `2.1.348` are the same). It bundles the three certificates P2
stage 1 issued on 2026-12-16, as byte copies of `certs/` and `certs/native/`. Beside them,
`plugin/certs/calibration.json` names each one's calibration report, copies its run record,
and states that no held-out test has run under it. Every certificate line the plugin prints names the
tier and what it means, α, δ and the corpus, and says the held-out test has not run. Tests fail
if a bundled file differs from the repository's, or if a record differs from its report.
`claude plugin validate --strict` passes for the plugin and the marketplace.

**Added (CLI).** `ledger extract --certificate-dir DIR` chooses between the folder's default
and native-text sets exactly as the HTTP service does. The choice moved from `ledger.api` into
`ledger.certsets` unchanged, and both now call it. In `extract`, the Hunter and Mapper default
to the models the certificate was calibrated with; a model id given on the command line still
wins. `ledger cache purge` and `ledger --version` are new.

**Changed (cache).** The transcript cache folder is created owner-only (`0700`), each entry is
written owner-only (`0600`) in a single replace, and the folder gets a `.gitignore` holding
`*` and a `CACHEDIR.TAG`. A cached transcript holds what the model read off a document. The
September 2026 audit rated it a P0 launch blocker that the cache kept extracted values in
plaintext and never purged them; this repository's `.gitignore` covered its own cache, but a
cache in a user's folder got the user's default permissions and no `.gitignore`. An existing
folder is tightened and marked only when it holds nothing but cache
entries, so `--cache .` cannot git-ignore a project.

**Tests.** `tests/test_plugin.py` drives the server over stdio as Claude Code does: the
handshake and tool annotations, every tool before setup, a wheel whose hash differs, purge
limits (a cache folder that is a link or resolves outside the data folder is refused, and a
link inside is never followed), retention at start-up, and extraction end to end with a
stand-in `claude`. It also checks that Ledger's own code imports no network library on the
path that reads a document. `tests/test_cachefiles.py` covers the cache folder and
`ledger cache purge`. A `release`-marked test compares the pinned hash with the wheel attached
to the release; it runs only with `LEDGER_RELEASE_CHECK=1`.

### 2026-12-16 — P2 stage 1: three certificates issued; CORD line items refused

The three pre-registered calibration runs, from `main` at `7b3e126`, on Claude Code 2.1.348,
through the CLI on a subscription. Normalisation spec `75fa10e0ebd5e84c`, unchanged. Each
read only its calibration splits. Full write-up: `reports/p2-stage1.md`.

- `native-invoices`: `certs/native/invoice.v1.json`, `45823a6451c1d6bd`, `tier1_practical` at
  α 0.05, δ 0.05. Threshold 0.6754, coverage 1.000, observed risk 0 on 252 fields.
- `hard-photos`: `certs/invoice.v1.json`, `d6d94d3addcbf2d4`, `tier1_practical` at α 0.05, δ
  0.05. Threshold 0.9545, coverage 1.000, observed risk 0.024 on 210 fields. Replaces
  `d664766642dfacab`.
- `cord`: `certs/cord_receipt.v2.json`, `830e9f09a99cf6eb`, `tier1_practical` at α 0.05, δ
  0.025. Threshold 0.9070, coverage 1.000, observed risk 0.021 on 192 fields. Replaces
  `d971d2778216da3b`. Line items refused (`tie_mass`, `no_threshold`, `tier3_not_reachable`).

Tier 3 was attempted first on each and declined. The isolation check was re-run on 2.1.348
before the hard-photos and CORD runs, and passed (`reports/isolation-check-2026-12-16.md`). The
August certificates are kept unchanged in `certs/superseded/`. `tests/test_cli_isolation.py`
now checks that each published certificate binds the current isolation level and matches the
shipped schema under the default CLI configuration. The test-split figures in `docs/RESULTS.md`
and `README.md` are labelled as the August runs until stage 2.


### 2026-12-16 — a call that gets no answer stops the run; a native-text certificate set

No normalisation-spec or split-policy change: spec hash `75fa10e0ebd5e84c`. No calibration
arithmetic changes and no published number changes. No model call was made.

**Fixed (non-answers were scored).** In `ledger bench`, every call the backend could not
answer became a failed reading with no values, and the benchmark scored it as wrong fields:
a timeout, empty output from the CLI, an error the CLI or the API reported (an authentication
error or an overloaded API among them), a refused isolation folder and the subscription's usage
limit. A limit reached partway through calibration would have entered the certificate as wrong
readings. A document that could not be read was dropped with a printed warning, and the split
still counted it. Now any of these stops the run (exit `4`), with no report, no certificate
published and none withdrawn. Every answered call stays in the transcript cache, so running
the same command again resumes. An answer that arrived but could not be parsed is still
scored, because that is the extractor's own behaviour on the document. Neither published
certificate was affected: each records a successful call for every calibration document
(hard-photos 62 of 62, CORD 71 of 71, for each role).

**Added (usage limit).** The CLI backend recognises the limit's refusal by its error flag and
its message ("You've hit your 5-hour limit", Claude Code 2.1.347), and, when the CLI prints no
events at all, by a non-zero return code and the message. It never retries it, and after one refusal the backend starts no further CLI call
in that run. A refusal that matches only in part is still a non-answer and still stops the
run.

**Added (calibrate only).** `ledger bench --calibrate-only` issues or refuses the certificates
and reads no test document. It calibrates through the same `fit_and_certify` as a full run.
Every report now carries a run record: start and end (UTC), the backend versions the calls
reported, the models reported as serving, and per split the calls answered from the cache
against the calls made live.

**Added (native certificate set).** `certs/native/` holds certificates calibrated on documents
whose every page has a native text layer. The service reads a document under it only when
`engine.evidence_gap`, the function behind the engine's own evidence check, finds no page kind
the native certificate did not see; every other document, mixed ones included, is read under
the default set. A certificate in `native/` is not loaded unless its evidence mix is native
pages only. `--publish-certs` refuses a folder that does not match the pages the calibration
read, before writing or withdrawing anything, so a run on one folder never changes the other
(D-39).

**Added.** `scripts/eval_heldout.py`, the stage-2 held-out check of the P2 pre-registration:
the ZUGFeRD scenarios read through the service's choice of certificate set, excluded gold values
skipped and listed by scenario, and the pre-registered transfer check.

### 2026-12-15 — pre-registration for calibrating the invoice schema on native-text PDFs

No normalisation-spec or split-policy change: spec hash `75fa10e0ebd5e84c`. No published number
changes, and no model call was made on the new corpora.

**Added.** `docs/preregistration/P2-native-invoices.md` fixes, before any model call, how the
invoice schema will be calibrated on native-text PDFs and what counts as success. A refusal is
published as readily as a certificate.

- `scripts/make_native_corpus.py` generates 380 synthetic native-text invoices with difficulty
  that occurs in real native invoices, from seed 20261215: train 231, cal 74, test 75, split
  manifest hash `bbf70019f34cfcca`. It is byte-deterministic (reportlab invariant mode), and
  the build stops if any gold value is not printed or does not mean the generator's own value
  under the schema's normalisation.
- `scripts/fetch_zugferd.py` and `data/locks/zugferd-corpus.lock.json` fetch a held-out set
  from github.com/ZUGFeRD/corpus (Apache-2.0) at a pinned commit, refusing any file whose
  SHA-256 differs: 41 distinct scenarios, mostly German sample invoices from software vendors,
  with 236 scored gold values. The PDFs are never committed.
- `tests/test_native_corpus.py` (21 tests) fails if the generator differs from the
  pre-registered one by a single byte.

**Found.** `scripts/make_corpus.py` is not byte-deterministic, though its docstring says it is:
reportlab writes a timestamp into each PDF, so a rebuild of the clean synthetic set gives split
manifest hash `655ecdeed8ec90b2`, not the recorded `2bb1d2f8434a568b`. Runs on the corpora
already on disk are unaffected, because `Corpus.from_manifest` checks every file against its
recorded hash. Whether a `--hard` rebuild reproduces the photograph corpus was not checked.
The generator is left unchanged here.

## [0.1.2] — 2026-12-15

### 2026-12-15 — each Claude CLI call is isolated from the operator's Claude Code context

No normalisation-spec or split change: spec hash `75fa10e0ebd5e84c`, split manifest hashes
`ac7945e836a5a719` (hard-photos) and `a3e00f16920a80fe` (CORD). No published number changes.

**Fixed (context isolation).** Ledger 0.1.1 let the Claude CLI add the operator's own Claude
Code context to every call (see the 0.1.1 limit). Each call now runs with
`--setting-sources ""` and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, receives only the environment
variables in `ledger.backends.CLI_ENV_ALLOWLIST` (each listed with its reason), and runs in an
empty folder Ledger owns: `cli-context` in Ledger's data folder (`LEDGER_DATA_DIR`, else
`CLAUDE_PLUGIN_DATA` inside a plugin, else the platform's per-user data folder), never the
working folder. The folder is created with mode 0700, and a call refuses to start if the folder
holds anything. `--setting-sources ""` is what keeps the `CLAUDE.md` files out: without it, a
`CLAUDE.md` and a `CLAUDE.local.md` were loaded from the working folder (1,089 input tokens)
and from the folder above it (1,094); with it, from neither (578 and 582). The empty folder is
a second guard. Checked with `scripts/check_cli_isolation.py` against Claude Code 2.1.347 on a
subscription, from a project folder holding a `CLAUDE.md`, a `CLAUDE.local.md` and
`.claude/settings.json`, with `CLAUDE_CODE_FOO` set. Ledger's call took 578 input tokens, and
its echo held none of the project files, no line of the user's `~/.claude/CLAUDE.md`, no
memory index and no settings notice. The same call made the 0.1.1 way took 1,084 input tokens,
and its echo held the project's canary, the user's `CLAUDE.md` and a settings notice. Sign-in
needed only `PATH` and `HOME`.

**Still added, and not removable on a subscription:** the account email, the date, a line
naming the model, and environment details (the isolation folder's path, the platform, the
shell, the OS version). `--bare` would remove more, and it breaks subscription sign-in.

**Correction to 0.1.1.** The 0.1.1 notes say a `CLAUDE.md` in the working folder was not
loaded. That was the result of the first tests on 2026-12-15. After the CLI was reinstalled
later that day, still reporting 2.1.347, a `CLAUDE.md` and a `CLAUDE.local.md` in the working
folder were both loaded. Neither file is in the repository, in its history or in its parent
folders, so what is known about the published calibration calls is unchanged.

**Changed (cache).** The transcript cache key includes `context_isolation` when it is not zero,
so an isolated call is never answered from a transcript recorded without isolation. Keys
written before are unchanged, and their entries stay readable. Replaying a run recorded before
0.1.2 needs Ledger 0.1.1 (`git checkout v0.1.1`).

**Changed (certificates).** A certificate's binding records `context_isolation` as the backend
declares it (binding version 2). Both shipped backends declare 1; a backend that declares none
binds 0, so its certificate claims no isolation. The engine refuses a certificate calibrated
before isolation, with that reason on every result, and the HTTP service stops advertising it.
Both published certificates, `certs/invoice.v1.json` (`d664766642dfacab`) and
`certs/cord_receipt.v2.json` (`d971d2778216da3b`), are refused: they were calibrated before
Ledger isolated its calls. When those calls were recorded, the Claude Code memory index did not
exist and `~/.claude/CLAUDE.md` was empty, but not everything the August CLI added was
recorded. They are left unchanged, because editing them would change their ids. Until they are
recalibrated nothing auto-accepts: `make demo`, and anything else that uses them, sends every
field to review.

**Added.** `tests/test_cli_isolation.py` (21 tests, run in CI's harness-integrity job): the
exact command, environment and folder; a fake CLI run from a project folder with planted
context and session variables, which receives none of them; the cache separation; the
folder's location, mode and emptiness check; and the refusal. `scripts/check_cli_isolation.py`
runs the check against the real CLI, including a call with a `CLAUDE.md` and a
`CLAUDE.local.md` in the folder directly above the one it runs in. It uses quota, so CI does
not run it.

## [0.1.1] — 2026-12-15

The first tagged release. Version 0.1.0 was never tagged or released, so every entry below,
back to the first, ships in 0.1.1.

### 2026-12-15 — a certificate is bound to the whole extraction configuration

No normalisation-spec or split change: spec hash `75fa10e0ebd5e84c`, split manifest hashes
`ac7945e836a5a719` (hard-photos) and `a3e00f16920a80fe` (CORD). Every published number is
unchanged.

**Fixed (certificate binding).** A certificate was checked against the schema version, the
normalisation spec and the scoring model's weights, and nothing else. Measured: a cached
`claude-sonnet-5` transcript relabelled as `claude-sonnet-5-5`, `claude-opus-5-5` or a
nonexistent model id auto-accepted 21 of 35 fields under the `claude-sonnet-5` certificate.
The mapper model, the prompts and the switches were not checked either. A certificate now
names the configuration it was calibrated under (`binding`): backend, requested hunter and
mapper models, a hash of everything Ledger sends to the model apart from the document, and the
switches that move scores (second reading, fast path, DPI, OCR, worked examples, field
priors). The engine refuses it on any difference, naming the differing keys. Every field then
goes to review. A certificate without a binding is refused with "Re-issue needed". See D-37.

**Added.** Each backend reports the model that served each call (`reported_model`), and the
transcript cache keeps it. Every `DocumentResult` records the configuration and, per call, the
requested model, the reported model and the backend version (`configuration`, `models`). A
call served by a model other than the certified one takes its document out of the
certificate, and so does a call that reports none when the certificate pinned one. That covers
scalars and line-item rows alike. The HTTP service stops advertising a certificate that has no
binding, and `/schemas` shows each certificate's configuration. The `DocumentResult` docstring
no longer claims prompt versions it did not record.

**Re-issued certificates.** `certs/invoice.v1.json` (`5c5a53e5af8331a2` → `d664766642dfacab`)
and `certs/cord_receipt.v2.json` (`79ab12d94b1d1b86` → `d971d2778216da3b`) were re-issued by
replaying both headline runs from the transcript cache with model calls blocked (0 calls). All
their certified values are unchanged: threshold, coverage, risk, counts, design effect and
evidence mix. Their scoring models are byte-identical, and so are their drift references apart
from the certificate id. `reports/BASELINE_CERT.json` follows `certs/invoice.v1.json`. The old
files are kept in `certs/superseded/`, whose README lists every number before and after; the
replayed reports are in `reports/reissue-2026-12-15/`. The cached transcripts predate the
reported-model record, so these two certificates bind the requested model id and cannot pin
the served model, and each says so in its flags. The Claude CLI reports the canonical model
name rather than a dated snapshot, so a change behind that name is left to drift monitoring.

**Limit: the Claude CLI adds context that the binding does not cover.** The prompt hash covers
what Ledger sends. In this release Ledger does not stop the Claude CLI from adding context of
its own to each call. Measured on 2026-12-15 with Claude Code 2.1.347 signed in to a
subscription: the CLI adds the account email, the date, a line naming the model, and
environment details (the working folder's path and git status, the platform, the shell and the
OS version) to every call. It also adds the user's `~/.claude/CLAUDE.md`, notices from the
user's settings, and the user's Claude Code memory index when the working folder has one. A
`CLAUDE.md` in the working folder was not loaded (in the first tests that day; corrected in
0.1.2). The calibration calls behind both published
certificates were recorded on 2026-08-25 and 2026-08-26, before the repository's memory folder
held any file and while `~/.claude/CLAUDE.md` was empty. The cache does not record what else
that version of the CLI added.

### 2026-12-15 — CI gates repaired; pillow and pypdf security upgrades

No normalisation-spec or split change: spec hash `75fa10e0ebd5e84c` and both split manifest
hashes are unchanged, so every published number stays comparable.

**Fixed (CI).** No CI run on record has passed (the 40 most recent, back to 2026-08-25). On
the latest, three jobs failed, none of them for a regression.
The accuracy gate picked its candidate report by file mtime, which is arbitrary on a fresh
checkout, so it compared the baseline against a superseded report (spec `4250bb3146941889`).
CI now names the candidate (`reports/certified/hard-photos-test-5ea0d50f.json`), a named
candidate that is missing fails the job, and the unnamed default orders by the report's own
`created_at`. The quality jobs installed an unpinned `.[dev]`, so strict mypy ran on newer
tools than any developer and without the `[api]` extra. The three jobs that run the code
(quality, harness integrity, regression gate) and `make setup` now install from `uv.lock` with
`--locked` (dev + api). `uv.lock` had not been regenerated when `hypothesis` joined the dev
extra, and now is. Starlette's test client needs `httpx2` (or `httpx`), which no extra declared
and which had only ever been installed by hand; `httpx2` is now in the dev extra, so the 47 API
tests run in CI instead of being skipped. The dependency-audit step ran under `bash -e`, so
`pip-audit`'s exit 1 ended the step before the severity gate could decide; the exit code is now
captured.

**Security.** pillow 12.3.0 → 13.0.0 and pypdf 6.16.2 → 6.21.4 (the newest 6.x, which fixes all
26 pypdf advisories, so pypdf 7 was not taken). This clears the 68 advisories pip-audit
reported against `requirements.lock`, which the severity gate rates 4 CRITICAL, 15 HIGH and 49
MEDIUM. Checked before accepting, with model calls blocked: both headline runs
(`certified/hard-photos-test-5ea0d50f`, `certified/cord-test-94f80d51`) replay from the
transcript cache with no cache misses, and no report value changes except the run id,
timestamps and the timestamp-derived certificate id. All 1,099 local corpus documents read
identically under both versions (page counts, page boxes, text-layer tokens and coordinates,
image dimensions), as do 25 page renders. On an 8-document sample, `scripts/make_corpus.py
--hard` writes byte-identical images; its PDFs differ between any two runs only in reportlab's
creation date and file ID, with or without the upgrade.

### 2026-09-03 — the bound audited, the certificate bound to its model, provenance boundaries

**Fixed (statistical validity, D-34).** An internal validity audit of the Learn-then-Test
Tier-3 procedure found four defects: the deflated error count was `round()`ed (anti-
conservative; now `ceil`), the design effect was estimated on the whole threshold split but
applied to the accepted subset (now measured on the accepted fields at λ*; audited false
certification ≤ 1.9% vs 17% before), the thresh-split design effect leaked into selection
(selection now deflates by the fit split's own), and a Holm search ran after an LTT refusal on
the same split (removed: one procedure per split). **The photos Tier-3 certificate and its
reports were withdrawn**; the corrected procedure issued Tier-3 on one run (p=0.044) and
declined on the next (p=0.070), so no Tier-3 claim ships. Certificates state the
exchangeability caveat; a Tier-1 fallback records why Tier-3 declined; per-field calibration
outcomes are persisted with every report so a certificate can be recomputed.

**Fixed (deployment, D-35).** Certificates carry `confidence_model_hash`; `--publish-certs`
writes `<id>.model.json` and `<id>.scores.json` beside `<id>.json` and withdraws whatever the
run did not re-issue; the engine refuses a certificate whose schema version, spec hash or model
hash does not match what it runs with (served `UNCALIBRATED`, reason on every result);
`SchemaRegistry` drops a certificate with no model beside it; `extract --certificate` finds the
sibling model by default. The drift check that read PSI 3.5 on the calibration corpus itself
was this defect, not drift.

**Fixed (provenance, D-36).** Exact-tier matches are whole tokens (no `123` inside `5123`, no
`368.00` inside `1,368.00`), the label-conflict check runs on the text as printed so a
normalised hit under a competing label is caught, token n-grams are built over adjacent tokens
only, table rows obey the out-of-calibration and failed-extraction guards, a salvaged `{}` is a
failed extraction, and a one-glyph text layer is not a text layer. Numbers moved as instrument
corrections should: photos STP 95.3% → 93.8%, risk 0.0112 → 0.0134; CORD coverage 99.6% →
99.4%, risk 0.0250 → 0.0270; exact match and invention unchanged. Regression baseline moved to
the corrected run (`reports/BASELINE.json`).

**Added.** A Monte-Carlo validity harness for the certification procedure in the audit's four
regimes (boundary iid, clustered, diluted design effect, rare confident-wrong documents), run as its
own CI step (`-m slow`), with a power check so it cannot pass vacuously. Per-document render cleanup
on the Shadow-Audit path (`Ingestor(discard_renders_after_ocr=True)`) and `IngestResult.release()`
for the convenience wrapper — a 10k-document scan batch no longer grows /tmp by 12–37 GB.
`ledger.drift` + `ledger drift` (D-33): PSI/KS score-distribution drift against the
reference published beside each certificate, pre-registered thresholds, exit 3 when the
certificate must not apply; accepts both single results and batch envelopes. Test count 614.

### Added
- **Harness first.** Frozen normalisation spec (`spec_hash d2d21ff092dcc195`), leakage-proof
  corpus splits derived from document content hashes, and a metrics module whose expected
  values are hand-derived in tests rather than produced by the code under test.
- **Engine.** Ingest (pdfplumber text + token boxes, pdftoppm rendering), Hunter/Mapper
  extraction, deterministic anchoring, declarative validation, seven-signal confidence fusion,
  conformal calibration with Tier 1 and Tier 3 certificates.
- **Backends.** `claude_cli` (subscription, no API key — the zero-added-cost path) and
  `anthropic_sdk` (client key, prompt caching, Batch API, strict tool use), behind a
  content-addressed transcript cache.
- **OCR as anchoring substrate** (`ledger.ocr`, RapidOCR). Restores the hallucination defence
  on photographed pages that have no text layer.
- **CLI** (`ledger extract|bench|validate-schema|corpus-info`), Makefile, GitHub Actions with
  a measuring-instrument-integrity job, and `scripts/check_regression.py`.
- **Reproducible capability probes** (`scripts/probe_backend.py`) behind every backend claim.
- **Synthetic corpus generator**, clean and degraded-photograph modes.
- **OCR + rules baseline** (`scripts/ocr_baseline.py`) for the head-to-head.

- **Per-row confidence and a second certificate.** Table cells used to inherit one
  confidence per document, which is not merely coarse but *uncalibratable*: a conformal bound
  is read off the order statistics of a score, and a score with one value per document has
  none. Each row now scores from four signals that vary row-to-row (key anchoring, non-key
  cell anchoring, per-row corroboration by the second reading, and row rules plus intrinsic
  per-cell type checks), and line items are certified separately from scalar fields against
  their own threshold. Enforced end to end: the engine decides each row against the
  certificate, `SchemaRegistry` loads `<schema_id>.line_items.json`, and
  `ledger bench --publish-certs DIR` closes the loop from measurement to serving.
- **`product` row rule** (`qty × unit == line total`) and `row_rules` on tables. Rule
  evaluation was narrowed to depend on a *scope* of field specs rather than a
  `DocumentSchema`, so document rules and row rules run through identical code.
- **CORD corpus 200 → 399 documents** (calibration split 36 → 71) by ingesting the train
  split from downloaded parquet shards. The HuggingFace datasets-server returns HTTP 500 for
  that split at every offset, and it holds 800 of CORD's 1000 documents; the shards are
  resumable where the row API is not.

### Changed — normalisation spec
- **`spec_hash 4250bb3146941889` → `75fa10e0ebd5e84c`.** Every published number was re-run.
  Absent tokens (`None`, `N/A`, `-`, …) and boolean tokens (`yes`/`no`) are now matched
  **after** terminal punctuation `.,;:` is stripped. Before, `None.` normalised to the string
  `"none"` while `None` normalised to ABSENT, so a prediction of `None.` against a gold of
  `None` was scored **wrong** — an instrument charging the model for a full stop. Same for
  `Yes.` vs `yes`. Found by a property-based idempotence test; real strings ending in a period
  (`Acme Ltd.`) are unaffected (they were never absent tokens).

### Changed — normalisation spec (earlier)
- **`spec_hash d61532a5189e22d3` → `4250bb3146941889`.** Every published number was re-run.
  Two narrow additions to the numeric parser, both anchored to the ends of the string and
  both requiring an adjacent digit: the multiplier token in `1 x` / `x1` / `2X`, and the
  at-price marker in `@21,000`. The interior-unit protections are untouched — `2 x 4` is
  still unparseable rather than 24, `1 kr 50` is still not 150, `6 ft 2` is still not 62.
  A leading stray dot (`.48000`) is deliberately **not** repaired: it is genuinely ambiguous,
  and repairing it means guessing at the value of money.
- **`configs/cord_receipt.json`: `quantity` retyped `string` → `number`** (config hash
  `def6c486eb7efe61` → `cd304ffc8fac8e13`), which is what the column has always meant.

### Fixed (defects found by running the thing, not by tests)
- **The scorer could not read `1 x`, and charged the model for it.** 32 of 55 wrong
  line-item cells on the CORD test split were `pred='1'` against `gold='1 x'` — the model
  read the quantity correctly every time. Same defect class as the 47 unparseable Rupiah gold
  values, and in the same direction: an instrument that cannot read the ground truth reports
  its own blindness as the subject's error. quantity F1 0.838 → 0.984, unit price 0.950 →
  0.978, line-item cells 91.4% → 94.9%, fully-correct rows 70.0% → 84.2% — **none of which
  is the extractor improving.**
- **Line items were being calibrated per cell.** Every cell in a row shares that row's
  confidence, so a 368-cell calibration set held at most 92 distinct scores and the tie-mass
  gate refused it — correctly, because a bound read off tied scores claims an effective
  sample larger than the data by a factor of the column count. Line items are now calibrated
  at **row** granularity: a row is correct only when every cell in it is correct.
- **Two certificates were being issued at the full δ each.** The populations are disjoint, so
  each was individually valid — but `straight_through` requires both to hold, and that
  conjunction is only valid at 2δ. Each certificate is now calibrated at δ/2 when both are
  attempted, decided by what was *attempted* rather than what *succeeded* (deciding after the
  fact is selective inference). This makes scalar certification strictly harder than before.
- **Symmetric smoothing manufactured confidence for fabricated rows.** Add-half smoothing on
  the anchored-cell fraction lifted a row where *nothing* anchored — descriptions copied off
  the page, amounts invented — from 0 to 0.40. Smoothing is now asymmetric: it breaks ties
  among rows with some support and does not apply to rows with none. Caught by the adversarial
  regression suite on its first run.
- **Correct nulls were penalised as hallucinations.** A correctly returned `null` scored 0.263
  with `match_kind='absent'`, identical to an invented value. Absence is now verified against
  the field's own label (`null_corroborated` / `null_contradicted`); the same field went to
  0.935. Without this, no schema with optional fields could reach usable document
  straight-through.
- **Agreement could override an absent anchor.** "Both readings agreed on a hallucination"
  scored 0.61 under symmetric agreement weights. Agreement is now weak-positive /
  strong-negative and the anchor dominates; the same case scores 0.40.
- **Fuzzy anchors scored above their own base strength**, because similarity was blended in
  and similarity is ≥ the fuzzy threshold by construction. Fuzzy now scales within its band.
- **The CLI `result` field is not the response.** With multiple content blocks it holds only
  the last one — a probe got the literal string `"."`. The backend parses content blocks.
- **Token accounting under-reported ~200×** when only `input_tokens + output_tokens` were
  summed; the system prompt lands in `cache_creation_input_tokens`.

### Fixed (defects found by an internal adversarial audit)
An auditor was tasked with killing the five central claims. Against a fully green 279-test
suite it confirmed four, each with a working reproduction. All are fixed, and each is locked
by a regression test written from the auditor's own script.

- **Presence is not provenance.** A payment-due date returned as the invoice date scored
  0.9798, outscored four correct fields on the same document, auto-accepted at every
  threshold from 0.5 to 0.9, and took the fast path — so the cross-check was skipped
  *because of* the error. The anchor already held the disproof in its context and discarded
  it. Values are now checked against the label they sit under, using the document's line
  structure. Alias matching is direction-sensitive: `VAT` explains a printed `VAT 20%`
  (word-prefix), `Date` must not explain `Payment Due Date` (word-suffix).
- **The PAC bound was violated on 14.7% of runs against a claimed 5%.** `design_effect()`
  returned 1.0 on a zero-error calibration set — precisely when a certificate is reachable —
  so the cluster correction was disabled on every run it was meant to govern. It now falls
  back to the conservative bound. Re-running the auditor's attack: 0/400 violations.
- **Unverifiable fields were auto-accepted**, while the result's own warnings said they could
  not be. `no_text` and `null_unverified` now route to review regardless of score.
- **The validation guard was an AND** that any agreeing pair disabled, including on the
  unverifiable anchor it named. The anchor alone now decides.
- A missed field was accepted as a "corroborated null" at 0.92 whenever the schema lacked the
  supplier's exact wording; `score_capped` made the score a function of the threshold being
  calibrated; K5 and K7 were pre-registered and silently absent from the harness; the leakage
  guard was correct but untested at the boundary.

One finding was **examined and rejected** rather than fixed to look responsive: requiring the
conformal satisfying set to be contiguous returns None on every input, including a flawless
one, because with the plus-one the highest threshold accepts one field at (1+0)/(1+1) = 0.5.

Claims that survived: no test-set leakage path exists; `metrics.py` is genuinely hand-verified.

### Fixed — the CORD release blocker

K4 (false-invention rate > 5%) tripped on the first third-party corpus at **21.9%**. It is
now **2.3%**, and the fix was a schema description, not engine code.

  invented cells        61 -> 4
  line-item exact match  80.4% -> 90.5%
  overall exact match    83.8% -> 89.9%
  train over-generation  12.0% -> 0.0% of documents (50-document slice, 10 surplus rows -> 0)

The model was treating modifier lines — add-ons, toppings, per-item discounts — as products
in their own right. Telling it, in the table's description, that a line modifying the product
above it is not a row of its own eliminated the behaviour without inducing under-generation.

Note on reading the numbers: the invention *rate*'s denominator is partly produced by the
model's own over-generation (each invented row contributes cells whose gold is absent), so it
fell from 181 to 73 as a consequence of the fix. The invariant comparison is the count.

K6 moved the wrong way (17.8% -> 20.0%) and remains tripped. It narrows the claim rather than
blocking release, and it is the documented validation blind spot: arithmetic passes happily on
values read from the wrong column.

### Both CORD blockers cleared

  field exact match      83.8% -> 95.5%   (scalar 90.0% -> 99.2%)
  K4 false invention     21.9% -> 3.4%    (blocker was >5%)
  K6 validated-but-wrong 17.8% -> 0.0%    (threshold >10%)

K4 was a genuine defect: line-item row over-generation, fixed by a schema description
change with no engine code, measured on train first (12.0% -> 0.0% of documents).

K6 was not the model at all. Half of it was a near-vacuous rule set — "validated" meant
"parses as a number" — now replaced with a real cross-field sum rule. The other half was
our own scorer: 47 of 691 gold money values were unparseable by our spec and every one was
charged to the extractor.

**Attribution note on the headline:** scalar accuracy moved 90.0% -> 99.2%, and most of
that was the scorer fix rather than the extractor improving. Reporting it as an accuracy
gain without saying so would be taking credit for repairing our own instrument.

### Added — release-gate, security, Shadow Audit, redaction (2026-08-26 → 2026-09-02)
- **K8 kill criterion** (false-invention rate > 5% in *any* field class). Added after CORD
  showed scalar 1.4% and line items 5.5% pooling to a passing 3.4%; K4 left exactly as
  pre-registered. K8 is **tripped on CORD line items** and its disposition is written in
  `docs/ACCURACY_SPEC.md`: the tripped class has no certificate, so nothing in it can
  auto-accept.
- **API-key authentication** on `/schemas` and `/extract` (`X-API-Key` or `Authorization:
  Bearer`, constant-time compare, fail-closed). `/health` stays public and reports `auth` and
  `transcript_persistence`. Open mode logs `AUTH DISABLED`.
- **The service no longer persists transcripts.** The benchmark's transcript cache had been
  writing every extraction's field values and model reasoning — client PII — to an unencrypted,
  never-purged directory; a security audit found real receipt contents there. The service now
  runs cache-disabled unless `LEDGER_PERSIST_TRANSCRIPTS` is set explicitly.
- **Two fail-closed startup guards** in `create_app`: keys configured on the personal
  `claude_cli` backend refuses to start; a paid backend with no keys refuses to start unless
  `LEDGER_ALLOW_OPEN=1`.
- **Shadow Audit** (`ledger.shadow_audit`, `scripts/shadow_audit.py`): judges an incumbent's
  posted values against the page with no labels and no model calls — invented, contradicted,
  validation failure, unverifiable, anchored — with money-at-risk aggregated as the largest
  exposed value per document. The invention verdict is gated on a native text layer (D-30).
  Accepts a CSV or JSON incumbent export; per-document JSONL checkpoint and `--resume`; one
  unreadable file no longer aborts a batch. An internal review of the auth and Shadow Audit
  code found six issues (F1–F6), all fixed.
- **Field-level redaction** on the export path: the `pii` flag on a field or column is honoured
  by `ledger extract --redact-pii` and by the JSON / CSV / Parquet writers (`[REDACTED]`).
- **α=0.01 verification** on both corpora, committed to `reports/alpha01/`: photos 69.0%
  coverage at 0.0000 observed risk; CORD 0.0195 observed risk, which **trips K3** at α=0.01.
  No α≤0.01 claim is made for CORD.
- **Tier-3 refusal diagnostic made honest** (D-29). It reported a single-threshold bar while
  the procedure applied a multiplicity-adjusted one, so a refusal contradicted itself; it now
  reports both. The dead fixed-sequence step is documented as such. No Tier-3 certificate has
  ever issued; every committed certificate is `tier1_practical`.
- **A Tier-1 certificate no longer renders as a PAC bound** in the report headline (M1).
- **Deployable image** installs the `ocr` and `api` extras; `docs/VPC_RUNBOOK.md` documents
  the single-tenant, client-key deployment and the Shadow Audit → certified pilot flow. The
  Dockerfile's false "nothing leaves the container" comment was corrected.
- **Documentation:** `docs/API_REFERENCE.md`, `docs/CLI_REFERENCE.md` and `CONTRIBUTING.md`
  added; README restructured for launch with every number unchanged.

### Security — API hardening and supply chain (2026-09-02)
- **Per-key admission control** on `/extract`: an in-flight cap (`LEDGER_MAX_CONCURRENCY`,
  default 4) and a token-bucket rate limit (`LEDGER_RATE_PER_MINUTE`, default 30). Over
  either limit is `429` with `Retry-After`, refused before the upload is read. In-process on
  purpose (single-tenant VPC); keys are tracked by `sha256(key)[:8]`. `/health` reports
  `rate_limiting`. The "no rate limit — known gap" statements are gone because the gap is.
- **Security headers on every response** (HSTS, `nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, `default-src 'none'` CSP) and an
  `X-Correlation-Id`.
- **Generic errors.** An unhandled exception returns `{"detail": "internal error",
  "correlation_id"}` and nothing else; subprocess stderr, filenames and internal paths that
  used to reach callers in 500/413 bodies are now logged server-side under the id only.
  Ingestion refusals return `DocumentRejected.detail`, which names the limit, never a path.
- **Value-free audit log** (`ledger.audit`): one JSON line per `/extract` and per `401`/`429`
  with correlation id, key id, schema id, `doc_hash`, byte count, outcome counts and duration.
  Never a document byte, an extracted value or a filename; a test asserts it.
- **CI supply chain:** `pip-audit` against `requirements.lock` with a severity gate
  (`scripts/audit_gate.py`, HIGH+ or unknown fails), a full-history `gitleaks` scan, and an
  SBOM (syft, SPDX) artifact. All third-party actions pinned to commit SHAs; token is
  `contents: read`.
- **Base image pinned by digest** (`python:3.12-slim-bookworm@sha256:782412e8…`, 3.12.14).
- **`SECURITY.md`** at the repo root: disclosure process, supported versions, and the
  data-handling posture as enforced.

### Known limitations (stated, not hidden)
- **The synthetic corpus cannot carry a claim.** It is saturated (100.0% field exact match);
  the product claims rest on CORD-v2 and the degraded-photograph corpus (README, `reports/`).
- **Not deterministic.** The subscription backend exposes no temperature or seed;
  reproducibility comes from the transcript cache and provenance says `sampling_control: none`.
- **Line items are measured, not certified.** On CORD: 94.9% of cells and 84.2% of rows
  correct, 5.5% invention on absent cells (K8 tripped); the best row threshold accepts 57 rows
  with 4 wrong against a required tail of 0.0125, so no line-item certificate issues (D-27).
  Rows are always delivered as reviewed output.
- **A value repeated only in unlabelled table rows** is damped but not blocked. One
  occurrence under the field's own label clears it; a value that never appears under any
  identifiable label is scored down rather than overridden, because doing otherwise flagged
  correct extractions.
- **Certified at Tier 1, not Tier 3.** Every committed certificate is `tier1_practical`, an
  expectation bound `E[risk] ≤ α`, not a PAC bound. Tier 3 is unreachable at current corpus
  sizes for a structural reason — multiplicity across candidate thresholds — as well as sample
  size (D-29); the pre-registered single-threshold Learn-then-Test that would fix it is
  specified and not yet built.
- **Not measured:** handwriting, and multiple documents on one page.
- **The Claude CLI adds context of its own to each call.** It always adds the account email,
  the date and environment details. It adds the user's `~/.claude/CLAUDE.md`, settings notices
  and the memory index for the working folder unless they are kept out. The certificate
  binding does not cover any of them (D-37).

### Spec hashes
| Date | `spec_hash` | Change |
|---|---|---|
| 2026-08-25 | `d2d21ff092dcc195` | initial frozen normalisation spec |
| 2026-08-25 | `c4affa3d33e9e26f` | numeric magnitudes beyond 1e30 are unparseable |
| 2026-08-25 | `65b1937262d1a89e` | alphabetic currency prefixes (`Rp.`, `Rs`, `USD`) stripped when a digit follows; no-minor-unit locales treat any 3-digit tail as grouping |
| 2026-08-26 | `d61532a5189e22d3` | currency codes stripped only at the ends, never between numbers; hash now interpolates the currency tables and is computed at call time |
| 2026-08-26 | `4250bb3146941889` | **current.** End-anchored multiplier token (`1 x`, `x1`, `2X`) and at-price marker (`@21,000`) parse; interior-unit protections untouched; every published number re-run |

**On the third change.** Two defects, both found by an internal audit. The token filter
stripped a currency code *wherever* it appeared, so `1 kr 50` (one krona fifty) parsed to
**150** and `6 ft 2` to **62** — a code between two numbers is a unit separator, and removing
it concatenates the digits either side. Those now refuse to parse; an ambiguous string should
fail, not become a plausible wrong number. Separately `_SPEC_RULES` was a module constant
snapshotted at import, so changing a currency table left the hash unmoved and two runs under
different definitions of "equal" published the same value. It is now built at call time and
interpolates the tables it depends on.

**On the second change.** A real benchmark run raised `decimal.Overflow` on one document: the
model emitted a value whose exponent overflowed `Decimal.normalize()`. Values beyond 1e30 are
now `ABSENT` rather than crashing — and rather than being accepted, which would be worse,
since a 1e400 "amount" passes every downstream numeric check.

Per `ACCURACY_SPEC.md`, changing comparison semantics invalidates comparability, so every
number was re-run under the new hash. The transcript cache made that nearly free: the model
calls were cache hits and only local scoring re-ran. Reports carrying `d2d21ff092dcc195` are
superseded and `scripts/check_regression.py` will refuse to compare across the boundary,
which is the gate working as intended.
