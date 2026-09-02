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
from typing import Any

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
        assert registry.describe()[0]["certified"] is True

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
    endpoint, and it must not silently persist extracted PII to disk. See docs/elevation/
    security.md."""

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
