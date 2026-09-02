# Ledger — SecOps hardening pass (2026-09-02)

**Commits (merged into `develop` 2026-09-03):**

| Commit | Scope |
|---|---|
| `513528f` | `harden(api)`: security headers, generic 500s, per-key admission control, value-free audit log (+16 tests) |
| `178b274` | `ci+docker`: pip-audit severity gate, full-history gitleaks, SBOM; actions pinned to SHAs; base image pinned by digest |
| `7ed8f7a` | `docs`: `SECURITY.md`; API reference, VPC runbook §3/§4, ARCHITECTURE, CHANGELOG, audit remediation-status table |

**Gate state:** ruff clean · mypy --strict clean (23 files) · **591 passed** (575 + 16 new), run against the worktree's `src` (`PYTHONPATH` — note below).

---

## 1. API hardening (`src/ledger/api.py`) — done

| Ask | Built | Standard |
|---|---|---|
| (a) Security headers on every response | `HardeningMiddleware` (pure ASGI, not `BaseHTTPMiddleware`) stamps HSTS, `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, `CSP: default-src 'none'; frame-ancestors 'none'` on 200/401/404/413/422/429/500 alike. `/docs`, `/redoc` exempt from the CSP only (Swagger loads from a CDN). | §7, §10 |
| (b) Global exception handler | Caught **inside** the middleware (below Starlette's `ServerErrorMiddleware`) so the replacement 500 still carries headers + id. Body is exactly `{"detail": "internal error", "correlation_id": <uuid4>}`; detail logged on `ledger.api` under the id. Ingestion refusals now return `DocumentRejected.detail` (413) instead of `str(exc)`. | §13 |
| (c) Per-key concurrency cap + token bucket | `KeyGate`: lock-guarded, in-process, injectable clock. `LEDGER_MAX_CONCURRENCY` (4) / `LEDGER_RATE_PER_MINUTE` (30); `0` disables; malformed value → `RuntimeError` at startup (no silent default). 429 + `Retry-After`, refused before schema lookup / upload read / model call. Keyed by `sha256(key)[:8]`; `"open"` in dev mode. | §13 (rate limiting) |
| (d) Value-free audit log | Logger `ledger.audit`, one JSON line per `/extract` and per 401/429: `correlation_id, key_id, schema_id (only if loaded), doc_hash, bytes, status, certified, straight_through, accepted, needs_review, accepted_rows, uncertified_rows, certificate_id, refused, duration_ms, ts`. Never a byte, value or filename — asserted by test against the scripted TRUTH values. `create_app` attaches a stdout handler only if root logging is unconfigured. | §12.2 |
| Correlation id header | `X-Correlation-Id`, server-generated, never reflected. | — |
| `/health` | adds `"rate_limiting": "on"/"off"`. | — |

**Tests added (tests/test_api.py):** `TestSecurityHeaders` (2), `TestGenericErrorHandling` (2), `TestKeyGate` (6, incl. 50-thread contention admitting exactly the cap), `TestAdmissionControl` (4, incl. end-to-end 429 while a request blocks in the threadpool and slot release after), `TestAuditLog` (2).

**Design notes worth knowing**
- `BackendError` is *already* degraded gracefully by the engine (all fields → review, 200). The 500 path is for genuinely unhandled errors; the test uses a `RuntimeError` from `LedgerEngine.process` with a fake path/stderr in the message and proves it is in the log and not in the response.
- Gate order: concurrency check → token debit → in-flight increment, atomically; a refusal changes nothing.

## 2. CI supply chain (`.github/workflows/ci.yml`) — done

- `dependency-audit`: `pip-audit==2.10.1 -r requirements.lock --require-hashes --format json`, exit 1 tolerated, then **`scripts/audit_gate.py --fail-on HIGH`** (queries OSV per advisory; unknown severity fails; report uploaded as artifact). Verified locally: lock is clean today (0 advisories); synthetic report with Pillow GHSA-8ghj-p4vj-mr35 fails; `--offline` fails on unknown.
- `secret-scan`: `gitleaks/gitleaks-action` v3.0.0, `fetch-depth: 0`, PR comments off. Local run of gitleaks 8.28.0 over all 92 commits: **no leaks**.
- `sbom`: `anchore/sbom-action` v0.24.2, SPDX JSON artifact, reads `uv.lock`.
- All actions pinned to full SHAs resolved from the GitHub API today (checkout v4.4.0 `11d5960a…`, setup-python v5.6.0 `a26af69b…`, setup-uv v3.2.4 `caf0cab7…`, upload-artifact v4.6.2 `ea165f8d…`, sbom-action v0.24.2 `3ad72834…`, gitleaks-action v3.0.0 `e0c47f4f…`). Workflow-level `permissions: contents: read`. YAML parses; existing four jobs untouched apart from the pins.

## 3. Dockerfile digest — done (real digest, no TODO)

`FROM python:3.12-slim-bookworm@sha256:782412e85d0f0984994c290652577d4018aff08145c85b262bb63dc0c7522254` — the multi-arch **index** digest (3.12.14, created 2026-09-01) from `docker buildx imagetools inspect`; amd64 manifest is `9c47360a…`. Refresh command recorded in the Dockerfile comment.

## 4. `SECURITY.md` — done

Private disclosure (owner's email; 3 wd ack / 10 wd triage / 90-day window), supported line `0.1.x`, data-handling posture summarised from runbook §4 as enforced (egress, disk, logs, auth, headers, caps, supply chain), out-of-scope list.

## 5. Docs — done

`docs/API_REFERENCE.md` (env vars, "Admission control (429)", "Response headers", "Audit log" with example line + field table, 429/500 error rows, corrected 413 detail, `rate_limiting` on `/health`, new check order, known-gap statements removed), `docs/VPC_RUNBOOK.md` §3 + §4 (known-gap paragraph replaced; HSTS/TLS note; where to ship the audit log), `docs/ARCHITECTURE.md` API row, `CHANGELOG.md` "Security" entry, `docs/elevation/security.md` remediation-status table (findings 1,2,4,6,7,8,9,10 closed; 3 partial; 5 and 11 open).

---

## Verification

```
PYTHONPATH=<worktree>/src .venv/bin/python -m ruff check src tests scripts   # clean
PYTHONPATH=<worktree>/src .venv/bin/python -m mypy                            # clean, strict
PYTHONPATH=<worktree>/src .venv/bin/python -m pytest -p no:warnings           # 591 passed
```

**Important for anyone re-running:** the venv's editable install (`_editable_impl_ledger_extract.pth`) points at the **main checkout's** `src`, not the worktree's. Without `PYTHONPATH=<worktree>/src`, pytest imports the main-checkout `ledger` (which also carries an uncommitted `calibrate.py` change) and the new tests fail with `unexpected keyword argument 'rate_per_minute'`. `mypy` is unaffected (`mypy_path = "src"`, cwd-relative).

## Left open / for the next revision

1. **Finding 5** (append-only `ReviewStore` audit + purge + retention on the API path) — narrowed by the request audit log, not closed.
2. **Finding 11** — `ingest()` convenience wrapper still leaves renders in an unremoved `mkdtemp` (`ingest.py:518`); not on the API path.
3. **CORS** still deliberately undefined (fail-safe). Policy stated in the remediation table: explicit allowlist, never `*` with credentials.
4. `scripts/audit_gate.py` maps CVSS vectors to a *band* conservatively rather than computing exact scores; if a false HIGH ever blocks, the remedy is `--ignore-vuln ID` with a written reason, not lowering the gate.
5. `gitleaks-action` needs `GITLEAKS_LICENSE` only if the repo moves under an organisation.
6. Not done by instruction: nothing pushed; `ledger bench` not run.
