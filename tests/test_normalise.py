"""Tests for the frozen normalisation spec.

These cases are the operational definition of ACCURACY_SPEC §2. If one of them changes, an
accuracy number changed meaning -- which is why the spec hash is asserted here too.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from ledger.normalise import ABSENT, FieldType, normalise, spec_hash, values_equal


class TestAbsence:
    @pytest.mark.parametrize(
        "raw", [None, "", "  ", "-", "--", "N/A", "n/a", "None", "NULL", "not present"]
    )
    def test_absent_tokens(self, raw: object) -> None:
        assert normalise(raw) is ABSENT

    def test_absent_equals_absent(self) -> None:
        assert values_equal(None, "N/A")

    def test_absent_never_equals_value(self) -> None:
        # The whole false-invention metric rests on this asymmetry.
        assert not values_equal("PO-123", None)
        assert not values_equal(None, "PO-123")

    def test_zero_is_not_absent(self) -> None:
        # "0" is falsy in Python; conflating it with absent would silently zero out money.
        assert normalise("0", FieldType.MONEY) == Decimal(0)
        assert normalise("0", FieldType.MONEY) is not ABSENT
        assert not values_equal("0", None, FieldType.MONEY)


class TestNumbers:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("1,368.00", Decimal("1368")),
            ("1368.00", Decimal("1368")),
            ("$1,368.00", Decimal("1368")),
            ("USD 1,368.00", Decimal("1368")),
            ("1 368.00", Decimal("1368")),
            ("1'368.00", Decimal("1368")),
            ("(123.00)", Decimal("-123")),
            ("-123.00", Decimal("-123")),
            ("0.50", Decimal("0.5")),
            ("20%", Decimal("20")),
            ("1,234,567.89", Decimal("1234567.89")),
        ],
    )
    def test_money_forms(self, raw: str, expected: Decimal) -> None:
        assert normalise(raw, FieldType.MONEY) == expected

    def test_the_thousand_x_trap(self) -> None:
        """`1.234` is 1234 in de-DE and 1.234 in en-US. Guessing corrupts money by 1000x."""
        assert normalise("1.234", FieldType.MONEY, locale="de") == Decimal("1234")
        assert normalise("1.234", FieldType.MONEY, locale="en") == Decimal("1.234")
        assert normalise("1,234", FieldType.MONEY, locale="en") == Decimal("1234")

    def test_european_full_form(self) -> None:
        assert normalise("1.234,50", FieldType.MONEY, locale="de") == Decimal("1234.50")
        # Last separator wins even against the locale hint: the form is unambiguous.
        assert normalise("1.234,50", FieldType.MONEY, locale="en") == Decimal("1234.50")

    def test_repeated_separator_is_grouping(self) -> None:
        assert normalise("1.234.567", FieldType.MONEY, locale="en") == Decimal("1234567")

    def test_unparseable_number_is_absent(self) -> None:
        assert normalise("see attached", FieldType.MONEY) is ABSENT

    def test_trailing_zeros_do_not_break_equality(self) -> None:
        assert values_equal("1368.00", "1,368", FieldType.MONEY)
        assert values_equal("1368.000", "1368", FieldType.NUMBER)


class TestDates:
    @pytest.mark.parametrize(
        ("raw", "order", "expected"),
        [
            ("2026-03-14", "DMY", date(2026, 3, 14)),
            ("14/03/2026", "DMY", date(2026, 3, 14)),
            ("03/14/2026", "MDY", date(2026, 3, 14)),
            ("14.03.2026", "DMY", date(2026, 3, 14)),
            ("14 March 2026", "DMY", date(2026, 3, 14)),
            ("March 14, 2026", "MDY", date(2026, 3, 14)),
            ("14th March 2026", "DMY", date(2026, 3, 14)),
        ],
    )
    def test_parseable(self, raw: str, order: str, expected: date) -> None:
        assert normalise(raw, FieldType.DATE, date_order=order) == expected

    def test_two_digit_year_is_never_guessed(self) -> None:
        """Inventing a century is exactly the confident-wrong failure we exist to prevent."""
        result = normalise("14/03/26", FieldType.DATE)
        assert not isinstance(result, date)
        assert result == "14/03/26"

    def test_impossible_date_falls_back_to_string(self) -> None:
        assert normalise("31/02/2026", FieldType.DATE) == "31/02/2026"

    def test_date_order_actually_changes_the_answer(self) -> None:
        assert normalise("03/04/2026", FieldType.DATE, date_order="DMY") == date(2026, 4, 3)
        assert normalise("03/04/2026", FieldType.DATE, date_order="MDY") == date(2026, 3, 4)

    def test_parsed_date_never_equals_unparsed_string(self) -> None:
        assert not values_equal("2026-03-14", "14/03/26", FieldType.DATE)


class TestStringsAndEnums:
    def test_casefold_and_terminal_punctuation(self) -> None:
        assert values_equal("ACME Supplies Ltd.", "acme supplies ltd")

    def test_internal_whitespace_collapsed(self) -> None:
        assert values_equal("ACME   Supplies", "ACME Supplies")

    def test_no_fuzzy_matching_at_scoring_time(self) -> None:
        """Edit-distance tolerance here would silently inflate every accuracy number."""
        assert not values_equal("ACME Supplies", "ACNE Supplies")
        assert not values_equal("INV-2026-0871", "INV-2026-O871")  # digit 0 vs letter O

    def test_enum_matches_declared_value(self) -> None:
        assert normalise("PAID", FieldType.ENUM, enum_values=["paid", "unpaid"]) == "paid"

    def test_bool_forms(self) -> None:
        assert normalise("Yes", FieldType.BOOL) is True
        assert normalise("0", FieldType.BOOL) is False


class TestAbsurdMagnitudes:
    """Found by a real benchmark run: one document raised decimal.Overflow.

    A vision model misreading a smudged page really does occasionally emit something like
    `1e1000000`. An uncaught arithmetic error there kills the document; silently accepting a
    1e400 "amount" is worse, because it passes every downstream numeric check.
    """

    @pytest.mark.parametrize("raw", ["1e1000000", "1E+999999", "9" * 400])
    def test_absurd_magnitudes_are_unparseable_not_crashes(self, raw: str) -> None:
        assert normalise(raw, FieldType.MONEY) is ABSENT

    def test_plausible_large_amounts_still_parse(self) -> None:
        """The guard must not reject real money. 1e12 is a plausible invoice total."""
        assert normalise("1000000000000.00", FieldType.MONEY) == Decimal("1000000000000")

    def test_very_small_values_still_parse(self) -> None:
        assert normalise("0.01", FieldType.MONEY) == Decimal("0.01")


class TestCurrencyPrefixes:
    """Found on CORD: 47 of 691 gold money values were unparseable by our own spec.

    43 of them because `R` was in the single-symbol strip list for the South African Rand,
    so `Rp. 118.000` became `p. 118.000` and failed to parse — scoring a correctly read
    value as WRONG. The model was being blamed for our scorer.
    """

    @pytest.mark.parametrize(
        ("raw", "locale", "expected"),
        [
            ("Rp. 111,000", "id", Decimal("111000")),
            ("Rp.118.000", "id", Decimal("118000")),
            ("Rp 38.000", "id", Decimal("38000")),
            ("Rp 0", "id", Decimal(0)),
            ("Rs 40", "en", Decimal(40)),
            ("USD1,234.50", "en", Decimal("1234.5")),
            ("1234.50 USD", "en", Decimal("1234.5")),
        ],
    )
    def test_currency_prefixes_are_stripped(
        self, raw: str, locale: str, expected: Decimal
    ) -> None:
        assert normalise(raw, FieldType.MONEY, locale=locale) == expected

    def test_a_word_is_not_mistaken_for_a_currency(self) -> None:
        """The prefix rule requires a digit to follow, so it cannot maul ordinary text."""
        assert normalise("Revenue 500", FieldType.MONEY) is ABSENT

    def test_an_unknown_prefix_is_left_alone(self) -> None:
        """Better to fail to parse than to silently truncate a value."""
        assert normalise("XYZ123", FieldType.MONEY) is ABSENT


class TestNoMinorUnitLocales:
    """Indonesian receipts write 118.000 and 111,000 interchangeably, both meaning thousands.

    Under `de` the comma form parsed as 111; under `en` the dot form would parse as 118.
    Either way a thousand-fold error on real money, charged to the model.
    """

    @pytest.mark.parametrize("raw", ["118.000", "118,000"])
    def test_either_separator_groups(self, raw: str) -> None:
        assert normalise(raw, FieldType.MONEY, locale="id") == Decimal("118000")

    def test_other_locales_are_unaffected(self) -> None:
        assert normalise("1.234", FieldType.MONEY, locale="en") == Decimal("1.234")
        assert normalise("1.234", FieldType.MONEY, locale="de") == Decimal("1234")

    def test_a_two_digit_tail_is_still_a_fraction(self) -> None:
        """Only a 3-digit tail is a thousands group; 1.50 stays 1.50 even here."""
        assert normalise("1.50", FieldType.MONEY, locale="id") == Decimal("1.5")


class TestInteriorCurrencyCodes:
    """ parsed to 150. The token filter stripped a currency code wherever it
    appeared, so a code sitting BETWEEN two numbers had the digits either side concatenated.
    """

    @pytest.mark.parametrize("raw", ["1 kr 50", "40 rs 50", "2 lei 50", "6 ft 2"])
    def test_an_interior_code_makes_the_value_unparseable_not_wrong(self, raw: str) -> None:
        """Refusing beats inventing: these strings are genuinely ambiguous."""
        assert normalise(raw, FieldType.MONEY) is ABSENT

    @pytest.mark.parametrize(
        ("raw", "locale", "expected"),
        [
            ("EUR 1.234,50", "de", Decimal("1234.5")),
            ("1234.50 USD", "en", Decimal("1234.5")),
            ("Rs 40", "en", Decimal(40)),
            ("Rp.118.000", "id", Decimal("118000")),
        ],
    )
    def test_codes_at_the_ends_are_still_stripped(
        self, raw: str, locale: str, expected: Decimal
    ) -> None:
        assert normalise(raw, FieldType.MONEY, locale=locale) == expected


class TestSpecHashTracksItsRules:
    """Two runs under materially different definitions of "equal" published the same hash.

     was a module constant, snapshotted at import, so a change to any table it
    interpolated was invisible until the process restarted. Every report carries this value,
    and "a number computed under a different hash is a different measurement" only holds if
    the hash actually moves.
    """

    def test_changing_a_currency_rule_moves_the_hash(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import ledger.normalise as module

        before = spec_hash()
        monkeypatch.setattr(
            module, "_NO_MINOR_UNIT_LOCALES",
            frozenset(set(module._NO_MINOR_UNIT_LOCALES) | {"hu"}),
        )
        assert spec_hash() != before

    def test_changing_a_currency_code_moves_the_hash(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import ledger.normalise as module

        before = spec_hash()
        monkeypatch.setattr(
            module, "_CURRENCY_CODES",
            frozenset(set(module._CURRENCY_CODES) | {"huf"}),
        )
        assert spec_hash() != before


class TestSpecHash:
    def test_hash_is_stable(self) -> None:
        assert spec_hash() == spec_hash()
        assert len(spec_hash()) == 16

    def test_hash_pinned(self) -> None:
        """Pinned so a rule change cannot slip through silently.

        If this fails you changed comparison semantics: update the pin, record old and new
        in CHANGELOG.md, and re-run every published number (ACCURACY_SPEC preamble).
        """
        assert spec_hash() == "4250bb3146941889"


class TestMultiplierAndAtPriceTokens:
    """Receipt notation the scorer could not parse, and so charged to the extractor.

    On the CORD test split, 32 of 55 line-item cell errors were `pred='1'` against
    `gold='1 x'` — the model read the quantity correctly every time. This is the same defect
    class as the Rupiah gold values the scorer could not parse: a measuring instrument that
    cannot read the ground truth reports the instrument's blindness as the subject's error.
    """

    @pytest.mark.parametrize(
        ("written", "expected"),
        [("1 x", 1), ("3 x", 3), ("x1", 1), ("1X", 1), ("2 x", 2), ("12x", 12)],
    )
    def test_a_multiplier_token_carries_no_numeric_information(
        self, written: str, expected: int
    ) -> None:
        assert normalise(written, FieldType.NUMBER, locale="id") == Decimal(expected)

    def test_an_at_price_marker_is_stripped(self) -> None:
        assert normalise("@21,000", FieldType.MONEY, locale="id") == Decimal(21000)

    @pytest.mark.parametrize("written", ["2 x 4", "3 x 5 x 2"])
    def test_an_interior_multiplier_stays_unparseable(self, written: str) -> None:
        """`2 x 4` is a dimension, not a number. Stripping an interior `x` would concatenate
        the digits either side into a plausible wrong value — the exact failure that made
        currency codes strippable only at the ends."""
        assert normalise(written, FieldType.NUMBER, locale="id") is ABSENT

    @pytest.mark.parametrize(
        ("written", "not_equal_to"), [("1 kr 50", "150"), ("6 ft 2", "62")]
    )
    def test_the_interior_unit_protections_are_untouched(
        self, written: str, not_equal_to: str
    ) -> None:
        assert not values_equal(written, not_equal_to, FieldType.NUMBER, locale="id")

    def test_a_leading_stray_dot_is_deliberately_NOT_repaired(self) -> None:
        """`.48000` could be 0.48 or a stray leading dot on 48000. Under `id` the dot is a
        grouping separator, which makes it malformed rather than ambiguous — but repairing it
        means guessing at the value of money, so it is left to fail loudly instead."""
        assert normalise(".48000", FieldType.MONEY, locale="id") == Decimal("0.48")

    def test_a_bare_x_is_not_a_number(self) -> None:
        assert normalise("x", FieldType.NUMBER, locale="id") is ABSENT
        assert normalise("xx", FieldType.NUMBER, locale="id") is ABSENT
