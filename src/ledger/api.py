"""HTTP service -- optional, and deliberately narrow.

The API exposes exactly what the engine already guarantees and nothing more. Two decisions
shape it, both of which make it *less* convenient than a typical extraction endpoint:

**1. `POST /extract` returns accepted values and reviewed values in separate objects.**
Not one merged record with a confidence column beside it. An integrator writing
`record["total_amount"]` must not be able to silently consume a value the engine declined to
vouch for -- and given a flat dict with a confidence field, that is exactly what happens on
the first deadline. The shape enforces the distinction the product exists to make.

**2. An uncalibrated schema returns HTTP 200 with everything under `needs_review`.**
Not an error, because the extraction genuinely succeeded and the values are useful to a human.
But `certified: false` is at the top level of every response, so a caller cannot fail to see it.

FastAPI is an optional dependency; the engine, CLI, benchmark and tests all run without it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ledger.backends import TranscriptCache, get_backend
from ledger.calibrate import CalibrationCertificate
from ledger.confidence import ConfidenceModel
from ledger.engine import (
    NATIVE_SET_DIR,
    Decision,
    DocumentResult,
    LedgerEngine,
    evidence_gap,
    native_only,
)
from ledger.ingest import DocumentRejected, Ingestor
from ledger.schema import DocumentSchema, load_schema

# Imported at MODULE level, not inside build_app. This file uses
# `from __future__ import annotations`, so route annotations are strings that FastAPI
# resolves against the module globals -- a function-local import leaves `UploadFile` as an
# unresolvable ForwardRef and every route fails at request time, not at import time.
try:
    from fastapi import (
        Depends,
        FastAPI,
        File,
        Form,
        Header,
        HTTPException,
        Request,
        UploadFile,
    )
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import JSONResponse
    from starlette.datastructures import MutableHeaders

    FASTAPI_AVAILABLE = True
except ImportError:  # pragma: no cover - depends on the environment
    FASTAPI_AVAILABLE = False

if TYPE_CHECKING:  # pragma: no cover - typing only
    from fastapi import FastAPI
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

    from ledger.ingest import IngestResult

__all__ = ["HardeningMiddleware", "KeyGate", "build_app", "create_app", "key_id"]

MAX_UPLOAD_BYTES = 32 * 1024 * 1024  # matches the vision request limit
UPLOAD_CHUNK_BYTES = 1 << 20
ALLOWED_SUFFIXES = frozenset({".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif",
                              ".tiff", ".bmp"})

# Per-key admission control. Each /extract is a ~25s synchronous, billable model call, so an
# abusive key-holder could otherwise exhaust the threadpool and run up cost. In-process on
# purpose: the product ships single-tenant into a client's VPC, so there is exactly one
# process to coordinate and a Redis would be a second thing to secure for no gain. `0`
# disables the respective limit.
DEFAULT_MAX_CONCURRENCY = 4
DEFAULT_RATE_PER_MINUTE = 30

CORRELATION_HEADER = "X-Correlation-Id"
# Every response, including errors. A JSON API has nothing for a browser to render, so the
# CSP forbids everything; HSTS is only honoured over TLS, which is the VPC deployment.
SECURITY_HEADERS: dict[str, str] = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}
# FastAPI's interactive explorer is a real HTML page that loads Swagger/ReDoc from a CDN;
# the JSON-API CSP would blank it. It keeps every other header.
CSP_EXEMPT_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})


def key_id(api_key: str) -> str:
    """A stable, non-reversible identifier for an API key, for logs and the rate gate.

    Eight hex characters of the key's SHA-256: enough to tell keys apart in an audit trail,
    useless for recovering the key. The raw key is never stored or logged anywhere.
    """
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:8]


class KeyGate:
    """Per-key in-flight cap plus token-bucket rate limit, lock-guarded.

    `acquire` admits or refuses in one atomic step; a refusal is `(reason, retry_after_s)`
    and changes nothing. Every admission must be paired with a `release`. `clock` is
    injectable so the refill can be tested without sleeping.
    """

    def __init__(
        self,
        *,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        rate_per_minute: int = DEFAULT_RATE_PER_MINUTE,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_concurrency < 0 or rate_per_minute < 0:
            raise ValueError("limits must be >= 0 (0 disables the limit)")
        self.max_concurrency = max_concurrency
        self.rate_per_minute = rate_per_minute
        self._clock = clock
        self._lock = threading.Lock()
        self._in_flight: dict[str, int] = {}
        self._tokens: dict[str, float] = {}
        self._refilled_at: dict[str, float] = {}

    @property
    def enabled(self) -> bool:
        return self.max_concurrency > 0 or self.rate_per_minute > 0

    def acquire(self, key: str) -> tuple[str, int] | None:
        with self._lock:
            if self.max_concurrency and self._in_flight.get(key, 0) >= self.max_concurrency:
                return ("concurrency", 1)
            if self.rate_per_minute:
                now = self._clock()
                per_second = self.rate_per_minute / 60.0
                tokens = self._tokens.get(key, float(self.rate_per_minute))
                elapsed = now - self._refilled_at.get(key, now)
                tokens = min(float(self.rate_per_minute), tokens + elapsed * per_second)
                self._refilled_at[key] = now
                if tokens < 1.0:
                    self._tokens[key] = tokens
                    return ("rate", max(1, math.ceil((1.0 - tokens) / per_second)))
                self._tokens[key] = tokens - 1.0
            self._in_flight[key] = self._in_flight.get(key, 0) + 1
            return None

    def release(self, key: str) -> None:
        with self._lock:
            remaining = self._in_flight.get(key, 0) - 1
            if remaining > 0:
                self._in_flight[key] = remaining
            else:
                self._in_flight.pop(key, None)

    def in_flight(self, key: str) -> int:
        with self._lock:
            return self._in_flight.get(key, 0)


class HardeningMiddleware:
    """Security headers, a correlation id, and a generic 500 on every response.

    Pure ASGI rather than `BaseHTTPMiddleware`: an exception raised by the engine inside the
    threadpool must be caught HERE, below Starlette's server-error layer, so the response
    written in its place still carries the headers and the correlation id. The detail --
    subprocess stderr, file names, internal paths -- is logged server-side under that id
    and never reaches the caller.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        correlation_id = str(uuid.uuid4())
        scope.setdefault("state", {})["correlation_id"] = correlation_id
        path = str(scope.get("path", ""))
        response_started = False

        async def send_wrapped(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    if name == "Content-Security-Policy" and path in CSP_EXEMPT_PATHS:
                        continue
                    headers[name] = value
                headers[CORRELATION_HEADER] = correlation_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapped)
        except Exception:
            logging.getLogger("ledger.api").exception(
                "unhandled error correlation_id=%s path=%s", correlation_id, path
            )
            if response_started:
                raise  # headers are gone; nothing safe can be appended to a half-sent body
            response = JSONResponse(
                {"detail": "internal error", "correlation_id": correlation_id},
                status_code=500,
            )
            await response(scope, receive, send_wrapped)


