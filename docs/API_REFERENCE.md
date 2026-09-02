# HTTP API reference

The HTTP service exposes exactly what the engine already guarantees and nothing more. Three
endpoints, one response shape, and two startup guards that refuse the configurations that
must never reach production. Everything on this page is derived from `src/ledger/api.py` as
shipped; where the code names a known gap, so does this page.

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
| `LEDGER_PERSIST_TRANSCRIPTS` | off | `1`, `true` or `yes` turns on the transcript cache for the service. Off by default because the cache writes extracted field values and model reasoning, that is, client PII, to disk in plaintext. Turning it on is an explicit acceptance of the retention and encryption obligation. |
| `LEDGER_ALLOW_OPEN` | off | `1`, `true` or `yes` permits a paid backend to run with no API keys. Never set it in production. |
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

**Known gap, named in the code:** there is no per-key rate limit or concurrency cap beyond the
ASGI threadpool. Each `/extract` is a synchronous, billable model call (the code notes roughly
25 s per document), so a keyed-but-abusive tenant can still exhaust the pool and run up cost.
Acceptable while key-holders are trusted pilot partners; add a quota gate before an untrusted
prospect gets a key.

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
  "transcript_persistence": "off"
}
```

| Field | Values |
|---|---|
| `status` | always `"ok"` if the process answers |
| `backend` | the configured `LEDGER_BACKEND` |
| `schemas` | number of schemas loaded |
| `auth` | `"enabled"` when keys are configured, otherwise `"disabled"` |
| `transcript_persistence` | `"on"` only when `LEDGER_PERSIST_TRANSCRIPTS` is set |

Before exposing a service, expect `auth: "enabled"` and `transcript_persistence: "off"`.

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
      "reasons": ["score 0.935 below certified threshold 0.9576"],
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
    "threshold": 0.9576,
    "model": "claude-sonnet-5",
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
| `audit` | object | Everything needed to reconstruct the decision months later: document hash, schema id and version, the certificate id and threshold applied, model, normalisation-spec hash, and `sampling_control` (always `"none"`: the backends expose no temperature or seed, so determinism is not claimed). |
| `cost_usd` | number | Measured cost of this extraction from all four token usage fields. |
| `warnings` | array | Ingestion and engine warnings, for example `OUT OF CALIBRATION: ...` when the document's page evidence type was not in the calibration corpus (nothing auto-accepts in that case), or the `UNCALIBRATED` notice. |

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
| `413` | the PDF has more than 200 pages | the ingestion message naming the page limit |
| `415` | the filename suffix is not an accepted type | `unsupported file type '<suffix>'; expected one of [...]` |
| `422` | `file` or `schema_id` is missing from the multipart body | FastAPI's validation error |

Checks run in this order for `/extract`: authentication, then schema lookup, then suffix,
then size, then emptiness, then ingestion.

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
- It does not rate-limit or meter per key (known gap above).
- It does not claim determinism: `sampling_control` is `"none"` on every response.
