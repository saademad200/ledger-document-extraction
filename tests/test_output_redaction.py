"""Field-level redaction on the export path -- the `pii` flag's "redacted-export mode".

Security-relevant, so the tests insist redaction is COMPLETE: a redacted export must not leak
the value anywhere -- not the value column, not the provenance context that quotes it, not a
line-item cell. Metadata that is not PII (decision, confidence, page) is deliberately kept.
"""

from __future__ import annotations

from ledger.output import REDACTION_MARKER, _redact_document_dict, to_rows
from ledger.schema import DocumentSchema


def _schema() -> DocumentSchema:
    return DocumentSchema.model_validate({
        "id": "s.v1", "name": "S", "description": "t",
        "fields": [
            {"name": "supplier_name", "type": "string", "description": "n", "pii": True},
            {"name": "total_amount", "type": "money", "description": "t"},
            {"name": "account_number", "type": "string", "description": "a", "pii": True},
        ],
        "tables": [
            {"name": "line_items", "description": "li", "columns": [
                {"name": "description", "type": "string", "description": "d"},
                {"name": "buyer_email", "type": "string", "description": "e", "pii": True},
            ]},
        ],
    })


class TestPiiFieldNames:
    def test_lists_scalar_and_table_pii_fields(self) -> None:
        names = _schema().pii_field_names()
        assert set(names) == {"supplier_name", "account_number", "line_items.buyer_email"}

    def test_none_when_no_pii_flagged(self) -> None:
        s = DocumentSchema.model_validate({
            "id": "s", "name": "S", "description": "t",
            "fields": [{"name": "x", "type": "string", "description": "x"}],
        })
        assert s.pii_field_names() == []


class TestRedactDocumentDict:
    def _doc(self) -> dict:
        return {
            "doc_id": "d1",
            "tables": {"line_items": {"rows": [
                {"description": "Widget", "buyer_email": "a@b.com"},
                {"description": "Gadget", "buyer_email": "c@d.com"},
            ]}},
            "fields": [
                {"name": "supplier_name", "value": "ACME Ltd", "decision": "auto_accept",
                 "confidence": 0.99,
                 "provenance": {"context": "Supplier: ACME Ltd", "bbox": [1, 2, 3, 4]}},
                {"name": "total_amount", "value": "1,368.00", "decision": "auto_accept",
                 "confidence": 0.98, "provenance": {"context": "TOTAL 1,368.00"}},
                {"name": "account_number", "value": None, "decision": "review",
                 "confidence": 0.2, "provenance": {"context": None}},
            ],
        }

    def test_pii_value_and_its_provenance_context_are_hidden(self) -> None:
        out = _redact_document_dict(self._doc(), {"supplier_name"})
        supplier = next(f for f in out["fields"] if f["name"] == "supplier_name")
        assert supplier["value"] == REDACTION_MARKER
        assert supplier["provenance"]["context"] == REDACTION_MARKER
        assert supplier["provenance"]["bbox"] is None
        # non-PII metadata preserved
        assert supplier["decision"] == "auto_accept"
        assert supplier["confidence"] == 0.99

    def test_non_pii_fields_are_untouched(self) -> None:
        out = _redact_document_dict(self._doc(), {"supplier_name", "account_number"})
        total = next(f for f in out["fields"] if f["name"] == "total_amount")
        assert total["value"] == "1,368.00"
        assert total["provenance"]["context"] == "TOTAL 1,368.00"

    def test_absent_pii_value_stays_none_not_marker(self) -> None:
        """A field the engine returned nothing for is not 'redacted' -- there is nothing to
        hide, and marking it would misrepresent an absence as a suppressed value."""
        out = _redact_document_dict(self._doc(), {"account_number"})
        acct = next(f for f in out["fields"] if f["name"] == "account_number")
        assert acct["value"] is None

    def test_pii_table_column_cells_are_hidden(self) -> None:
        out = _redact_document_dict(self._doc(), {"line_items.buyer_email"})
        rows = out["tables"]["line_items"]["rows"]
        assert [r["buyer_email"] for r in rows] == [REDACTION_MARKER, REDACTION_MARKER]
        assert [r["description"] for r in rows] == ["Widget", "Gadget"]  # non-PII kept

    def test_the_original_dict_is_not_mutated(self) -> None:
        doc = self._doc()
        _redact_document_dict(doc, {"supplier_name", "line_items.buyer_email"})
        assert doc["fields"][0]["value"] == "ACME Ltd"
        assert doc["tables"]["line_items"]["rows"][0]["buyer_email"] == "a@b.com"

    def test_empty_redact_set_is_a_noop(self) -> None:
        doc = self._doc()
        assert _redact_document_dict(doc, set()) is doc


class TestToRowsRedaction:
    class _FakeAnchor:
        page_number = 1

    class _FakeField:
        def __init__(self, name: str) -> None:
            self.name = name
            self.confidence = 0.9
            self.decision = "auto_accept"
            self.anchor = TestToRowsRedaction._FakeAnchor()

    class _FakeResult:
        doc_id = "d1"
        doc_hash = "0123456789abcdef0000"
        straight_through = True
        n_review = 0
        calibrated = True
        certificate_id = "cert1"

        def __init__(self) -> None:
            self.fields = [TestToRowsRedaction._FakeField("supplier_name"),
                           TestToRowsRedaction._FakeField("total_amount")]

        def accepted_values(self) -> dict:
            return {"supplier_name": "ACME Ltd", "total_amount": "1,368.00"}

        def values(self) -> dict:
            return self.accepted_values()

    def test_redacts_the_value_column_but_keeps_metadata(self) -> None:
        rows = to_rows([self._FakeResult()], redact={"supplier_name"})  # type: ignore[list-item]
        row = rows[0]
        assert row["supplier_name"] == REDACTION_MARKER
        assert row["total_amount"] == "1,368.00"
        assert row["supplier_name__confidence"] == 0.9  # metadata kept
        assert row["supplier_name__page"] == 1

    def test_no_redact_leaves_values(self) -> None:
        rows = to_rows([self._FakeResult()])  # type: ignore[list-item]
        assert rows[0]["supplier_name"] == "ACME Ltd"
