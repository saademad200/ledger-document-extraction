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
    from fastapi import FastAPI, File, Form, HTTPException, UploadFile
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
            model_path = self.certificate_dir / f"{schema.id}.model.json"
            if model_path.exists():
                with contextlib.suppress(Exception):
                    self.models[schema.id] = ConfidenceModel.load(model_path)

    def describe(self) -> list[dict[str, Any]]:
        out = []
        for sid, schema in sorted(self.schemas.items()):
            cert = self.certificates.get(sid)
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
                } if cert else None,
            })
        return out


def build_app(
    registry: SchemaRegistry,
    *,
    backend_name: str = "claude_cli",
    hunter_model: str = "claude-sonnet-5",
    mapper_model: str = "claude-haiku-4-5",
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
    backend = get_backend(backend_name, cache=TranscriptCache())

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "backend": backend_name, "schemas": len(registry.schemas)}

    @app.get("/schemas")
    def schemas() -> list[dict[str, Any]]:
        return registry.describe()

    @app.post("/extract")
    async def extract(
        file: UploadFile = File(...),
        schema_id: str = Form(...),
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
            confidence_model=registry.models.get(schema_id),
            hunter_model=hunter_model,
            mapper_model=mapper_model,
        )

        # Written to a temp file rather than held in memory: ingestion renders pages via
        # poppler, which needs a real path. Deleted immediately afterwards -- the service is
        # stateless and keeps no client document on disk beyond the request.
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

        # Line items are NOT covered by any certificate: every cell in a table shares one
        # per-document confidence, which is not a calibratable score. Returning them as a
        # peer of `accepted` let a caller lift wholly hallucinated rows straight out of the
        # response -- an audit produced two GHOST PRODUCT rows with `anchored_rows: 0`,
        # meaning the engine itself had established that not one row key appeared anywhere
        # on the page, and shipped them anyway with no confidence, decision or warning.
        # They now sit under `uncertified`, carrying that status in the payload itself.
        uncertified_tables = {
            name: {
                **payload,
                "certified": False,
                "why_uncertified": (
                    "every cell in a table shares one per-document confidence, which cannot "
                    "be calibrated into a per-cell error bound"
                ),
                "rows_located_on_page": payload.get("anchored_rows"),
            }
            for name, payload in result.tables.items()
        }

        return JSONResponse({
            # Top level, so a caller cannot miss it.
            "certified": result.calibrated,
            "straight_through": result.straight_through,
            # Two separate objects on purpose: an integrator must not be able to read a
            # declined value out of the same dict as an accepted one.
            "accepted": accepted,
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

    return build_app(
        SchemaRegistry(
            os.environ.get("LEDGER_CONFIG_DIR", "configs"),
            os.environ.get("LEDGER_CERT_DIR"),
        ),
        backend_name=os.environ.get("LEDGER_BACKEND", "claude_cli"),
        hunter_model=os.environ.get("LEDGER_HUNTER_MODEL", "claude-sonnet-5"),
        mapper_model=os.environ.get("LEDGER_MAPPER_MODEL", "claude-haiku-4-5"),
    )
