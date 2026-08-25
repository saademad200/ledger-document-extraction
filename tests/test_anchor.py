"""Tests for deterministic anchoring -- the hallucination detector.

The central assertion of this file: a value that is NOT on the page must be reported as
`absent`, and a value that IS on the page must be found even when the model reformatted it.
Getting either direction wrong breaks the primary defence against confident-wrong output.
"""

from __future__ import annotations

import pytest

from ledger.anchor import FUZZY_THRESHOLD, anchor_value, match_quality, spatial_coherence
from ledger.ingest import PageEvidence, Token
from ledger.normalise import FieldType

PAGE_TEXT = (
    "ACME SUPPLIES LTD\n"
    "Invoice No: INV-2026-0871\n"
    "Date: 14/03/2026\n"
    "Subtotal: 1,140.00\n"
    "VAT 20%: 228.00\n"
    "TOTAL DUE: 1,368.00\n"
)


def make_page(text: str = PAGE_TEXT, *, with_tokens: bool = True) -> PageEvidence:
    tokens = []
    if with_tokens:
        y = 30.0
        for line in text.splitlines():
            x = 40.0
            for word in line.split():
                tokens.append(Token(text=word, x0=x, top=y, x1=x + 8 * len(word), bottom=y + 12))
                x += 8 * len(word) + 6
            y += 40.0
    return PageEvidence(
        page_number=1, text=text, tokens=tokens, width=595, height=842, text_layer="native"
    )


class TestFound:
    def test_exact_substring(self) -> None:
        a = anchor_value("INV-2026-0871", [make_page()])
        assert a.match_kind == "exact"
        assert a.page_number == 1
        assert a.bbox is not None

    def test_case_insensitive(self) -> None:
        assert anchor_value("acme supplies ltd", [make_page()]).match_kind == "exact"

    def test_normalised_money_reformatted_by_the_model(self) -> None:
        """Page says `1,368.00`; the model returns `1368.00`. Not invention -- reformatting.

        Without this tier every correctly-read money field on every invoice would be flagged
        as a hallucination.
        """
        a = anchor_value("1368.00", [make_page()], field_type=FieldType.MONEY)
        assert a.match_kind == "normalised"
        assert a.bbox is not None

    def test_normalised_money_the_other_direction(self) -> None:
        a = anchor_value("1,368.00", [make_page()], field_type=FieldType.MONEY)
        assert a.found

    def test_normalised_date(self) -> None:
        """Page says `14/03/2026`; model returns ISO `2026-03-14`."""
        a = anchor_value("2026-03-14", [make_page()], field_type=FieldType.DATE)
        assert a.match_kind == "normalised"

    def test_fuzzy_near_miss_is_found_but_weak(self) -> None:
        a = anchor_value("ACME SUPPLIES LTO", [make_page()])  # OCR-style slip
        assert a.match_kind == "fuzzy"
        assert a.similarity >= FUZZY_THRESHOLD
        assert match_quality(a) < 0.75  # located, but not evidence to auto-accept on

    def test_works_without_token_boxes(self) -> None:
        """Text but no geometry: still real provenance, just no bounding box."""
        a = anchor_value("1368.00", [make_page(with_tokens=False)], field_type=FieldType.MONEY)
        assert a.found
        assert a.bbox is None
        assert a.page_number == 1


class TestInvention:
    def test_value_not_on_the_page_is_absent(self) -> None:
        """The core detection. `PO-99999` appears nowhere in the document."""
        a = anchor_value("PO-99999", [make_page()])
        assert a.match_kind == "absent"
        assert a.is_invention_signal
        assert match_quality(a) == 0.0

    def test_plausible_but_invented_money_is_absent(self) -> None:
        """The dangerous case: a well-formed number that is simply not on the page."""
        a = anchor_value("1,999.00", [make_page()], field_type=FieldType.MONEY)
        assert a.match_kind == "absent"

    def test_digit_transposition_is_not_silently_accepted(self) -> None:
        """`1,386.00` vs the real `1,368.00` -- a transposition must not normalise-match."""
        a = anchor_value("1386.00", [make_page()], field_type=FieldType.MONEY)
        assert a.match_kind != "normalised"

    def test_short_strings_do_not_fuzzy_match(self) -> None:
        """A 2-3 character near-miss matches everything; that is noise, not evidence."""
        a = anchor_value("XZ", [make_page()])
        assert a.match_kind == "absent"


class TestNoTextIsNotInvention:
    def test_unreadable_page_returns_no_text(self) -> None:
        """"We could not look" must never be scored as "we looked and it was not there".

        Conflating them would punish every scanned document for a limitation of our pipeline.
        """
        blank = PageEvidence(page_number=1, text="", text_layer="unavailable")
        a = anchor_value("anything", [blank])
        assert a.match_kind == "no_text"
        assert not a.is_invention_signal
        assert 0.0 < match_quality(a) < 1.0  # neither evidence for nor against

    def test_absent_and_no_text_are_scored_differently(self) -> None:
        blank = PageEvidence(page_number=1, text="", text_layer="unavailable")
        assert match_quality(anchor_value("PO-1", [blank])) > match_quality(
            anchor_value("PO-99999", [make_page()])
        )


class TestAmbiguity:
    def test_repeated_value_is_weaker_evidence(self) -> None:
        """`0.00` in twelve places barely narrows anything down; one occurrence is strong."""
        repeated = make_page("Amount: 0.00\nTax: 0.00\nFee: 0.00\nOther: 0.00\nUnique: 777.77\n")
        many = anchor_value("0.00", [repeated], field_type=FieldType.MONEY)
        one = anchor_value("777.77", [repeated], field_type=FieldType.MONEY)
        assert many.found and one.found
        assert match_quality(many) < match_quality(one)

    def test_occurrence_count_is_reported(self) -> None:
        page = make_page("total 5.00 and again 5.00 and 5.00")
        assert anchor_value("5.00", [page], field_type=FieldType.MONEY).occurrences >= 2


