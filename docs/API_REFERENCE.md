# HTTP API reference

The HTTP service exposes exactly what the engine already guarantees and nothing more. Three
endpoints, one response shape, per-key admission control, and two startup guards that refuse
the configurations that must never reach production. Everything on this page is derived from
`src/ledger/api.py` as shipped; where the code names a known gap, so does this page.

**Base URL** in the examples: `http://localhost:8000`. The service is FastAPI, so it also
serves its own OpenAPI document at `/openapi.json` and an interactive explorer at `/docs`
(both FastAPI defaults, unauthenticated).

---

## Running the service

The service is an optional extra. The engine, CLI, benchmark and tests all run without it.

```bash
pip install -e '.[api]'                      # FastAPI + uvicorn + python-multipart
pip install -e '.[sdk]'                      # only if you set LEDGER_BACKEND=anthropic_sdk
uvicorn ledger.api:create_app --factory --host 127.0.0.1 --port 8000
```

`make serve` runs the same command from the project venv. In Docker the entrypoint is the
CLI, so override it (see `docs/VPC_RUNBOOK.md` §5):

```bash
docker run -d -p 8000:8000 -e LEDGER_API_KEYS=... -e LEDGER_BACKEND=anthropic_sdk \
  -e ANTHROPIC_API_KEY=... -e LEDGER_CONFIG_DIR=/app/configs \
  --entrypoint uvicorn ledger:pilot ledger.api:create_app --factory --host 0.0.0.0 --port 8000
```

### Environment

`create_app()` reads its whole configuration from the environment.

