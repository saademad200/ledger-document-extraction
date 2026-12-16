"""Tests for the HTTP service.

The response *shape* is the thing under test. An extraction API that returns one flat record
with a confidence column beside each value will, on the first deadline, be consumed with
`record["total_amount"]` and the confidence ignored — which silently reintroduces the exact
failure the engine spends its whole design preventing. Accepted and reviewed values therefore
live in separate objects, and these tests hold that line.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, ClassVar

import pytest
from tests.conftest import TRUTH, FakeBackend
from tests.test_engine import make_certificate, publish_test_certificate

from ledger.schema import DocumentSchema

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture
def config_dir(tmp_path: Path, invoice_schema: DocumentSchema) -> Path:
    d = tmp_path / "configs"
    d.mkdir()
    (d / "invoice.json").write_text(invoice_schema.model_dump_json(), encoding="utf-8")
    return d


def make_client(
    config_dir: Path, cert_dir: Path | None, responses: list[Any] | None = None
) -> TestClient:
    from ledger.api import SchemaRegistry, build_app

    registry = SchemaRegistry(config_dir, cert_dir)
    backend = FakeBackend(responses or [dict(TRUTH)])

    from ledger import api as api_module

    original = api_module.get_backend if hasattr(api_module, "get_backend") else None
    del original

    app = build_app(registry)
    # Swap the real backend for the scripted one on the already-built app.
    for route in app.routes:
        if getattr(route, "path", "") == "/extract":
            break
    app.state.test_backend = backend
    return TestClient(app)


class TestRegistry:
    def test_loads_schemas(self, config_dir: Path) -> None:
        from ledger.api import SchemaRegistry

        registry = SchemaRegistry(config_dir)
        assert "invoice.v1" in registry.schemas

    def test_a_schema_without_a_certificate_still_loads(self, config_dir: Path) -> None:
        """Refusing to serve it would push callers to run the engine outside the service."""
        from ledger.api import SchemaRegistry

        registry = SchemaRegistry(config_dir)
        described = registry.describe()[0]
        assert described["certified"] is False
        assert described["certificate"] is None

    def test_a_certificate_is_picked_up(self, config_dir: Path, tmp_path: Path) -> None:
        from ledger.api import SchemaRegistry

        certs = tmp_path / "certs"
        certs.mkdir()
        publish_test_certificate(certs, 0.5)
        registry = SchemaRegistry(config_dir, certs)
        described = registry.describe()[0]
        assert described["certified"] is True
        # /schemas says which configuration the guarantee is for, not just that one exists.
        assert described["certificate"]["configuration"]["hunter_model"] == "claude-sonnet-5"

    def test_a_certificate_from_before_configuration_binding_is_not_advertised(
        self, config_dir: Path, tmp_path: Path
    ) -> None:
        """The engine refuses it on every request, so /schemas must not advertise it."""
        import json

        from ledger.api import SchemaRegistry

        certs = tmp_path / "certs"
        certs.mkdir()
        publish_test_certificate(certs, 0.5)
        path = certs / "invoice.v1.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["binding"], data["reported_models"]
        path.write_text(json.dumps(data), encoding="utf-8")
        registry = SchemaRegistry(config_dir, certs)
        assert registry.describe()[0]["certified"] is False

    def test_a_certificate_from_before_context_isolation_is_not_advertised(
        self, config_dir: Path, tmp_path: Path
    ) -> None:
        """Calibrated before Ledger isolated its CLI calls (D-38): refused by the engine on
        every request, so /schemas must not advertise it either."""
        import json

        from ledger.api import SchemaRegistry

        certs = tmp_path / "certs"
        certs.mkdir()
        publish_test_certificate(certs, 0.5)
        assert SchemaRegistry(config_dir, certs).describe()[0]["certified"] is True  # control
        path = certs / "invoice.v1.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["binding"]["context_isolation"]
        path.write_text(json.dumps(data), encoding="utf-8")
        assert SchemaRegistry(config_dir, certs).describe()[0]["certified"] is False

    def test_a_corrupt_certificate_leaves_the_schema_uncalibrated(
        self, config_dir: Path, tmp_path: Path
    ) -> None:
        """Serving honestly beats not serving. Startup must not die on a bad file."""
        from ledger.api import SchemaRegistry

        certs = tmp_path / "certs"
        certs.mkdir()
        (certs / "invoice.v1.json").write_text("{not json", encoding="utf-8")
        registry = SchemaRegistry(config_dir, certs)
        assert registry.describe()[0]["certified"] is False

    def test_a_malformed_schema_does_not_block_the_others(
        self, config_dir: Path, invoice_schema: DocumentSchema
    ) -> None:
        (config_dir / "broken.json").write_text("{oops", encoding="utf-8")
        from ledger.api import SchemaRegistry

        assert "invoice.v1" in SchemaRegistry(config_dir).schemas


class TestEndpoints:
    def test_health(self, config_dir: Path) -> None:
        client = make_client(config_dir, None)
        body = client.get("/health").json()
        assert body["status"] == "ok"
        assert body["schemas"] == 1

    def test_schemas_lists_required_fields(self, config_dir: Path) -> None:
        client = make_client(config_dir, None)
        body = client.get("/schemas").json()
        assert body[0]["required_fields"]

    def test_unknown_schema_is_404(self, config_dir: Path, invoice_pdf: Path) -> None:
        client = make_client(config_dir, None)
        r = client.post(
            "/extract",
            files={"file": ("i.pdf", invoice_pdf.read_bytes(), "application/pdf")},
            data={"schema_id": "nope.v1"},
        )
        assert r.status_code == 404

    def test_unsupported_file_type_is_415(self, config_dir: Path) -> None:
        client = make_client(config_dir, None)
        r = client.post(
            "/extract",
            files={"file": ("notes.txt", b"hello", "text/plain")},
            data={"schema_id": "invoice.v1"},
        )
        assert r.status_code == 415

    def test_empty_upload_is_400(self, config_dir: Path) -> None:
        client = make_client(config_dir, None)
        r = client.post(
            "/extract",
            files={"file": ("i.pdf", b"", "application/pdf")},
            data={"schema_id": "invoice.v1"},
        )
        assert r.status_code == 400


class TestResponseShape:
    """These are the load-bearing tests in this file."""

    def _extract(self, config_dir: Path, cert_dir: Path | None, invoice_pdf: Path) -> dict:
        from ledger.api import SchemaRegistry, build_app

        registry = SchemaRegistry(config_dir, cert_dir)
        app = build_app(registry, backend_name="claude_cli")
        client = TestClient(app)
        return client.post(
            "/extract",
            files={"file": ("i.pdf", invoice_pdf.read_bytes(), "application/pdf")},
            data={"schema_id": "invoice.v1"},
        ).json()

    def test_accepted_and_review_are_separate_objects(
        self, config_dir: Path, tmp_path: Path, invoice_pdf: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        """The whole point of the shape: an integrator cannot read a declined value out of
        the same dict as an accepted one."""
        import ledger.api as api_module

        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        certs = tmp_path / "certs"
        certs.mkdir()
        publish_test_certificate(certs, 0.3)

        body = self._extract(config_dir, certs, invoice_pdf)
        assert isinstance(body["accepted"], dict)
        assert isinstance(body["needs_review"], list)
        assert set(body["accepted"]) & {r["field"] for r in body["needs_review"]} == set()

    def test_uncalibrated_returns_200_with_everything_in_review(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        """A 200 because extraction succeeded; `certified: false` at the top level because a
        caller must not be able to miss it."""
        import ledger.api as api_module

        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        body = self._extract(config_dir, None, invoice_pdf)
        assert body["certified"] is False
        assert body["accepted"] == {}
        assert body["needs_review"]

    def test_every_response_carries_an_audit_block(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        import ledger.api as api_module

        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        audit = self._extract(config_dir, None, invoice_pdf)["audit"]
        for key in ("doc_hash", "schema_version", "normalisation_spec_hash",
                    "sampling_control"):
            assert audit[key] is not None

    def test_provenance_is_returned_for_every_field(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        import ledger.api as api_module

        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        body = self._extract(config_dir, None, invoice_pdf)
        assert body["provenance"]
        assert all("match_kind" in p for p in body["provenance"].values())

    def test_reviewed_fields_explain_themselves(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        """A flagged field with no reason is a reviewer's whole afternoon."""
        import ledger.api as api_module

        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        body = self._extract(config_dir, None, invoice_pdf)
        assert all(r["reasons"] for r in body["needs_review"])

    def test_response_is_json_serialisable(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        import ledger.api as api_module

        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        json.dumps(self._extract(config_dir, None, invoice_pdf))


class TestAuthAndPrivacy:
    """Two Critical pre-launch fixes: the service must not be an unauthenticated document
    endpoint, and it must not silently persist extracted PII to disk. See
    SECURITY.md."""

    def _client(self, config_dir: Path, monkeypatch, **kw) -> TestClient:  # type: ignore[no-untyped-def]
        import ledger.api as api_module
        from ledger.api import SchemaRegistry, build_app
        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        return TestClient(build_app(SchemaRegistry(config_dir, None), **kw))

    def test_open_mode_is_allowed_but_announced(self, config_dir: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        """No keys configured => dev/open mode, but /health says so rather than hiding it."""
        c = self._client(config_dir, monkeypatch)
        health = c.get("/health").json()
        assert health["auth"] == "disabled"
        assert health["transcript_persistence"] == "off"
        assert c.get("/schemas").status_code == 200  # open mode: reachable

    def test_configured_keys_are_enforced_on_schemas_and_extract(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        c = self._client(config_dir, monkeypatch, api_keys={"secret-key"})
        assert c.get("/health").json()["auth"] == "enabled"
        # No key => 401 on both protected routes.
        assert c.get("/schemas").status_code == 401
        r = c.post("/extract",
                   files={"file": ("i.pdf", invoice_pdf.read_bytes(), "application/pdf")},
                   data={"schema_id": "invoice.v1"})
        assert r.status_code == 401
        # Wrong key => 401.
        assert c.get("/schemas", headers={"X-API-Key": "nope"}).status_code == 401
        # Correct key (both header styles) => allowed.
        assert c.get("/schemas", headers={"X-API-Key": "secret-key"}).status_code == 200
        assert c.get("/schemas",
                     headers={"Authorization": "Bearer secret-key"}).status_code == 200

    def test_health_is_public_even_when_auth_is_on(self, config_dir: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        c = self._client(config_dir, monkeypatch, api_keys={"k"})
        assert c.get("/health").status_code == 200

    def test_service_does_not_persist_transcripts_by_default(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch, tmp_path
    ) -> None:  # type: ignore[no-untyped-def]
        """The PII-at-rest fix: the default backend cache must be disabled on the service so
        extracted field values are never written to .ledger_cache."""
        import ledger.api as api_module
        captured = {}

        def _spy_backend(*a, **k):  # type: ignore[no-untyped-def]
            captured["cache_enabled"] = k["cache"].enabled
            return FakeBackend([dict(TRUTH)])

        monkeypatch.setattr(api_module, "get_backend", _spy_backend)
        from ledger.api import SchemaRegistry, build_app
        build_app(SchemaRegistry(config_dir, None))
        assert captured["cache_enabled"] is False, "service must not persist PII by default"

    def test_persistence_is_opt_in(self, config_dir: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        import ledger.api as api_module
        captured = {}
        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: (captured.update(enabled=k["cache"].enabled)
                                             or FakeBackend([dict(TRUTH)])))
        from ledger.api import SchemaRegistry, build_app
        build_app(SchemaRegistry(config_dir, None), persist_transcripts=True)
        assert captured["enabled"] is True


class TestProductionBackendGuard:
    """create_app must refuse the one combination that must never serve real clients:
    configured API keys (a production posture) on the personal-subscription backend."""

    def test_keys_plus_claude_cli_refuses_to_start(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        import ledger.api as api_module
        monkeypatch.setenv("LEDGER_API_KEYS", "real-key")
        monkeypatch.setenv("LEDGER_BACKEND", "claude_cli")
        monkeypatch.setenv("LEDGER_CONFIG_DIR", "configs")
        monkeypatch.delenv("LEDGER_CERT_DIR", raising=False)
        import pytest
        with pytest.raises(RuntimeError, match="personal Claude subscription"):
            api_module.create_app()

    def test_keys_plus_sdk_backend_is_allowed(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        from tests.conftest import TRUTH, FakeBackend

        import ledger.api as api_module
        monkeypatch.setenv("LEDGER_API_KEYS", "real-key")
        monkeypatch.setenv("LEDGER_BACKEND", "anthropic_sdk")
        monkeypatch.setenv("LEDGER_CONFIG_DIR", "configs")
        monkeypatch.delenv("LEDGER_CERT_DIR", raising=False)
        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        app = api_module.create_app()  # must not raise
        assert app is not None

    def test_open_mode_still_allows_claude_cli_for_dev(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        from tests.conftest import TRUTH, FakeBackend

        import ledger.api as api_module
        monkeypatch.delenv("LEDGER_API_KEYS", raising=False)
        monkeypatch.setenv("LEDGER_BACKEND", "claude_cli")
        monkeypatch.setenv("LEDGER_CONFIG_DIR", "configs")
        monkeypatch.delenv("LEDGER_CERT_DIR", raising=False)
        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        assert api_module.create_app() is not None


class TestAuthHardening:
    """Fixes from the adversarial review of the new auth code (F3, F4)."""

    def _client(self, config_dir, monkeypatch, **kw):  # type: ignore[no-untyped-def]
        import ledger.api as api_module
        from ledger.api import SchemaRegistry, build_app
        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        return TestClient(build_app(SchemaRegistry(config_dir, None), **kw))

    def test_bearer_scheme_is_case_insensitive(self, config_dir, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        c = self._client(config_dir, monkeypatch, api_keys={"k"})
        assert c.get("/schemas", headers={"Authorization": "bearer k"}).status_code == 200
        assert c.get("/schemas", headers={"Authorization": "BEARER k"}).status_code == 200

    def test_x_api_key_is_stripped_like_bearer(self, config_dir, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        c = self._client(config_dir, monkeypatch, api_keys={"k"})
        assert c.get("/schemas", headers={"X-API-Key": " k "}).status_code == 200

    def test_open_mode_logs_a_warning(self, config_dir, monkeypatch, caplog) -> None:  # type: ignore[no-untyped-def]
        import logging
        with caplog.at_level(logging.WARNING, logger="ledger.api"):
            self._client(config_dir, monkeypatch)  # no keys
        assert any("AUTH DISABLED" in r.message for r in caplog.records)

    def test_sdk_backend_without_keys_refuses_to_start(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        import pytest

        import ledger.api as api_module
        monkeypatch.delenv("LEDGER_API_KEYS", raising=False)
        monkeypatch.delenv("LEDGER_ALLOW_OPEN", raising=False)
        monkeypatch.setenv("LEDGER_BACKEND", "anthropic_sdk")
        monkeypatch.setenv("LEDGER_CONFIG_DIR", "configs")
        monkeypatch.delenv("LEDGER_CERT_DIR", raising=False)
        with pytest.raises(RuntimeError, match="unauthenticated, billable"):
            api_module.create_app()

    def test_explicit_allow_open_permits_sdk_without_keys(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        import ledger.api as api_module
        monkeypatch.delenv("LEDGER_API_KEYS", raising=False)
        monkeypatch.setenv("LEDGER_ALLOW_OPEN", "1")
        monkeypatch.setenv("LEDGER_BACKEND", "anthropic_sdk")
        monkeypatch.setenv("LEDGER_CONFIG_DIR", "configs")
        monkeypatch.delenv("LEDGER_CERT_DIR", raising=False)
        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        assert api_module.create_app() is not None


class TestCertificateNeedsItsModel:
    def test_a_certificate_without_its_model_is_served_uncalibrated(
        self, config_dir: Path, tmp_path: Path
    ) -> None:
        """A threshold is a statement about one model's scores. Without <id>.model.json
        beside it the service cannot honour the certificate, so it must not advertise it."""
        certs = tmp_path / "certs"
        certs.mkdir()
        from ledger.api import SchemaRegistry

        make_certificate(0.5).save(certs / "invoice.v1.json")  # no model.json
        registry = SchemaRegistry(config_dir, certs)
        assert "invoice.v1" not in registry.certificates
        assert registry.describe()[0]["certified"] is False

    def test_a_certificate_with_its_model_is_served(
        self, config_dir: Path, tmp_path: Path
    ) -> None:
        certs = tmp_path / "certs"
        certs.mkdir()
        from ledger.api import SchemaRegistry

        publish_test_certificate(certs, 0.5)
        registry = SchemaRegistry(config_dir, certs)
        assert "invoice.v1" in registry.certificates
        assert "invoice.v1" in registry.models


# ---------------------------------------------------------------------------------------
# API hardening: headers, generic errors, admission control, audit log.
# See SECURITY.md.
# ---------------------------------------------------------------------------------------


def _pdf_upload(invoice_pdf: Path) -> dict[str, Any]:
    return {"files": {"file": ("i.pdf", invoice_pdf.read_bytes(), "application/pdf")},
            "data": {"schema_id": "invoice.v1"}}


def _hardened_client(config_dir: Path, monkeypatch, backend=None, **kw) -> TestClient:  # type: ignore[no-untyped-def]
    import ledger.api as api_module
    from ledger.api import SchemaRegistry, build_app
    monkeypatch.setattr(api_module, "get_backend",
                        lambda *a, **k: backend or FakeBackend([dict(TRUTH)]))
    return TestClient(build_app(SchemaRegistry(config_dir, None), **kw))


class TestSecurityHeaders:
    EXPECTED: ClassVar[dict[str, str]] = {
        "strict-transport-security": "max-age=31536000; includeSubDomains",
        "x-content-type-options": "nosniff",
        "x-frame-options": "DENY",
        "referrer-policy": "no-referrer",
        "cache-control": "no-store",
        "content-security-policy": "default-src 'none'; frame-ancestors 'none'",
    }

    def _assert_hardened(self, response) -> str:  # type: ignore[no-untyped-def]
        import uuid
        for name, value in self.EXPECTED.items():
            assert response.headers.get(name) == value, name
        cid = response.headers["x-correlation-id"]
        assert str(uuid.UUID(cid)) == cid
        return cid

    def test_every_response_carries_the_headers_and_a_correlation_id(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        """Success, auth failure, 404, 422 and 200 alike -- errors are where a header
        middleware bolted onto the happy path usually goes missing."""
        c = _hardened_client(config_dir, monkeypatch, api_keys={"k"})
        seen = set()
        seen.add(self._assert_hardened(c.get("/health")))
        seen.add(self._assert_hardened(c.get("/schemas")))  # 401
        seen.add(self._assert_hardened(c.post("/extract", headers={"X-API-Key": "k"},
                                              files={"file": ("i.pdf", b"x", "application/pdf")},
                                              data={"schema_id": "nope"})))  # 404
        seen.add(self._assert_hardened(c.post("/extract", headers={"X-API-Key": "k"})))  # 422
        ok = c.post("/extract", headers={"X-API-Key": "k"}, **_pdf_upload(invoice_pdf))
        assert ok.status_code == 200
        seen.add(self._assert_hardened(ok))
        assert len(seen) == 5, "correlation ids must be unique per request"

    def test_the_interactive_docs_keep_every_header_but_the_csp(
        self, config_dir: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        r = _hardened_client(config_dir, monkeypatch).get("/docs")
        assert r.status_code == 200
        assert "content-security-policy" not in r.headers
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["x-content-type-options"] == "nosniff"


class TestGenericErrorHandling:
    """Finding 7: subprocess stderr, filenames and internal paths were reaching callers in
    500/413 bodies. Now the caller gets a generic message plus a correlation id, and the
    detail is logged server-side under that id."""

    def test_an_unhandled_backend_error_is_a_generic_500_with_a_correlation_id(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch, caplog
    ) -> None:  # type: ignore[no-untyped-def]
        import logging

        import ledger.api as api_module

        # A backend failure the engine does NOT degrade gracefully (it turns a BackendError
        # into "nothing returned" and routes every field to review, which is right). This
        # is the unhandled kind: it escapes the threadpool with internal detail attached.
        def _explode(self, ingested, *, doc_id=None):  # type: ignore[no-untyped-def]
            raise RuntimeError(
                f"pdftoppm failed on {ingested.path} (rc=1): Traceback /home/ops/.secret/x.py"
            )

        # The service ingests first (to choose the certificate set), then reads.
        monkeypatch.setattr(api_module.LedgerEngine, "process_ingested", _explode)
        c = _hardened_client(config_dir, monkeypatch)
        with caplog.at_level(logging.ERROR, logger="ledger.api"):
            r = c.post("/extract", **_pdf_upload(invoice_pdf))
        assert r.status_code == 500
        body = r.json()
        assert body == {"detail": "internal error", "correlation_id": body["correlation_id"]}
        assert body["correlation_id"] == r.headers["x-correlation-id"]
        assert ".secret" not in r.text and "Traceback" not in r.text
        for name, value in TestSecurityHeaders.EXPECTED.items():
            assert r.headers.get(name) == value, name
        # The detail IS logged, keyed by the id the caller was given.
        logged = [rec for rec in caplog.records if body["correlation_id"] in rec.getMessage()]
        assert logged and ".secret/x.py" in logging.Formatter().format(logged[0])

    def test_a_document_rejection_returns_its_safe_detail_not_its_message(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        import ledger.api as api_module
        from ledger.ingest import PageTooLarge

        def _reject(self, path):  # type: ignore[no-untyped-def]
            raise PageTooLarge(
                f"{path}: page 1 would rasterise to 300 gigapixels",
                detail="a page exceeds the 50,000,000-pixel render limit",
            )

        # Ingestion is where a rejection is raised; the service ingests before it reads.
        monkeypatch.setattr(api_module.Ingestor, "ingest", _reject)
        r = _hardened_client(config_dir, monkeypatch).post("/extract",
                                                           **_pdf_upload(invoice_pdf))
        assert r.status_code == 413
        assert r.json() == {"detail": "a page exceeds the 50,000,000-pixel render limit"}
        assert "/tmp" not in r.text and "gigapixels" not in r.text


class TestKeyGate:
    """The admission gate on its own: token bucket, in-flight cap, per-key isolation,
    and correctness under real thread contention."""

    def test_rate_limit_refills_with_the_clock(self) -> None:
        from ledger.api import KeyGate

        now = [1000.0]
        gate = KeyGate(max_concurrency=0, rate_per_minute=2, clock=lambda: now[0])
        assert gate.acquire("a") is None
        assert gate.acquire("a") is None
        refused = gate.acquire("a")
        assert refused is not None and refused[0] == "rate" and refused[1] >= 1
        now[0] += 30.0  # one token at 2/min
        assert gate.acquire("a") is None
        assert gate.acquire("a") is not None

    def test_keys_are_isolated(self) -> None:
        from ledger.api import KeyGate

        gate = KeyGate(max_concurrency=1, rate_per_minute=1)
        assert gate.acquire("a") is None
        assert gate.acquire("a") is not None
        assert gate.acquire("b") is None

    def test_concurrency_cap_is_released(self) -> None:
        from ledger.api import KeyGate

        gate = KeyGate(max_concurrency=2, rate_per_minute=0)
        assert gate.acquire("a") is None and gate.acquire("a") is None
        assert gate.acquire("a") == ("concurrency", 1)
        gate.release("a")
        assert gate.acquire("a") is None
        assert gate.in_flight("a") == 2

    def test_disabled_gate_admits_everything(self) -> None:
        from ledger.api import KeyGate

        gate = KeyGate(max_concurrency=0, rate_per_minute=0)
        assert gate.enabled is False
        assert all(gate.acquire("a") is None for _ in range(100))

    def test_negative_limits_are_rejected(self) -> None:
        from ledger.api import KeyGate

        with pytest.raises(ValueError):
            KeyGate(max_concurrency=-1)

    def test_exactly_the_cap_is_admitted_under_contention(self) -> None:
        """Fifty threads race for three slots. Without the lock, the check-then-increment
        admits more than three."""
        import threading
        from concurrent.futures import ThreadPoolExecutor

        from ledger.api import KeyGate

        gate = KeyGate(max_concurrency=3, rate_per_minute=0)
        barrier = threading.Barrier(50)

        def attempt() -> bool:
            barrier.wait(5)
            return gate.acquire("k") is None

        with ThreadPoolExecutor(max_workers=50) as pool:
            admitted = sum(pool.map(lambda _: attempt(), range(50)))
        assert admitted == 3
        assert gate.in_flight("k") == 3


class TestAdmissionControl:
    """The gate wired into /extract: 429 with Retry-After, per key, and /health says so."""

    def test_health_reports_rate_limiting(self, config_dir: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        on = _hardened_client(config_dir, monkeypatch)
        assert on.get("/health").json()["rate_limiting"] == "on"
        off = _hardened_client(config_dir, monkeypatch, max_concurrency=0, rate_per_minute=0)
        assert off.get("/health").json()["rate_limiting"] == "off"

    def test_rate_limit_returns_429_per_key(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        c = _hardened_client(config_dir, monkeypatch, api_keys={"k1", "k2"},
                             rate_per_minute=2, max_concurrency=0)
        k1 = {"X-API-Key": "k1"}
        assert c.post("/extract", headers=k1, **_pdf_upload(invoice_pdf)).status_code == 200
        assert c.post("/extract", headers=k1, **_pdf_upload(invoice_pdf)).status_code == 200
        third = c.post("/extract", headers=k1, **_pdf_upload(invoice_pdf))
        assert third.status_code == 429
        assert int(third.headers["retry-after"]) >= 1
        assert "rate limit" in third.json()["detail"]
        # A different key has its own bucket.
        assert c.post("/extract", headers={"X-API-Key": "k2"},
                      **_pdf_upload(invoice_pdf)).status_code == 200
        # The refusal is cheap: it happens before the schema lookup.
        r = c.post("/extract", headers=k1, files={"file": ("i.pdf", b"x", "application/pdf")},
                   data={"schema_id": "nope"})
        assert r.status_code == 429

    def test_concurrency_cap_returns_429_while_a_request_is_in_flight(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        import threading

        class BlockingBackend(FakeBackend):
            def __init__(self) -> None:
                super().__init__([dict(TRUTH)])
                self.entered = threading.Event()
                self.release = threading.Event()

            def extract(self, *a, **k):  # type: ignore[no-untyped-def]
                self.entered.set()
                assert self.release.wait(15)
                return super().extract(*a, **k)

        backend = BlockingBackend()
        c = _hardened_client(config_dir, monkeypatch, backend=backend,
                             max_concurrency=1, rate_per_minute=0)
        outcome: dict[str, int] = {}
        with c:
            def first() -> None:
                outcome["first"] = c.post("/extract", **_pdf_upload(invoice_pdf)).status_code

            t = threading.Thread(target=first)
            t.start()
            try:
                assert backend.entered.wait(15), "first request never reached the backend"
                second = c.post("/extract", **_pdf_upload(invoice_pdf))
                assert second.status_code == 429
                assert "concurrency" in second.json()["detail"]
                assert second.headers["retry-after"] == "1"
            finally:
                backend.release.set()
                t.join(15)
            assert outcome["first"] == 200
            # The slot is handed back once the first request completes.
            assert c.post("/extract", **_pdf_upload(invoice_pdf)).status_code == 200

    def test_env_configuration_and_fail_fast_parsing(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        import ledger.api as api_module
        monkeypatch.delenv("LEDGER_API_KEYS", raising=False)
        monkeypatch.setenv("LEDGER_BACKEND", "claude_cli")
        monkeypatch.setenv("LEDGER_CONFIG_DIR", "configs")
        monkeypatch.delenv("LEDGER_CERT_DIR", raising=False)
        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))

        monkeypatch.setenv("LEDGER_MAX_CONCURRENCY", "0")
        monkeypatch.setenv("LEDGER_RATE_PER_MINUTE", "0")
        assert TestClient(api_module.create_app()).get("/health").json()["rate_limiting"] == "off"

        monkeypatch.setenv("LEDGER_RATE_PER_MINUTE", "lots")
        with pytest.raises(RuntimeError, match="not an integer"):
            api_module.create_app()
        monkeypatch.setenv("LEDGER_RATE_PER_MINUTE", "-5")
        with pytest.raises(RuntimeError, match=">= 0"):
            api_module.create_app()


class TestAuditLog:
    """One value-free JSON line per /extract. The line must let an operator answer "who
    extracted what, when, with what outcome" without ever containing a document byte or an
    extracted value."""

    def _lines(self, caplog) -> list[dict[str, Any]]:  # type: ignore[no-untyped-def]
        return [json.loads(r.getMessage()) for r in caplog.records
                if r.name == "ledger.audit"]

    def test_a_successful_extract_logs_identifiers_counts_and_timing_only(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch, caplog
    ) -> None:  # type: ignore[no-untyped-def]
        import hashlib
        import logging

        c = _hardened_client(config_dir, monkeypatch, api_keys={"secret-key"})
        with caplog.at_level(logging.INFO, logger="ledger.audit"):
            r = c.post("/extract", headers={"X-API-Key": "secret-key"},
                       **_pdf_upload(invoice_pdf))
        assert r.status_code == 200
        lines = self._lines(caplog)
        assert len(lines) == 1
        line = lines[0]
        assert line["event"] == "extract"
        assert line["correlation_id"] == r.headers["x-correlation-id"]
        assert line["key_id"] == hashlib.sha256(b"secret-key").hexdigest()[:8]
        assert "secret-key" not in json.dumps(line)
        assert line["schema_id"] == "invoice.v1"
        assert line["doc_hash"] == r.json()["audit"]["doc_hash"]
        assert line["status"] == 200
        assert line["certified"] is False
        assert line["accepted"] == 0 and line["needs_review"] == len(r.json()["needs_review"])
        assert line["duration_ms"] >= 0 and line["ts"].endswith("+00:00")
        # Value-free: nothing the model returned may appear in the line.
        serialised = json.dumps(line)
        for value in TRUTH.values():
            if value is not None:
                assert value not in serialised, value
        assert "i.pdf" not in serialised  # the caller's filename is not logged either

    def test_refusals_and_rejections_are_logged_too(
        self, config_dir: Path, invoice_pdf: Path, monkeypatch, caplog
    ) -> None:  # type: ignore[no-untyped-def]
        import logging

        c = _hardened_client(config_dir, monkeypatch, api_keys={"k"},
                             rate_per_minute=1, max_concurrency=0)
        with caplog.at_level(logging.INFO, logger="ledger.audit"):
            c.post("/extract", **_pdf_upload(invoice_pdf))  # 401: no key
            c.post("/extract", headers={"X-API-Key": "k"},
                   files={"file": ("i.pdf", b"x", "application/pdf")},
                   data={"schema_id": "../../etc/passwd"})  # 404
            c.post("/extract", headers={"X-API-Key": "k"}, **_pdf_upload(invoice_pdf))  # 429
        lines = self._lines(caplog)
        assert [line["status"] for line in lines] == [401, 404, 429]
        assert lines[0]["event"] == "auth_rejected" and "key_id" not in lines[0]
        assert lines[1]["schema_id"] is None  # caller-chosen text is not echoed into the log
        assert lines[1]["doc_hash"] is None
        assert lines[2]["refused"] == "rate"
        assert all(line["correlation_id"] for line in lines)
