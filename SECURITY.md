# Security policy

Ledger processes financial documents. This page says how to report a weakness in it, which
versions are maintained, and what the service does and does not do with a client's data. The
data-handling statements below are the ones the code enforces; the full posture, including
the startup guards that refuse unsafe configurations, is in `docs/VPC_RUNBOOK.md` §4.

## Reporting a vulnerability

Please report privately, not in a public issue.

- Email: **syedsaadhasanemad2000@gmail.com** with the subject `SECURITY: <one line>`.
- Include: the affected version or commit, a reproduction (a request, a document, or a
  configuration), and the impact as you understand it. A proof-of-concept document must not
  contain real personal or financial data; a synthetic one from `scripts/make_corpus.py` is
  fine.
- Expect an acknowledgement within **3 working days** and a triage decision (severity, fix
  plan or reasoned decline) within **10 working days**. Critical findings that affect a
  running deployment are fixed and released ahead of everything else.
- Coordinated disclosure: please allow **90 days** from acknowledgement, or until a fix is
  released, whichever is sooner. Credit is given in the changelog unless you ask otherwise.

Please do not test against a deployment you do not own. Every Ledger deployment is
single-tenant inside a client's own VPC; there is no shared instance to probe.

## Supported versions

| Version | Supported |
|---|---|
| `0.1.x` (the `main` and `develop` branches) | yes: security fixes land here |
| anything older | no |

Ledger is pre-1.0. There is one maintained line; a security fix is released as the next
`0.1.x` and noted under *Security* in `CHANGELOG.md`.

## Data-handling posture

What a client is buying is a container that runs inside their boundary on their own model key.
The posture, as enforced by `src/ledger/api.py`, `src/ledger/ingest.py` and the `Dockerfile`:

**Where the document goes.** OCR, page rendering and anchoring are local. Extraction sends the
document to a model: with `LEDGER_BACKEND=anthropic_sdk` on the client's own key (or Bedrock
or Vertex in the client's cloud) the bytes stay inside the client's trust boundary. That model
call is the only egress. A genuinely offline, no-model deployment is not possible with this
architecture and is not claimed.

**What is written to disk.** With transcript persistence off (the default), no client
document and no extracted value is written to disk beyond the request. The upload is a
temporary file deleted when the request ends; page renders live inside a context-managed
directory that is removed the same way; the benchmark's transcript cache is disabled on the
service, and OCR results are held in memory only. `LEDGER_PERSIST_TRANSCRIPTS=1` turns the
cache on and is an explicit acceptance of the retention and encryption obligation that comes
with it. Up to and including 0.2.0 this statement did not hold for photographed or scanned
pages: their OCR text was written to `.ledger_cache/ocr` in the working folder whatever the
setting. 0.2.1 fixes it; the CHANGELOG says how to find and delete such a folder.

**What is logged.** Only identifiers, hashes, counts and timings. The per-request audit log
carries a correlation id, a non-reversible key id (`sha256(key)[:8]`), the schema id, the
document's SHA-256, the byte count, the outcome and the duration. Never a document byte,
never an extracted value, never the caller's filename. Unhandled errors are logged
server-side in full under the correlation id and returned to the caller as a generic message
plus that id.

**Who can call it.** Every `/extract` and `/schemas` call needs an API key (`X-API-Key` or
`Authorization: Bearer`), compared in constant time, fail-closed. Two startup guards refuse
the dangerous configurations: keys on the personal-subscription backend, and a paid backend
with no keys. Each key is admitted through a per-key concurrency cap and a token-bucket rate
limit (`LEDGER_MAX_CONCURRENCY`, `LEDGER_RATE_PER_MINUTE`); over the limit is a `429` with
`Retry-After`, refused before any upload is read or any billable work starts.

**What the responses carry.** Every response has `Strict-Transport-Security`,
`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
`Cache-Control: no-store`, a `default-src 'none'` Content-Security-Policy and an
`X-Correlation-Id`. `/extract` returns accepted values and values needing review as separate
objects so an integrator cannot consume a value the engine declined to vouch for.

**Resource limits.** Uploads are capped at 32 MiB and rejected while being read, not after;
PDFs at 200 pages; any page or image at 50 megapixels, checked from the headers before
rendering or decoding.

**Supply chain.** Dependencies are hash-pinned (`uv.lock`, `requirements.lock`; the image
installs with `--require-hashes`); the base image is pinned by digest; CI runs `pip-audit`
with a severity gate, a full-history secret scan, and publishes an SBOM. The container runs as
a non-root user.

## Out of scope for a report

- The accuracy of an extraction. That is measured, certified and documented separately
  (`docs/ACCURACY_SPEC.md`); a wrong value under a certificate is a calibration question, not
  a security one, unless it is reachable by an attacker-controlled document.
- Behaviour of the model provider's own service.
- The `claude_cli` backend in production. It is a developer convenience and the service
  refuses to serve keyed traffic through it.