| Variable | Default | What it does |
|---|---|---|
| `LEDGER_API_KEYS` | unset | Comma-separated API keys (`"k1,k2"`). Any non-empty key enables authentication on `/schemas` and `/extract`. Unset or empty means **open (dev) mode**. |
| `LEDGER_BACKEND` | `claude_cli` | Model backend. `claude_cli` is the developer's personal Claude subscription (no API key, dev/demo only). `anthropic_sdk` is the paid path on a real key. |
| `ANTHROPIC_API_KEY` | unset | Read by the Anthropic SDK when `LEDGER_BACKEND=anthropic_sdk`. The `claude_cli` backend deliberately strips this variable from its subprocess environment so a stray key is never billed by accident. |
| `LEDGER_CONFIG_DIR` | `configs` | Directory of schema JSON files. Every `*.json` in it is loaded at startup. |
| `LEDGER_CERT_DIR` | unset | Directory of calibration certificates. **Unset means no certificate is loaded and every schema serves `UNCALIBRATED`** (everything routes to review). |
| `LEDGER_PERSIST_TRANSCRIPTS` | off | `1`, `true` or `yes` turns on the transcript cache for the service, and with it the OCR results in its `ocr` subfolder. Off by default because the cache writes extracted field values, the model's reasoning and OCR page text, that is, client PII, to disk in plaintext. Off, OCR results are held in memory only; up to and including 0.2.0 they were written to `.ledger_cache/ocr` in the working folder whatever this setting. Turning it on is an explicit acceptance of the retention and encryption obligation. |
| `LEDGER_ALLOW_OPEN` | off | `1`, `true` or `yes` permits a paid backend to run with no API keys. Never set it in production. |
| `LEDGER_MAX_CONCURRENCY` | `4` | Maximum `/extract` requests in flight **per key**. `0` disables the cap. A non-integer or negative value refuses to start. |
| `LEDGER_RATE_PER_MINUTE` | `30` | `/extract` requests admitted **per key per minute**, as a token bucket (burst up to the full minute's allowance, refilled continuously). `0` disables the limit. Same fail-fast parsing. |
| `LEDGER_HUNTER_MODEL` | `claude-sonnet-5` | Model for the field-guided (Hunter) reading. |
| `LEDGER_MAPPER_MODEL` | `claude-haiku-4-5` | Model for the document-guided (Mapper) reading. |

### The two fail-closed startup guards

`create_app()` raises `RuntimeError` and the process does not start when either of these is
true. Both guards exist because the dangerous configuration is also the convenient one.

| Configuration | Result | Why |
|---|---|---|
| `LEDGER_API_KEYS` set **and** `LEDGER_BACKEND=claude_cli` | refuses to start | Keys mean real-client traffic. `claude_cli` is one person's Claude subscription: not a resale licence, no BAA, no tenant separation, personal rate limits. It must never serve client traffic. |
| `LEDGER_BACKEND` is a paid backend **and** no `LEDGER_API_KEYS` **and** `LEDGER_ALLOW_OPEN` unset | refuses to start | An unauthenticated, billable extraction endpoint is an open door to a metered service. Set keys, or opt into an open deployment explicitly. |

The one configuration that runs with no keys and no opt-in is `claude_cli` with no keys: the
keyless developer default. It starts, logs `AUTH DISABLED` as a warning, and reports
`"auth": "disabled"` on `/health`.

### What is loaded at startup

For every schema `<schema_id>` found in `LEDGER_CONFIG_DIR`, the registry looks in
`LEDGER_CERT_DIR` for three optional files:

| File | Purpose |
|---|---|
| `<schema_id>.json` | The scalar-field certificate. Without it the schema is `UNCALIBRATED`. |
| `<schema_id>.line_items.json` | The line-item (table row) certificate. Loaded independently: scalars and rows are calibrated against separate populations, so one says nothing about the other. |
| `<schema_id>.model.json` | The fitted confidence model. |

Loading is forgiving on purpose: a malformed schema file is skipped so the others still load,
and a corrupt certificate leaves its schema `UNCALIBRATED` rather than crashing startup.
Serving an honest refusal is better than not serving. `ledger bench --publish-certs DIR`
writes certificates under exactly these names (see `docs/CLI_REFERENCE.md`).

---

## Authentication

When any key is configured, `/schemas` and `/extract` require one of:

```
X-API-Key: <key>
Authorization: Bearer <key>        # scheme is case-insensitive: Bearer, bearer, BEARER
```

Keys are compared in constant time against the configured set; leading and trailing
whitespace on the presented key is stripped. A missing or wrong key returns **401** with
`{"detail": "missing or invalid API key"}`. `/health` is always public so an operator or
load balancer can confirm the posture without a key.

A rejected key is recorded in the audit log (see below) as an `auth_rejected` event with the
correlation id and path; the presented value is not logged.

## Admission control (429)

Each `/extract` is a synchronous, billable model call (roughly 25 s per document), so every
key is admitted through two per-key limits before anything else happens:

| Limit | Variable | Default | Refusal |
|---|---|---|---|
| in-flight requests | `LEDGER_MAX_CONCURRENCY` | 4 | `429`, `Retry-After: 1`, `detail: "too many requests: per-key concurrency limit reached"` |
| requests per minute (token bucket) | `LEDGER_RATE_PER_MINUTE` | 30 | `429`, `Retry-After: <seconds until one token>`, `detail: "too many requests: per-key rate limit reached"` |

The refusal is taken **before** the schema lookup, before the upload is read and before any
model call, so an over-limit caller costs nothing. Keys are tracked by a non-reversible id
(`sha256(key)[:8]`); in open (dev) mode every caller shares the single `open` bucket. The
gate is in-process: the product is one container per tenant, so there is one process to
coordinate. `/health` reports `"rate_limiting": "on"` unless both variables are `0`.
`/schemas` and `/health` are not rate-limited.

## Response headers

Every response, whatever its status, carries:

```
Strict-Transport-Security: max-age=31536000; includeSubDomains
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: no-referrer
Cache-Control: no-store
Content-Security-Policy: default-src 'none'; frame-ancestors 'none'
X-Correlation-Id: <uuid4>
```

The `X-Correlation-Id` is generated server-side per request (an incoming value is not
reflected) and is the key under which anything about the request is logged. Quote it in a
support request. HSTS is only honoured over HTTPS, so terminate TLS in front of the container.
The interactive explorer (`/docs`, `/redoc`) is exempt from the CSP alone, because it is a
real page that loads Swagger UI from a CDN; it keeps every other header.

## Audit log

The `ledger.audit` logger writes one JSON line per `/extract` call, and one per `401` or
`429` refusal. Under `uvicorn` with no further logging configuration it goes to stdout; if
root logging is configured in the process it propagates there instead and is not duplicated.

```json
{"event": "extract", "ts": "2026-09-02T18:43:17.786+00:00",
 "correlation_id": "f11d246a-313e-453e-a25a-7f1457d1bf12", "key_id": "2bb80d53",
 "schema_id": "invoice.v1", "doc_hash": "1a855d44…", "bytes": 1468, "status": 200,
 "certified": true, "straight_through": false, "accepted": 4, "needs_review": 3,
 "accepted_rows": 0, "uncertified_rows": 0, "certificate_id": "adaad8c3eb073df2",
 "duration_ms": 24810.3}
```

| Field | Meaning |
|---|---|
| `event` | `extract`, or `auth_rejected` for a `401` |
| `correlation_id` | the `X-Correlation-Id` the caller received |
| `key_id` | `sha256(api_key)[:8]`; `open` in dev mode; absent on `auth_rejected` |
| `schema_id` | the requested schema, **only if it is a loaded schema**; `null` otherwise, because an unknown id is caller-chosen text |
| `doc_hash` | SHA-256 of the uploaded bytes, the same value as `audit.doc_hash` in the response; `null` if the request was refused before the upload was read |
| `bytes` | upload size |
| `status` | the HTTP status returned |
| `refused` | `rate` or `concurrency`, on a `429` |
| `certified`, `straight_through`, `accepted`, `needs_review`, `accepted_rows`, `uncertified_rows`, `certificate_id` | the outcome, as counts and flags, on a `200` |
| `duration_ms`, `ts` | wall time and UTC timestamp |

The line is value-free by construction: it never contains a document byte, an extracted
value, a field name with its value, or the caller's filename. A test asserts that none of the
scripted extraction values appear in it.

---

## Endpoints

### `GET /health`

Public. Liveness plus the operational posture.

```bash
curl -s localhost:8000/health
```

```json
{
  "status": "ok",
  "backend": "anthropic_sdk",
  "schemas": 2,
  "auth": "enabled",
  "transcript_persistence": "off",
  "rate_limiting": "on"
}
```

| Field | Values |
|---|---|
| `status` | always `"ok"` if the process answers |
| `backend` | the configured `LEDGER_BACKEND` |
| `schemas` | number of schemas loaded |
| `auth` | `"enabled"` when keys are configured, otherwise `"disabled"` |
| `transcript_persistence` | `"on"` only when `LEDGER_PERSIST_TRANSCRIPTS` is set |
| `rate_limiting` | `"on"` unless both `LEDGER_MAX_CONCURRENCY` and `LEDGER_RATE_PER_MINUTE` are `0` |

Before exposing a service, expect `auth: "enabled"`, `transcript_persistence: "off"` and
`rate_limiting: "on"`.

### `GET /schemas`

Authenticated. Lists every loaded schema with its certification status. The scalar and
line-item certificates are reported separately because the common case is a schema whose
scalar fields are certified while its line items are not, and a single boolean would
misrepresent that.

```bash
curl -s -H "X-API-Key: $KEY" localhost:8000/schemas
```

```json
[
  {
    "schema_id": "invoice.v1",
    "name": "Supplier invoice",
    "version": "7671133a1d64974a",
    "fields": ["invoice_number", "invoice_date", "supplier_name", "subtotal",
               "tax_amount", "total_amount", "purchase_order_number"],
    "tables": [],
    "required_fields": ["invoice_number", "invoice_date", "supplier_name", "total_amount"],
    "certified": true,
    "certificate": {
      "id": "adaad8c3eb073df2",
      "tier": "tier1_practical",
      "alpha": 0.05,
      "delta": 0.05,
      "coverage": 1.0,
      "scope": "scalar_fields"
    },
    "line_items_certified": false,
    "line_item_certificate": null
  }
]
```

| Field | Meaning |
|---|---|
| `version` | The schema's content hash. Edit the schema and it changes; every extraction records it. |
| `required_fields` | The fields that must all be auto-accepted for a document to be `straight_through`. |
| `certified` / `certificate` | Whether a scalar certificate is loaded, and its summary. `tier` is `tier1_practical` (an expectation bound, `E[risk] <= alpha`) or `tier3_rigorous` (a PAC bound, `P(risk > alpha) <= delta`). A genuine **Tier-3 certificate has issued on the photos corpus via Learn-then-Test** (D-31; `reports/tier3/`); CORD's certificates are `tier1_practical`. The service loads whichever tier the certificate file carries. `coverage` is the coverage achieved on the calibration set, not a promise about your traffic. |
| `line_items_certified` / `line_item_certificate` | The same, for table rows. On CORD this is `false` (D-27). |

### `POST /extract`

Authenticated. Extracts one document against one schema and returns accepted values and
values needing review **as separate objects**. This shape is deliberate (D-16): given a flat
record with a confidence column, an integrator writes `record["total_amount"]` and ignores
the confidence on the first deadline, which silently reintroduces the failure the engine
exists to prevent.

**Request:** `multipart/form-data`

| Part | Type | Required | Notes |
|---|---|---|---|
| `file` | file | yes | The document. Type is decided by the **filename suffix** (lowercased): `.pdf`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.tif`, `.tiff`, `.bmp`. |
| `schema_id` | string | yes | A `schema_id` from `/schemas`, for example `invoice.v1`. |

Limits: the upload is read in 1 MiB chunks and rejected the moment it exceeds
**32 MiB (33,554,432 bytes)**, before the whole body is buffered. A PDF with more than
**200 pages** is rejected during ingestion.

```bash
curl -s -H "X-API-Key: $KEY" \
  -F file=@invoice.pdf -F schema_id=invoice.v1 \
  localhost:8000/extract
```

**Response:** always `200` when extraction ran, including for an uncalibrated schema. The
extraction genuinely succeeded and the values are useful to a human; `certified: false` at the
top level is how you find out nothing was vouched for.

```json
{
  "certified": true,
  "straight_through": false,
  "accepted": {
    "invoice_number": "INV-2026-0871",
    "invoice_date": "2026-03-14",
    "supplier_name": "ACME SUPPLIES LTD",
    "total_amount": "17.041,61"
  },
  "accepted_tables": {},
  "needs_review": [
    {
      "field": "purchase_order_number",
      "value": null,
      "confidence": 0.935,
      "reasons": ["score 0.935 below certified threshold 0.9592"],
      "page": 1,
      "evidence": "null_corroborated"
    }
  ],
  "uncertified": { "tables": {} },
  "provenance": {
    "invoice_number": {
      "match_kind": "exact",
      "page_number": 1,
      "char_start": 412,
      "char_end": 425,
      "bbox": [72.0, 118.4, 164.2, 129.6],
      "similarity": 1.0,
      "occurrences": 1,
      "context": "Invoice No. INV-2026-0871",
      "label_conflict": null,
      "ambiguous_placement": false
    }
  },
  "audit": {
    "doc_hash": "3f9c...",
    "schema_id": "invoice.v1",
    "schema_version": "7671133a1d64974a",
    "certificate_id": "adaad8c3eb073df2",
    "threshold": 0.9592,
    "model": "claude-sonnet-5",
    "configuration": {
      "binding_version": 1, "backend": "claude_cli", "hunter_model": "claude-sonnet-5",
      "mapper_model": "claude-haiku-4-5", "prompt_hash": "8843c8a1dbe3d5f1",
      "use_mapper": true, "fast_path": true, "n_few_shot": 0, "dpi": 200, "ocr": true,
      "field_priors_hash": null
    },
    "models": {
      "hunter": {"requested": "claude-sonnet-5", "reported": "claude-sonnet-5",
                 "backend_version": "claude-code 2.1.347", "cached": false, "failed": false},
      "mapper": {"requested": "claude-haiku-4-5", "reported": "claude-haiku-4-5",
                 "backend_version": "claude-code 2.1.347", "cached": false, "failed": false}
    },
    "normalisation_spec_hash": "75fa10e0ebd5e84c",
    "sampling_control": "none"
  },
  "cost_usd": 0.0182,
  "warnings": []
}
```

The values above are illustrative of the shape; the hero example in the README shows a real
run. Field by field:

| Field | Type | Meaning |
|---|---|---|
| `certified` | bool | `true` when a scalar certificate covers this schema. `false` means `UNCALIBRATED`: `accepted` is empty and every field is in `needs_review`. |
| `straight_through` | bool | Every required field auto-accepted and no required table failed its line-item certificate. The only sense in which a document "posts itself". |
| `accepted` | object | `field -> value` for fields the engine auto-accepted under the certificate. Nothing else is ever in here. |
| `accepted_tables` | object | `table -> {certified: true, certificate_id, rows: [{row, confidence, row_index}]}`. A row is here **only** if it cleared a real threshold from a real line-item certificate. |
| `needs_review` | array | One entry per field not auto-accepted: `field`, `value`, `confidence` (4 dp), `reasons` (human-readable, never empty), `page`, `evidence` (the anchor `match_kind`). A field is never in both `accepted` and `needs_review`. |
| `uncertified.tables` | object | Every table with rows that did not auto-accept, with the engine's own table diagnostics (`n_rows`, `row_count_agrees`, `anchored_rows`, `anchored_cells`, `row_evidence`, `row_confidence`, `row_decision`, `certificate_id`), plus `certified: false`, `rows` (each with a `why`), `why_uncertified` and `rows_located_on_page`. With no line-item certificate every table lands here. |
| `provenance` | object | `field -> anchor` for every field, accepted or not. Computed by locating the value in the page's own text, never reported by the model. |
| `audit` | object | Everything needed to reconstruct the decision months later: document hash, schema id and version, the certificate id and threshold applied, model, `configuration` (backend, requested models, prompt hash and switches: what a certificate is bound to), `models` (per call: the model requested, the model the backend reported serving it, the backend version, and whether it came from cache or failed; `mapper` is null when the second reading did not run), normalisation-spec hash, and `sampling_control` (always `"none"`: the backends expose no temperature or seed, so determinism is not claimed). |
| `cost_usd` | number | Measured cost of this extraction from all four token usage fields. |
| `warnings` | array | Ingestion and engine warnings, for example `OUT OF CALIBRATION: ...` when the document's page evidence type was not in the calibration corpus (nothing auto-accepts in that case), `OUT OF CERTIFICATE: ...` when a call was served by a model other than the one the certificate was calibrated on, `CERTIFICATE REFUSED: ...` when the certificate names a different configuration (each differing key is listed) or was calibrated before Ledger isolated its Claude CLI calls, or the `UNCALIBRATED` notice. |

**Anchor `match_kind` values** (the `evidence` field and `provenance[*].match_kind`):

| Value | Meaning |
|---|---|
| `exact` / `normalised` | the value is on the page (`1,368.00` and `1368.00` are the same value) |
| `fuzzy` | probably on the page, read imperfectly; weak evidence |
| `absent` | the value is on no page we could read: the invention signal |
| `null_corroborated` | nothing returned, and the field's label is not on the page either |
| `null_contradicted` | nothing returned, but the label is printed: a probable miss |
| `no_text` | we could not check; not evidence either way, and never auto-accepted |

**`why` on an uncertified row** is one of two strings: `"the row key was not found anywhere on
the page"` or `"row confidence is below the line-item certificate threshold"`.
**`why_uncertified`** on a table is either `"no line-item certificate covers this schema, so
no row can auto-accept"` or `"<n> of <m> rows fall below the line-item certificate
threshold"`.

### Error responses

All errors are FastAPI's `{"detail": "..."}` shape.

| Status | When | `detail` |
|---|---|---|
| `400` | the uploaded file is empty | `empty upload` |
| `401` | keys are configured and none matched | `missing or invalid API key` |
| `404` | `schema_id` is not a loaded schema | `unknown schema '<id>'` |
| `413` | the upload exceeds 32 MiB | `file exceeds 33554432 bytes` |
| `413` | ingestion refused the document: more than 200 pages, or a page/image over 50 megapixels | the refusal's `detail`: names the limit that was hit, never a path or filename |
| `415` | the filename suffix is not an accepted type | `unsupported file type '<suffix>'; expected one of [...]` |
| `422` | `file` or `schema_id` is missing from the multipart body | FastAPI's validation error |
| `429` | the key is over its concurrency cap or rate limit | `too many requests: per-key ... limit reached`, with `Retry-After` |
| `500` | anything unhandled | `internal error`, plus a `correlation_id` field equal to the `X-Correlation-Id` header. Nothing else: the detail is in the server log under that id. |

Checks run in this order for `/extract`: authentication, then admission control, then schema
lookup, then suffix, then size, then emptiness, then ingestion.

---

## Integrating safely

1. **Read only `accepted` and `accepted_tables` for unattended posting.** Everything else is
   for a human. This is enforced by shape, not by a flag you could forget.
2. **Check `certified` on every response.** A schema can lose its certificate when a schema,
   model or normalisation-spec change invalidates it, and the response will say so.
3. **Store the `audit` block with the posted record.** It is the reconstructable decision:
   which certificate, which threshold, which schema version, which spec.
4. **Do not treat `straight_through: false` as an error.** It means at least one required
   field needs a human. The CLI mirrors this with exit code `2`.
5. **Do not persist transcripts on the service** unless you own the retention obligation.
   With persistence off, no client document and no extracted value is written to disk beyond
   the request.

## What the API does not do

- It does not return a merged record with a confidence column. See D-16.
- It does not certify anything without a certificate on disk. There is no configuration path
  to a guarantee that was not earned by calibration on labelled data.
- It does not meter cost per key. It limits concurrency and request rate per key (above);
  it does not account for spend or enforce a monthly quota.
- It does not reflect a caller-supplied correlation id; the id is always server-generated.
- It does not claim determinism: `sampling_control` is `"none"` on every response.