@dataclass
class CertificateSet:
    """One folder's certificates: per schema, scalar and line-item, and the scoring model."""

    certificates: dict[str, CalibrationCertificate] = field(default_factory=dict)
    table_certificates: dict[str, CalibrationCertificate] = field(default_factory=dict)
    models: dict[str, ConfidenceModel] = field(default_factory=dict)


class SchemaRegistry:
    """Schemas and their certificates, loaded once at startup.

    A schema without a certificate is served, and serves `UNCALIBRATED`. Refusing to load it
    would push callers towards running the engine outside the service to get an answer, which
    is worse than serving an honest one.

    Certificates come in two sets. The default set is `certificate_dir` itself. The native
    set, `certificate_dir/native/`, holds certificates calibrated on documents whose every
    page had a native text layer; it is loaded only from certificates whose own evidence mix
    says so. A document is read under the native set only when `engine.evidence_gap` finds
    no page kind the native certificate did not see; every other document, mixed ones
    included, is read under the default set, whose engine then applies its own evidence
    check. The two populations are disjoint, so each certificate's guarantee is for its own
    population, and no document is covered by both.
    """

    def __init__(self, config_dir: str | Path, certificate_dir: str | Path | None = None):
        self.config_dir = Path(config_dir)
        self.certificate_dir = Path(certificate_dir) if certificate_dir else None
        self.schemas: dict[str, DocumentSchema] = {}
        self.default = CertificateSet()
        self.native = CertificateSet()
        # The default set's tables under their historical names.
        self.certificates = self.default.certificates
        # Line-item certificates live in a separate file per schema (`<id>.line_items.json`)
        # and are loaded independently. A schema may have one, the other, both or neither:
        # scalars and table cells are calibrated against separate populations, so certifying
        # one says nothing about the other and the loader must not couple them.
        self.table_certificates = self.default.table_certificates
        self.models = self.default.models
        self._load()

    def _load(self) -> None:
        for path in sorted(self.config_dir.glob("*.json")):
            try:
                schema = load_schema(path)
            except Exception:  # a malformed config must not stop the others loading
                continue
            self.schemas[schema.id] = schema
            if self.certificate_dir is None:
                continue
            self._load_set(self.default, self.certificate_dir, schema.id, native=False)
            native_dir = self.certificate_dir / NATIVE_SET_DIR
            if native_dir.is_dir():
                self._load_set(self.native, native_dir, schema.id, native=True)

    @staticmethod
    def _load_set(
        target: CertificateSet, folder: Path, sid: str, *, native: bool
    ) -> None:
        log = logging.getLogger(__name__)
        cert_path = folder / f"{sid}.json"
        if cert_path.exists():
            # A corrupt certificate must leave the schema UNCALIBRATED, not crash
            # startup: serving honestly is better than not serving.
            with contextlib.suppress(Exception):
                target.certificates[sid] = CalibrationCertificate.load(cert_path)
        table_cert_path = folder / f"{sid}.line_items.json"
        if table_cert_path.exists():
            with contextlib.suppress(Exception):
                target.table_certificates[sid] = CalibrationCertificate.load(table_cert_path)
        model_path = folder / f"{sid}.model.json"
        if model_path.exists():
            with contextlib.suppress(Exception):
                target.models[sid] = ConfidenceModel.load(model_path)
        if sid in target.certificates and sid not in target.models:
            # The engine would refuse it anyway (hash check); dropping it here makes
            # /schemas advertise the truth -- UNCALIBRATED -- instead of a certificate
            # the service cannot honour.
            log.warning(
                "certificate for %s in %s has no %s beside it; it is not loaded. Re-run "
                "the benchmark with --publish-certs.", sid, folder, model_path.name,
            )
            del target.certificates[sid]
        for registry, label in ((target.certificates, "certificate"),
                                (target.table_certificates, "line-item certificate")):
            legacy = registry.get(sid)
            if legacy is None:
                continue
            if not legacy.binding:
                # Issued before configuration binding: the engine refuses it on every
                # request, so advertising it on /schemas would be advertising a
                # guarantee the service will not honour.
                log.warning(
                    "%s for %s predates configuration binding (models, prompts, "
                    "switches); the schema is served UNCALIBRATED. Re-issue it with "
                    "--publish-certs.", label, sid,
                )
                del registry[sid]
            elif "context_isolation" not in legacy.binding:
                # Calibrated before the CLI calls were isolated: refused the same way.
                log.warning(
                    "%s for %s was calibrated before Ledger isolated its Claude CLI "
                    "calls; the schema is served UNCALIBRATED. Recalibrate with "
                    "--publish-certs.", label, sid,
                )
                del registry[sid]
            elif native and not native_only(legacy.evidence_mix):
                # The native set decides which documents it reads by evidence; a
                # certificate in it that saw other pages would claim documents it was
                # never calibrated on.
                log.warning(
                    "%s for %s in %s was not calibrated on native-text pages only "
                    "(evidence %s); it is not loaded.", label, sid, folder,
                    dict(legacy.evidence_mix),
                )
                del registry[sid]

    def certificate_set(self, schema_id: str, ingested: IngestResult) -> CertificateSet:
        """The set a document is read under: native when its native certificate covers every
        page kind of the document, else the default set."""
        native_cert = self.native.certificates.get(schema_id)
        if native_cert is not None and not evidence_gap(native_cert.evidence_mix, ingested):
            return self.native
        return self.default

    def describe(self) -> list[dict[str, Any]]:
        out = []
        for sid, schema in sorted(self.schemas.items()):
            cert = self.certificates.get(sid)
            tcert = self.table_certificates.get(sid)
            ncert = self.native.certificates.get(sid)
            out.append({
                "schema_id": sid,
                "name": schema.name,
                "version": schema.version_hash(),
                "fields": [f.name for f in schema.fields],
                "tables": [t.name for t in schema.tables],
                "required_fields": schema.required_field_names(),
                "certified": cert is not None,
                "certificate": {
                    "id": cert.certificate_id, "tier": cert.tier, "alpha": cert.alpha,
                    "delta": cert.delta, "coverage": cert.coverage,
                    "scope": cert.scope, "configuration": cert.binding,
                } if cert else None,
                # Advertised separately so a caller can see that a schema's scalar fields are
                # certified while its line items are not -- the common case, and one that a
                # single `certified` boolean would misrepresent.
                "native_certificate": {
                    "id": ncert.certificate_id, "tier": ncert.tier, "alpha": ncert.alpha,
                    "delta": ncert.delta, "coverage": ncert.coverage,
                    "scope": ncert.scope, "evidence_mix": dict(ncert.evidence_mix),
                    "configuration": ncert.binding,
                } if ncert else None,
                "line_items_certified": tcert is not None,
                "line_item_certificate": {
                    "id": tcert.certificate_id, "tier": tcert.tier, "alpha": tcert.alpha,
                    "delta": tcert.delta, "coverage": tcert.coverage,
                    "scope": tcert.scope, "configuration": tcert.binding,
                } if tcert else None,
            })
        return out


