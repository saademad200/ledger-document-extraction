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
from tests.test_engine import make_certificate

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
        make_certificate(0.5).save(certs / "invoice.v1.json")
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
        make_certificate(0.3).save(certs / "invoice.v1.json")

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