class TestScoreContinuity:
    def test_quality_is_continuous_not_categorical(self) -> None:
        """A discrete score collapses the threshold grid and destroys certification silently.

        Anchors of the same kind but different similarity/ambiguity must not tie.
        """
        page = make_page()
        values = ["INV-2026-0871", "1368.00", "ACME SUPPLIES LTO", "PO-99999", "228.00"]
        scores = {
            match_quality(anchor_value(v, [page], field_type=FieldType.STRING))
            for v in values
        }
        assert len(scores) >= 4

    def test_quality_is_bounded(self) -> None:
        page = make_page()
        for v in ["INV-2026-0871", "PO-99999", "1368.00"]:
            q = match_quality(anchor_value(v, [page]))
            assert 0.0 <= q <= 1.0


class TestMultiPage:
    def test_finds_value_on_a_later_page(self) -> None:
        p1 = make_page("Cover page. Nothing useful here.\n")
        p2 = make_page(PAGE_TEXT)
        p2.page_number = 2
        a = anchor_value("INV-2026-0871", [p1, p2])
        assert a.found
        assert a.page_number == 2

    def test_preferred_page_is_searched_first(self) -> None:
        p1 = make_page("TOTAL DUE: 500.00\n")
        p2 = make_page("TOTAL DUE: 500.00\n")
        p2.page_number = 2
        a = anchor_value("500.00", [p1, p2], field_type=FieldType.MONEY, preferred_page=2)
        assert a.page_number == 2


class TestSpatialCoherence:
    def test_nothing_to_compare_is_not_a_negative_signal(self) -> None:
        assert spatial_coherence([]) == 1.0
        assert spatial_coherence([anchor_value("1368.00", [make_page()],
                                               field_type=FieldType.MONEY)]) == 1.0

    def test_colocated_totals_score_high(self) -> None:
        page = make_page()
        anchors = [
            anchor_value(v, [page], field_type=FieldType.MONEY)
            for v in ("1140.00", "228.00", "1368.00")
        ]
        assert spatial_coherence(anchors) > 0.6

    def test_split_across_pages_is_flagged(self) -> None:
        """Related totals on different pages: arithmetic can still pass, geometry says no."""
        p1 = make_page("Subtotal: 1,140.00\n")
        p2 = make_page("TOTAL DUE: 1,368.00\n")
        p2.page_number = 2
        anchors = [
            anchor_value("1140.00", [p1], field_type=FieldType.MONEY),
            anchor_value("1368.00", [p2], field_type=FieldType.MONEY),
        ]
        anchors[1] = anchor_value("1368.00", [p1, p2], field_type=FieldType.MONEY)
        assert spatial_coherence(anchors) == pytest.approx(0.3)


class TestAbsenceIsCheckedNotAssumed:
    """A returned null is a real answer, so it gets verified like any other.

    Found by running the pipeline for real: a correctly-returned null was scoring 0.263 with
    match_kind 'absent' -- penalised exactly as hard as a hallucination. That makes correct
    absence handling unacceptable, which crushes document straight-through on any schema with
    optional fields.
    """

    def test_null_is_corroborated_when_the_label_is_not_on_the_page(self) -> None:
        a = anchor_value(None, [make_page()], labels=["Purchase Order", "PO Number"])
        assert a.match_kind == "null_corroborated"
        assert match_quality(a) > 0.8
        assert not a.is_invention_signal

    def test_null_is_contradicted_when_the_label_IS_on_the_page(self) -> None:
        """The mirror-image failure: the document offers the field and we returned nothing."""
        page = make_page(PAGE_TEXT + "Purchase Order: PO-4471\n")
        a = anchor_value(None, [page], labels=["Purchase Order"])
        assert a.match_kind == "null_contradicted"
        assert a.is_miss_signal
        assert match_quality(a) < 0.3

    def test_a_bare_label_with_no_value_does_not_contradict(self) -> None:
        """A column heading is not an offer of a value."""
        page = make_page(PAGE_TEXT + "Purchase Order:\n")
        assert anchor_value(None, [page], labels=["Purchase Order"]).match_kind == \
            "null_corroborated"

    def test_unconfigured_labels_yield_an_UNVERIFIED_null_not_a_corroborated_one(self) -> None:
        """With no aliases the absence could not actually be checked, and must not score as
        though it had been.

        Treating this as `null_corroborated` (0.88) meant a schema with no aliases
        confidently auto-accepted every missed field -- a miss is invisible to the invention
        metric and it *inflates* document straight-through, so it is a silent failure twice
        over.
        """
        a = anchor_value(None, [make_page()], labels=[])
        assert a.match_kind == "null_unverified"
        assert a.is_unverifiable
        assert match_quality(a) < match_quality(
            anchor_value(None, [make_page()], labels=["Purchase Order"])
        )

    def test_corroborated_null_ranks_far_above_an_invention(self) -> None:
        good = anchor_value(None, [make_page()], labels=["Purchase Order"])
        bad = anchor_value("PO-99999", [make_page()], labels=["Purchase Order"])
        assert match_quality(good) > 0.8 > match_quality(bad)

    def test_null_with_no_readable_text_is_still_no_text(self) -> None:
        blank = PageEvidence(page_number=1, text="", text_layer="unavailable")
        assert anchor_value(None, [blank], labels=["Purchase Order"]).match_kind == "no_text"