def build_app(
    registry: SchemaRegistry,
    *,
    backend_name: str = "claude_cli",
    hunter_model: str = "claude-sonnet-5",
    mapper_model: str = "claude-haiku-4-5",
    api_keys: set[str] | None = None,
    persist_transcripts: bool = False,
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
    rate_per_minute: int = DEFAULT_RATE_PER_MINUTE,
) -> FastAPI:
    if not FASTAPI_AVAILABLE:
        raise ImportError(
            "the HTTP service needs FastAPI: pip install 'ledger-extract[api]'. "
            "The engine, CLI and benchmark all run without it."
        )

    app = FastAPI(
        title="Ledger",
        summary="Document extraction with certified selective acceptance",
        version="0.1.2",
    )
    app.add_middleware(HardeningMiddleware)
    gate = KeyGate(max_concurrency=max_concurrency, rate_per_minute=rate_per_minute)
    audit_log = logging.getLogger("ledger.audit")

    def audit(entry: dict[str, Any], started: float) -> None:
        # One JSON line per /extract, value-free by construction: identifiers, hashes,
        # counts and timings only. Never a document byte, never an extracted value.
        entry["duration_ms"] = round((time.monotonic() - started) * 1000, 1)
        entry["ts"] = datetime.now(UTC).isoformat(timespec="milliseconds")
        audit_log.info(json.dumps(entry, sort_keys=True))

    # The transcript cache is a BENCHMARK reproducibility tool. On the live service it is a
    # standing liability: it writes every extraction's field values and model reasoning --
    # i.e. the client's PII -- to an unencrypted, shared, never-purged directory on disk.
    # A security audit found real receipt contents accumulating there. So the service does
    # NOT persist transcripts unless an operator explicitly opts in (and accepts the
    # retention obligation that comes with it).
    cache = TranscriptCache(enabled=persist_transcripts)
    backend = get_backend(backend_name, cache=cache)

    # API-key auth. Enforced when keys are configured; open (dev) mode otherwise. A
    # document-extraction service reachable without a key is a data-exfiltration endpoint, so
    # the open state is announced with an actual log warning, not just a /health field.
    keys = api_keys or set()
    auth_enabled = bool(keys)
    if not auth_enabled:
        logging.getLogger("ledger.api").warning(
            "AUTH DISABLED: no API keys configured; every /extract and /schemas call is "
            "unauthenticated. Set LEDGER_API_KEYS before exposing this service."
        )

    def require_key(
        request: Request,
        x_api_key: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> str:
        """Authenticate, and return the caller's non-reversible key id ("open" without auth).

        The id, not the key, is what the rate gate and the audit log see."""
        if not auth_enabled:
            return "open"  # dev/open mode -- logged at startup; see /health "auth": "disabled"
        presented = x_api_key.strip() if x_api_key else None
        if presented is None and authorization:
            # Scheme is case-insensitive per RFC 7235 ("Bearer"/"bearer"/...).
            scheme, _, token = authorization.partition(" ")
            if scheme.lower() == "bearer":
                presented = token.strip()
        # Constant-time compare against the configured set; fail closed.
        import hmac

        if not presented or not any(
            hmac.compare_digest(presented, k) for k in keys
        ):
            audit({
                "event": "auth_rejected",
                "correlation_id": getattr(request.state, "correlation_id", None),
                "path": request.url.path,
                "status": 401,
            }, time.monotonic())
            raise HTTPException(401, "missing or invalid API key")
        return key_id(presented)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "backend": backend_name,
            "schemas": len(registry.schemas),
            "auth": "enabled" if auth_enabled else "disabled",
            "transcript_persistence": "on" if persist_transcripts else "off",
            "rate_limiting": "on" if gate.enabled else "off",
        }

    @app.get("/schemas")
    def schemas(_: str = Depends(require_key)) -> list[dict[str, Any]]:
        return registry.describe()

    @app.post("/extract")
    async def extract(
        request: Request,
        file: UploadFile = File(...),
        schema_id: str = Form(...),
        caller: str = Depends(require_key),
    ) -> JSONResponse:
        started = time.monotonic()
        entry: dict[str, Any] = {
            "event": "extract",
            "correlation_id": getattr(request.state, "correlation_id", None),
            "key_id": caller,
            # Only a KNOWN schema id is logged: an unknown one is caller-chosen text.
            "schema_id": schema_id if schema_id in registry.schemas else None,
            "doc_hash": None,
            "status": 500,
        }
        refused = gate.acquire(caller)
        if refused is not None:
            reason, retry_after = refused
            entry["status"], entry["refused"] = 429, reason
            audit(entry, started)
            raise HTTPException(
                429,
                "too many requests: per-key concurrency limit reached"
                if reason == "concurrency"
                else "too many requests: per-key rate limit reached",
                headers={"Retry-After": str(retry_after)},
            )
        try:
            response = await _extract(file, schema_id, entry)
            entry["status"] = response.status_code
            return response
        except HTTPException as exc:
            entry["status"] = exc.status_code
            raise
        finally:
            gate.release(caller)
            audit(entry, started)

    async def _extract(
        file: UploadFile, schema_id: str, entry: dict[str, Any]
    ) -> JSONResponse:
        schema = registry.schemas.get(schema_id)
        if schema is None:
            raise HTTPException(404, f"unknown schema {schema_id!r}")

        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in ALLOWED_SUFFIXES:
            raise HTTPException(
                415, f"unsupported file type {suffix!r}; expected one of "
                     f"{sorted(ALLOWED_SUFFIXES)}"
            )

        # Read in chunks and stop at the limit. `await file.read()` buffered the entire body
        # first and checked the size afterwards, so MAX_UPLOAD_BYTES could not prevent the
        # allocation it names -- a caller could force an arbitrarily large read and only then
        # be told it was too big.
        chunks: list[bytes] = []
        total = 0
        while chunk := await file.read(UPLOAD_CHUNK_BYTES):
            total += len(chunk)
            if total > MAX_UPLOAD_BYTES:
                raise HTTPException(413, f"file exceeds {MAX_UPLOAD_BYTES} bytes")
            chunks.append(chunk)
        payload = b"".join(chunks)
        if not payload:
            raise HTTPException(400, "empty upload")
        # Same hash the engine records in `audit.doc_hash`; computed here so a document that
        # is refused during ingestion is still identifiable in the audit log.
        entry["doc_hash"] = hashlib.sha256(payload).hexdigest()
        entry["bytes"] = len(payload)

        def read(path: str, doc_id: str) -> DocumentResult:
            # Ingest first: which certificate set reads the document depends on its pages,
            # decided by the same evidence test the engine applies (`evidence_gap`).
            with Ingestor() as ing:
                ingested = ing.ingest(path)
                chosen = registry.certificate_set(schema_id, ingested)
                engine = LedgerEngine(
                    schema, backend,
                    certificate=chosen.certificates.get(schema_id),
                    table_certificate=chosen.table_certificates.get(schema_id),
                    confidence_model=chosen.models.get(schema_id),
                    hunter_model=hunter_model,
                    mapper_model=mapper_model,
                )
                return engine.process_ingested(ingested, doc_id=doc_id)

        # Written to a temp file rather than held in memory: ingestion renders pages via
        # poppler, which needs a real path. Deleted immediately afterwards. With transcript
        # persistence off (the default), no client document AND no extracted value is written
        # to disk beyond the request -- the raw bytes here and the page renders inside the
        # Ingestor are the only on-disk copies, and both are context-managed away.
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=True) as tmp:
            tmp.write(payload)
            tmp.flush()
            # OFF the event loop. `engine.process` is fully synchronous -- subprocess
            # rasterisation, OCR, a model call measured at ~25s per document -- and running
            # it in an `async def` blocked the whole service for its full duration. /health
            # sent 0.2s into a request did not answer until the request finished. Effective
            # concurrency was one.
            try:
                result = await run_in_threadpool(
                    read, tmp.name, file.filename or "upload"
                )
            except DocumentRejected as exc:
                # `.detail` names the limit that was hit and never a path; the exception
                # message itself may name the file and stays server-side.
                raise HTTPException(413, exc.detail) from exc

        accepted = {
            f.name: f.value for f in result.fields if f.decision is Decision.AUTO_ACCEPT
        }
        needs_review = [
            {
                "field": f.name,
                "value": f.value,
                "confidence": round(f.confidence, 4),
                "reasons": f.reasons,
                "page": f.anchor.page_number,
                "evidence": f.anchor.match_kind,
            }
            for f in result.fields if f.decision is not Decision.AUTO_ACCEPT
        ]

        # Line items USED to be covered by no certificate at all: every cell in a table
        # shared one per-document confidence, which is not a calibratable score. Returning
        # them as a peer of `accepted` let a caller lift wholly hallucinated rows straight
        # out of the response -- an audit produced two GHOST PRODUCT rows with
        # `anchored_rows: 0`, meaning the engine itself had established that not one row key
        # appeared anywhere on the page, and shipped them anyway with no confidence,
        # decision or warning.
        #
        # Per-row confidence and a separate line-item certificate (D-23) make some rows
        # genuinely certifiable. The safety barrier is kept exactly as it was: a row reaches
        # `accepted` ONLY by clearing a real threshold from a real certificate, everything
        # else stays behind `uncertified`, and no row is ever in both. A caller who reads
        # only `accepted` still cannot obtain a row the engine did not stand behind.
        accepted_tables: dict[str, Any] = {}
        uncertified_tables: dict[str, Any] = {}
        for name, payload in result.tables.items():
            rows = payload.get("rows") or []
            decisions = payload.get("row_decision") or []
            confidences = payload.get("row_confidence") or []
            cert_id = payload.get("certificate_id")

            keep: list[dict[str, Any]] = []
            review: list[dict[str, Any]] = []
            for i, row in enumerate(rows):
                decision = decisions[i] if i < len(decisions) else "review"
                confidence = confidences[i] if i < len(confidences) else 0.0
                entry = {"row": row, "confidence": confidence,
                         "row_index": i}
                if decision == "auto_accept":
                    keep.append(entry)
                else:
                    evidence = (payload.get("row_evidence") or [{}] * len(rows))[i]
                    review.append(entry | {
                        "why": (
                            "the row key was not found anywhere on the page"
                            if not evidence.get("key_anchored")
                            else "row confidence is below the line-item certificate threshold"
                        ),
                    })

            if keep:
                accepted_tables[name] = {
                    "certified": True,
                    "certificate_id": cert_id,
                    "rows": keep,
                }
            if review or not keep:
                uncertified_tables[name] = {
                    k: v for k, v in payload.items() if k != "rows"
                } | {
                    "certified": False,
                    "rows": review,
                    "why_uncertified": (
                        "no line-item certificate covers this schema, so no row can "
                        "auto-accept"
                        if cert_id is None
                        else f"{len(review)} of {len(rows)} rows fall below the line-item "
                             f"certificate threshold"
                    ),
                    "rows_located_on_page": payload.get("anchored_rows"),
                }

        entry.update({
            "certified": result.calibrated,
            "straight_through": result.straight_through,
            "accepted": len(accepted),
            "needs_review": len(needs_review),
            "accepted_rows": sum(len(t["rows"]) for t in accepted_tables.values()),
            "uncertified_rows": sum(len(t["rows"]) for t in uncertified_tables.values()),
            "certificate_id": result.certificate_id,
        })
        return JSONResponse({
            # Top level, so a caller cannot miss it.
            "certified": result.calibrated,
            "straight_through": result.straight_through,
            # Two separate objects on purpose: an integrator must not be able to read a
            # declined value out of the same dict as an accepted one.
            "accepted": accepted,
            "accepted_tables": accepted_tables,
            "needs_review": needs_review,
            "uncertified": {"tables": uncertified_tables},
            "provenance": {
                f.name: f.anchor.as_dict() for f in result.fields
            },
            "audit": {
                "doc_hash": result.doc_hash,
                "schema_id": result.schema_id,
                "schema_version": result.schema_version,
                "certificate_id": result.certificate_id,
                "threshold": result.threshold,
                "model": result.model,
                # The configuration the certificate was checked against, and per call the
                # model requested and the model the backend reported serving it.
                "configuration": result.configuration,
                "models": result.models,
                "normalisation_spec_hash": result.normalisation_spec_hash,
                "sampling_control": result.sampling_control,
            },
            "cost_usd": result.cost_usd,
            "warnings": result.warnings,
        })

    return app


