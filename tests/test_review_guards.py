"""Guards added from the pre-launch code review, each pinned to the confident-wrong failure
it closes. Every test here describes a way a wrong value could have reached `accepted`."""

from __future__ import annotations

from pathlib import Path

from tests.conftest import FakeBackend
from tests.test_engine import make_certificate

from ledger.anchor import _bounded_occurrences, _ngrams, anchor_value
from ledger.engine import Decision, LedgerEngine
from ledger.ingest import PageEvidence, Token, usable_text
from ledger.schema import DocumentSchema


def _page(text: str, tokens: list[Token] | None = None) -> PageEvidence:
    return PageEvidence(page_number=1, text=text, tokens=tokens or [], width=595,
                        height=842, text_layer="native")


class TestExactTierRespectsBoundaries:
    def test_a_value_inside_a_longer_number_is_not_on_the_page(self) -> None:
        """`123` is not printed on a page that says `5123`; `368.00` is not printed on a page
        that says `1,368.00`. The exact tier used to call both an exact hit."""
        assert _bounded_occurrences("invoice 5123 total", "123") == []
        assert _bounded_occurrences("total 1,368.00 due", "368.00") == []
        assert _bounded_occurrences("total 1,368.00 due", "1,368.00") == [6]
        assert _bounded_occurrences("no. 123 total", "123") == [4]

    def test_the_anchor_reports_absence_not_a_fragment_hit(self) -> None:
        a = anchor_value("123", [_page("Invoice 5123\nTotal 9.00\n")])
        assert a.match_kind == "absent" and a.is_invention_signal
        b = anchor_value("368.00", [_page("Grand total 1,368.00\nThanks\n")], field_type="money")
        assert b.match_kind != "exact"

    def test_occurrence_counting_uses_the_same_rule(self) -> None:
        """Uniqueness feeds the confidence score; a fragment must not count as a second
        occurrence and must not hide a genuine duplicate."""
        a = anchor_value("500", [_page("Ref 500 and 1500 and 500 again\n")])
        assert a.occurrences == 2


class TestNormalisedTierSeesTheLabel:
    def test_a_normalised_hit_under_a_competing_label_is_a_conflict(self) -> None:
        """The subtotal read as the total, returned without its thousands separator: the
        normalised tier found `1,140.00`, but the label check searched for `1140.00`, found
        no line, and let the wrong-field read through."""
        text = "Subtotal: 1,140.00\nVAT: 228.00\nTOTAL DUE: 1,368.00\n"
        a = anchor_value("1140.00", [_page(text)], field_type="money",
                         labels=["TOTAL DUE"], competing_labels=["Subtotal", "VAT"])
        assert a.match_kind == "normalised"
        assert a.label_conflict is not None
        assert "subtotal" in a.label_conflict.lower()

    def test_a_normalised_hit_under_its_own_label_is_clear(self) -> None:
        text = "Subtotal: 1,140.00\nTOTAL DUE: 1,368.00\n"
        a = anchor_value("1368.00", [_page(text)], field_type="money",
                         labels=["TOTAL DUE"], competing_labels=["Subtotal"])
        assert a.match_kind == "normalised" and a.label_conflict is None


class TestNgramsNeverSpanLines:
    def test_runs_are_built_from_adjacent_tokens_only(self) -> None:
        line1 = [Token("Invoice", 40, 100, 90, 112), Token("2024", 95, 100, 130, 112)]
        line2 = [Token("01", 40, 300, 55, 312), Token("15", 60, 300, 75, 312)]
        far = [Token("999", 500, 100, 530, 112)]  # same line as line1, far to the right
        runs = {joined for _, joined in _ngrams(line1 + line2 + far)}
        assert "Invoice 2024" in runs
        assert "01 15" in runs
        assert "2024 01" not in runs  # different lines
        assert "2024 01 15" not in runs
        assert "2024 999" not in runs  # same line, a column apart


class TestTableRowsLiveUnderTheScalarGuards:
    @staticmethod
    def _schema() -> DocumentSchema:
        return DocumentSchema.model_validate({
            "id": "t.v1", "name": "T",
            "fields": [{"name": "total_amount", "type": "money", "description": "t",
                        "required": True, "aliases": ["TOTAL DUE"]}],
            "tables": [{"name": "rows", "description": "r", "columns": [
                {"name": "name", "type": "string", "description": "n"},
                {"name": "amount", "type": "money", "description": "a"},
            ]}],
        })

    def _decisions(self, invoice_pdf: Path, evidence_mix: dict[str, int]) -> list[str]:
        schema = self._schema()
        cert = make_certificate(0.3, schema=schema, use_mapper=False)
        cert.evidence_mix = evidence_mix
        tcert = make_certificate(0.0, schema=schema, use_mapper=False)  # accepts any row score
        tcert.scope = "line_item_rows"
        payload = {"total_amount": "1,368.00",
                   "rows": [{"name": "Widget", "amount": "1.00"}]}
        engine = LedgerEngine(schema, FakeBackend([payload]), certificate=cert,
                              table_certificate=tcert, use_mapper=False)
        return list(engine.process(invoice_pdf).tables["rows"]["row_decision"])

    def test_rows_are_not_auto_accepted_on_an_out_of_calibration_document(
        self, invoice_pdf: Path,
    ) -> None:
        """Control: a table threshold of 0.0 auto-accepts every row of a covered document.
        The same document outside the calibration population auto-accepts none."""
        assert self._decisions(invoice_pdf, {}) == ["auto_accept"]
        assert self._decisions(invoice_pdf, {"ocr": 400}) == ["review"]


class TestAnEmptyObjectIsAFailedExtraction:
    def test_empty_object_routes_everything_to_review_with_the_reason(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path,
    ) -> None:
        """`{}` from the backend is not a document with no values; treating it as one made
        every required field a confident null with a corroborated absence."""
        engine = LedgerEngine(invoice_schema, FakeBackend([{}]),
                              certificate=make_certificate(0.01, use_mapper=False),
                              use_mapper=False)
        result = engine.process(invoice_pdf)
        assert all(f.decision is Decision.FAILED for f in result.fields)
        assert not any(f.decision is Decision.AUTO_ACCEPT for f in result.fields)
        assert any("extraction failed" in w for w in result.warnings)
        assert not result.straight_through


class TestOneGlyphIsNotATextLayer:
    def test_usable_text_rule(self) -> None:
        assert not usable_text("1")
        assert not usable_text("Page 3")
        assert not usable_text("§")
        assert usable_text("TOTAL DUE: 500.00")
        assert usable_text("Invoice 2024-001")

    def test_a_stray_glyph_page_is_unsearchable_not_a_denial(self) -> None:
        """A scan whose text layer is a single artefact glyph used to count as searchable,
        so every value on it 'appeared nowhere' and was charged as invention."""
        assert not _page("1").has_text
        a = anchor_value("1,368.00", [_page("1")], field_type="money")
        assert a.match_kind == "no_text"
        assert not a.is_invention_signal
