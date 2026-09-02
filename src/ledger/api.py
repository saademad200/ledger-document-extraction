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
import logging
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ledger.backends import TranscriptCache, get_backend
from ledger.calibrate import CalibrationCertificate
from ledger.confidence import ConfidenceModel
from ledger.engine import Decision, LedgerEngine
from ledger.ingest import TooManyPages
from ledger.schema import DocumentSchema, load_schema

# Imported at MODULE level, not inside build_app. This file uses
# `from __future__ import annotations`, so route annotations are strings that FastAPI
# resolves against the module globals -- a function-local import leaves `UploadFile` as an
# unresolvable ForwardRef and every route fails at request time, not at import time.
try:
    from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import JSONResponse

    FASTAPI_AVAILABLE = True
except ImportError:  # pragma: no cover - depends on the environment
    FASTAPI_AVAILABLE = False

if TYPE_CHECKING:  # pragma: no cover - typing only
    from fastapi import FastAPI

__all__ = ["build_app", "create_app"]

MAX_UPLOAD_BYTES = 32 * 1024 * 1024  # matches the vision request limit
UPLOAD_CHUNK_BYTES = 1 << 20
ALLOWED_SUFFIXES = frozenset({".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif",
                              ".tiff", ".bmp"})


class SchemaRegistry:
    """Schemas and their certificates, loaded once at startup.

    A schema without a certificate is served, and serves `UNCALIBRATED`. Refusing to load it
    would push callers towards running the engine outside the service to get an answer, which
    is worse than serving an honest one.
    """

    def __init__(self, config_dir: str | Path, certificate_dir: str | Path | None = None):
        self.config_dir = Path(config_dir)
        self.certificate_dir = Path(certificate_dir) if certificate_dir else None
        self.schemas: dict[str, DocumentSchema] = {}
        self.certificates: dict[str, CalibrationCertificate] = {}
        # Line-item certificates live in a separate file per schema (`<id>.line_items.json`)
        # and are loaded independently. A schema may have one, the other, both or neither:
        # scalars and table cells are calibrated against separate populations, so certifying
        # one says nothing about the other and the loader must not couple them.
        self.table_certificates: dict[str, CalibrationCertificate] = {}
        self.models: dict[str, ConfidenceModel] = {}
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
            cert_path = self.certificate_dir / f"{schema.id}.json"
            if cert_path.exists():
                # A corrupt certificate must leave the schema UNCALIBRATED, not crash
                # startup: serving honestly is better than not serving.
                with contextlib.suppress(Exception):
                    self.certificates[schema.id] = CalibrationCertificate.load(cert_path)
            table_cert_path = self.certificate_dir / f"{schema.id}.line_items.json"
            if table_cert_path.exists():
                with contextlib.suppress(Exception):
                    self.table_certificates[schema.id] = CalibrationCertificate.load(
                        table_cert_path
                    )
            model_path = self.certificate_dir / f"{schema.id}.model.json"
            if model_path.exists():
                with contextlib.suppress(Exception):
                    self.models[schema.id] = ConfidenceModel.load(model_path)
            if schema.id in self.certificates and schema.id not in self.models:
                # The engine would refuse it anyway (hash check); dropping it here makes
                # /schemas advertise the truth -- UNCALIBRATED -- instead of a certificate
                # the service cannot honour.
                logging.getLogger(__name__).warning(
                    "certificate for %s has no %s beside it; the schema is served "
                    "UNCALIBRATED. Re-run the benchmark with --publish-certs.",
                    schema.id, model_path.name,
                )
                del self.certificates[schema.id]

    def describe(self) -> list[dict[str, Any]]:
        out = []
        for sid, schema in sorted(self.schemas.items()):
            cert = self.certificates.get(sid)
            tcert = self.table_certificates.get(sid)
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
                    "scope": cert.scope,
                } if cert else None,
                # Advertised separately so a caller can see that a schema's scalar fields are
                # certified while its line items are not -- the common case, and one that a
                # single `certified` boolean would misrepresent.
                "line_items_certified": tcert is not None,
                "line_item_certificate": {
                    "id": tcert.certificate_id, "tier": tcert.tier, "alpha": tcert.alpha,
                    "delta": tcert.delta, "coverage": tcert.coverage,
                    "scope": tcert.scope,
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
) -> FastAPI:
    if not FASTAPI_AVAILABLE:
        raise ImportError(
            "the HTTP service needs FastAPI: pip install 'ledger-extract[api]'. "
            "The engine, CLI and benchmark all run without it."
        )

    app = FastAPI(
        title="Ledger",
        summary="Document extraction with certified selective acceptance",
        version="0.1.0",
    )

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
        x_api_key: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> None:
        if not auth_enabled:
            return  # dev/open mode -- logged at startup; see /health "auth": "disabled"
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
            raise HTTPException(401, "missing or invalid API key")

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "backend": backend_name,
            "schemas": len(registry.schemas),
            "auth": "enabled" if auth_enabled else "disabled",
            "transcript_persistence": "on" if persist_transcripts else "off",
        }

    # KNOWN GAP (named on purpose): there is no per-key rate limit or concurrency cap beyond
    # the ASGI threadpool. Each /extract is a ~25s synchronous, billable model call, so a
    # keyed-but-abusive tenant can still exhaust the pool and run up cost. Acceptable while the
    # only key-holders are trusted pilot partners; add a per-key concurrency/quota gate before
    # an untrusted prospect gets a key (see docs/ELEVATION_PLAN.md §1 backend, and D-nn).
    @app.get("/schemas")
    def schemas(_: None = Depends(require_key)) -> list[dict[str, Any]]:
        return registry.describe()

    @app.post("/extract")
    async def extract(
        file: UploadFile = File(...),
        schema_id: str = Form(...),
        _: None = Depends(require_key),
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

        engine = LedgerEngine(
            schema, backend,
            certificate=registry.certificates.get(schema_id),
            table_certificate=registry.table_certificates.get(schema_id),
            confidence_model=registry.models.get(schema_id),
            hunter_model=hunter_model,
            mapper_model=mapper_model,
        )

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
                    engine.process, tmp.name, doc_id=file.filename or "upload"
                )
            except TooManyPages as exc:
                raise HTTPException(413, str(exc)) from exc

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
    # (i.e. real-client) traffic processed through the owner's PERSONAL Claude subscription.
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
    )