def create_app() -> FastAPI:
    """Entry point for `uvicorn ledger.api:create_app --factory`."""
    import os

    # Comma-separated keys, e.g. LEDGER_API_KEYS="k1,k2". Empty => open dev mode.
    raw_keys = os.environ.get("LEDGER_API_KEYS", "")
    api_keys = {k.strip() for k in raw_keys.split(",") if k.strip()} or None
    # Opt-in only, and never on the personal-subscription backend. Persisting transcripts
    # writes client PII to disk; an operator who turns it on owns the retention/encryption.
    persist = os.environ.get("LEDGER_PERSIST_TRANSCRIPTS", "").lower() in {"1", "true", "yes"}
    backend_name = os.environ.get("LEDGER_BACKEND", "claude_cli")

    # Fail closed on the one combination that must never reach production: authenticated
    # (i.e. real-client) traffic processed through a PERSONAL Claude subscription.
    # The claude_cli backend has "zero cost" precisely because it is one human's subscription
    # -- not a resale license, no BAA, no tenant separation, personal rate limits. It is the
    # dev/demo default only. A deployment that has configured API keys has declared itself a
    # real service and must run on anthropic_sdk (Ledger's own key, or the client's).
    if api_keys and backend_name == "claude_cli":
        raise RuntimeError(
            "refusing to start: LEDGER_API_KEYS is set (production posture) but "
            "LEDGER_BACKEND is 'claude_cli', a personal Claude subscription. Set "
            "LEDGER_BACKEND=anthropic_sdk with a real API key before serving client traffic."
        )
    # Symmetric fail-closed: a real paid backend serving with NO auth is the dangerous
    # production posture (open door to a metered service). Refuse it unless the operator
    # explicitly opts into an open deployment. The personal-subscription backend stays the
    # convenient no-key dev default (the guard above already stops it serving keyed traffic).
    allow_open = os.environ.get("LEDGER_ALLOW_OPEN", "").lower() in {"1", "true", "yes"}
    if not api_keys and backend_name != "claude_cli" and not allow_open:
        raise RuntimeError(
            "refusing to start: LEDGER_BACKEND is a real paid backend but no LEDGER_API_KEYS "
            "are set -- an unauthenticated, billable extraction endpoint. Configure "
            "LEDGER_API_KEYS, or set LEDGER_ALLOW_OPEN=1 to deliberately run it open."
        )

    # Admission limits. Fail-fast on a malformed value rather than fall back to a default the
    # operator did not choose; `0` is the explicit way to switch a limit off.
    def env_int(name: str, default: int) -> int:
        raw = os.environ.get(name, "").strip()
        if not raw:
            return default
        try:
            value = int(raw)
        except ValueError:
            raise RuntimeError(f"refusing to start: {name}={raw!r} is not an integer") from None
        if value < 0:
            raise RuntimeError(f"refusing to start: {name} must be >= 0 (0 disables it)")
        return value

    # The audit trail must reach stdout even when nobody configured Python logging: uvicorn
    # sets up its own loggers only, and an INFO line on an unconfigured logger is dropped.
    # An operator who has configured the root logger keeps their sink and gets no duplicate.
    audit_log = logging.getLogger("ledger.audit")
    audit_log.setLevel(logging.INFO)
    if not audit_log.handlers and not logging.getLogger().handlers:
        import sys

        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        audit_log.addHandler(handler)

    return build_app(
        SchemaRegistry(
            os.environ.get("LEDGER_CONFIG_DIR", "configs"),
            os.environ.get("LEDGER_CERT_DIR"),
        ),
        backend_name=backend_name,
        hunter_model=os.environ.get("LEDGER_HUNTER_MODEL", "claude-sonnet-5"),
        mapper_model=os.environ.get("LEDGER_MAPPER_MODEL", "claude-haiku-4-5"),
        api_keys=api_keys,
        persist_transcripts=persist,
        max_concurrency=env_int("LEDGER_MAX_CONCURRENCY", DEFAULT_MAX_CONCURRENCY),
        rate_per_minute=env_int("LEDGER_RATE_PER_MINUTE", DEFAULT_RATE_PER_MINUTE),
    )
