"""Property tests for the frozen comparison semantics (`ledger.normalise`).

Every accuracy number the project publishes flows through `normalise`/`values_equal`, and a
subtle defect here does not crash -- it produces a plausible-looking wrong number, or charges
the model an error the scorer itself made. These tests state the invariants the spec relies
on and let hypothesis hunt for the inputs that break them.

The properties:

* `values_equal` is reflexive and symmetric for every input and every field type.
* Money round-trips across the three separator conventions the corpora actually use
  (`en` 1,234.56 / `de` 1.234,56 / `id` 118.000) with any currency dressing.
* Interior-unit protection: `1 kr 50` is never 150 and `2 x 4` is never 24 -- the parser
  must refuse rather than concatenate digits across a unit token.
* Multiplier tokens (`x`) are stripped only at the ends and only next to digits.
* No input, however hostile, can crash `normalise` or make it return a foreign type.
* Idempotence: normalising an already-normalised value is a no-op.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from hypothesis import assume, example, given, note
from hypothesis import strategies as st

from ledger.normalise import ABSENT, Absent, FieldType, normalise, values_equal

LOCALES = ["en", "en-GB", "de", "de-DE", "id", "id-ID", "fr", "ja"]
DATE_ORDERS = ["DMY", "MDY", "YMD"]
FIELD_TYPES = list(FieldType)

# Codes that `_strip_currency` recognises; `kr`/`rs`/`ft` are the documented interior cases.
INTERIOR_CODES = ["kr", "rs", "ft", "usd", "eur", "rp", "r", "zl"]

# Hostile text: full unicode, every whitespace class, control characters, zero-width joiners.
hostile_text = st.text(
    alphabet=st.one_of(
        st.characters(),  # anything unicode has
        st.sampled_from(list(" \t\n\r  ​‌‍﻿.,;:'-()%$€xX@")),
    ),
    max_size=40,
)

amount_cents = st.integers(min_value=-10**9, max_value=10**9)
whole_amount = st.integers(min_value=0, max_value=10**12)


def _en(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    return f"{sign}{whole:,}.{frac:02d}"


def _de(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, frac = divmod(abs(cents), 100)
    return f"{sign}{whole:,}".replace(",", ".") + f",{frac:02d}"


def _id(whole: int, sep: str) -> str:
    # Rupiah is written with `.` OR `,` as the thousands separator, sometimes both in one
    # receipt. Neither is ever a decimal point.
    return f"{whole:,}".replace(",", sep)


# ---------------------------------------------------------------------------------------
# Total robustness: never crash, never return a foreign type
# ---------------------------------------------------------------------------------------


class TestNeverCrashes:
    @given(
        raw=hostile_text,
        ftype=st.sampled_from(FIELD_TYPES),
        locale=st.sampled_from(LOCALES),
        order=st.sampled_from(DATE_ORDERS),
    )
    @example(raw="1e1000000", ftype=FieldType.MONEY, locale="en", order="DMY")
    @example(raw="(((", ftype=FieldType.NUMBER, locale="en", order="DMY")
    @example(raw="x", ftype=FieldType.MONEY, locale="en", order="DMY")
    @example(raw="@", ftype=FieldType.MONEY, locale="en", order="DMY")
    @example(raw="Rp.", ftype=FieldType.MONEY, locale="id", order="DMY")
    @example(raw="31st of Feb 2026", ftype=FieldType.DATE, locale="en", order="DMY")
    def test_returns_only_the_documented_types(
        self, raw: str, ftype: FieldType, locale: str, order: str
    ) -> None:
        out = normalise(raw, ftype, locale=locale, date_order=order, enum_values=["a", "b"])
        assert isinstance(out, Absent | Decimal | date | bool | str)
        if ftype in (FieldType.NUMBER, FieldType.MONEY):
            assert isinstance(out, Absent | Decimal)
            if isinstance(out, Decimal):
                # A number that survived parsing is finite and within the plausibility cap.
                assert out.is_finite()
                assert out == 0 or abs(out.adjusted()) <= 30
        if ftype is FieldType.DATE:
            assert isinstance(out, Absent | date | str)
        if ftype is FieldType.BOOL:
            assert isinstance(out, Absent | bool | str)

    @given(raw=st.one_of(st.none(), st.booleans(), st.integers(), st.floats(allow_nan=False),
                         st.decimals(allow_nan=False, allow_infinity=False), st.dates()),
           ftype=st.sampled_from(FIELD_TYPES))
    def test_non_string_inputs_are_accepted(self, raw: object, ftype: FieldType) -> None:
        out = normalise(raw, ftype)
        assert isinstance(out, Absent | Decimal | date | bool | str)

    @given(raw=hostile_text, ftype=st.sampled_from(FIELD_TYPES))
    def test_whitespace_dressing_never_changes_the_answer(self, raw: str, ftype: FieldType) -> None:
        """Surrounding whitespace of any unicode class is not part of a value."""
        dressed = f" \t {raw}\n  "
        assert normalise(dressed, ftype) == normalise(raw, ftype)


# ---------------------------------------------------------------------------------------
# values_equal is an equivalence-relation-shaped thing
# ---------------------------------------------------------------------------------------


class TestValuesEqualAlgebra:
    @given(raw=hostile_text, ftype=st.sampled_from(FIELD_TYPES), locale=st.sampled_from(LOCALES))
    def test_reflexive(self, raw: str, ftype: FieldType, locale: str) -> None:
        assert values_equal(raw, raw, ftype, locale=locale)

    @given(a=hostile_text, b=hostile_text, ftype=st.sampled_from(FIELD_TYPES),
           locale=st.sampled_from(LOCALES), order=st.sampled_from(DATE_ORDERS))
    def test_symmetric(self, a: str, b: str, ftype: FieldType, locale: str, order: str) -> None:
        kw = {"locale": locale, "date_order": order}
        assert values_equal(a, b, ftype, **kw) == values_equal(b, a, ftype, **kw)

    @given(a=hostile_text, b=hostile_text, ftype=st.sampled_from(FIELD_TYPES))
    def test_equality_is_exactly_equality_of_normalised_forms(
        self, a: str, b: str, ftype: FieldType
    ) -> None:
        """No fuzziness leaks in: two values are equal iff their canonical forms are.

        The one deliberate asymmetry -- a parsed date never equals an unparsed string --
        is already implied by the type check, since `date != str`.
        """
        na, nb = normalise(a, ftype), normalise(b, ftype)
        assert values_equal(a, b, ftype) == (na == nb)

    @given(raw=hostile_text, ftype=st.sampled_from(FIELD_TYPES))
    def test_absent_only_equals_absent(self, raw: str, ftype: FieldType) -> None:
        is_absent = isinstance(normalise(raw, ftype), Absent)
        assert values_equal(raw, None, ftype) == is_absent
        assert values_equal(raw, "N/A", ftype) == is_absent


# ---------------------------------------------------------------------------------------
# Money round-trips across locales, with any dressing
# ---------------------------------------------------------------------------------------


class TestMoneyRoundTrips:
    @given(cents=amount_cents, locale=st.sampled_from(["en", "en-GB", "en-US", "fr"]))
    def test_en_style(self, cents: int, locale: str) -> None:
        text = _en(cents)
        note(text)
        assert normalise(text, FieldType.MONEY, locale=locale) == Decimal(cents) / 100

    @given(cents=amount_cents, locale=st.sampled_from(["de", "de-DE", "de-AT"]))
    def test_de_style(self, cents: int, locale: str) -> None:
        text = _de(cents)
        note(text)
        assert normalise(text, FieldType.MONEY, locale=locale) == Decimal(cents) / 100

    @given(whole=whole_amount, sep=st.sampled_from([".", ","]),
           locale=st.sampled_from(["id", "id-ID", "vi", "ja", "ko"]))
    def test_no_minor_unit_locales_treat_any_3_digit_tail_as_grouping(
        self, whole: int, sep: str, locale: str
    ) -> None:
        text = _id(whole, sep)
        note(text)
        assert normalise(text, FieldType.MONEY, locale=locale) == Decimal(whole)

    @given(
        cents=amount_cents,
        prefix=st.sampled_from(["", "$", "€ ", "£", "USD ", "USD", "EUR ", "eur "]),
        suffix=st.sampled_from(["", " USD", " EUR", " eur", " GBP.", "  usd"]),
    )
    def test_currency_dressing_is_transparent(self, cents: int, prefix: str, suffix: str) -> None:
        """Symbols and ISO codes before or after carry no numeric information and must not
        move the parsed amount.

        A trailing code must be whitespace-separated (`1234.50 USD`); a leading one may be
        glued (`USD1,234`). That asymmetry is the spec's, and `0.00USD` is ABSENT today.
        """
        # A code GLUED to a negative sign (`USD-0.01`) is outside the contract: the spec strips
        # a leading code only when a digit or `(` follows, precisely so it can never maul a word.
        # That form is deliberately ABSENT (refuse, never guess) -- asserted separately below.
        assume(not (prefix and not prefix.endswith(" ") and cents < 0))
        text = f"{prefix}{_en(cents)}{suffix}"
        note(text)
        assert normalise(text, FieldType.MONEY) == Decimal(cents) / 100

    @given(cents=st.integers(min_value=1, max_value=10**9),
           prefix=st.sampled_from(["USD", "EUR", "eur", "GBP"]))
    def test_a_code_glued_to_a_negative_sign_is_refused_not_guessed(
        self, cents: int, prefix: str
    ) -> None:
        """`USD-0.01`: the code is not followed by a digit, so it is not stripped and the
        whole token is unparseable. Refusing is the safe direction for money; a parser that
        guessed here would be one regex away from turning `1 kr 50` into 150 again."""
        assert normalise(f"{prefix}{_en(-cents)}", FieldType.MONEY) is ABSENT

    @given(cents=st.integers(min_value=0, max_value=10**9), at=st.sampled_from(["@", "@ ", " @"]))
    def test_at_price_marker_is_transparent(self, cents: int, at: str) -> None:
        """`@21,000` is an at-price; the marker is stripped only when a digit follows, so
        it is only ever meaningful on a non-negative amount."""
        assert normalise(f"{at}{_en(cents)}", FieldType.MONEY) == Decimal(cents) / 100

    @given(whole=whole_amount, prefix=st.sampled_from(["Rp", "Rp.", "Rp. ", "Rp ", "IDR ", "rp"]))
    def test_rupiah_prefix_round_trips(self, whole: int, prefix: str) -> None:
        text = f"{prefix}{_id(whole, '.')}"
        note(text)
        assert normalise(text, FieldType.MONEY, locale="id") == Decimal(whole)

    @given(cents=st.integers(min_value=1, max_value=10**9))
    def test_accounting_parentheses_are_negative(self, cents: int) -> None:
        assert normalise(f"({_en(cents)})", FieldType.MONEY) == -Decimal(cents) / 100

    @given(cents=amount_cents)
    def test_en_and_de_renderings_of_the_same_amount_agree(self, cents: int) -> None:
        """Under the right locale each rendering parses to the same Decimal."""
        assert values_equal(_en(cents), _en(cents), FieldType.MONEY, locale="en")
        assert normalise(_en(cents), FieldType.MONEY, locale="en") == normalise(
            _de(cents), FieldType.MONEY, locale="de"
        )

    @given(n=st.integers(min_value=-10**15, max_value=10**15))
    def test_plain_integers_parse_identically_under_every_locale(self, n: int) -> None:
        for locale in LOCALES:
            assert normalise(str(n), FieldType.NUMBER, locale=locale) == Decimal(n)

    @given(cents=amount_cents)
    def test_percent_sign_is_dropped_not_scaled(self, cents: int) -> None:
        """`20%` normalises to 20, never 0.2 -- the spec is exact text comparison."""
        assert normalise(f"{_en(cents)}%", FieldType.NUMBER) == Decimal(cents) / 100


# ---------------------------------------------------------------------------------------
# Interior-unit protections: refuse rather than concatenate
# ---------------------------------------------------------------------------------------


digits = st.integers(min_value=0, max_value=99999).map(str)


class TestInteriorUnitsAreRefused:
    @given(a=digits, b=digits, code=st.sampled_from(INTERIOR_CODES),
           spacing=st.sampled_from([" ", "  ", " . ", ". "]))
    def test_a_code_between_two_numbers_never_yields_a_number(
        self, a: str, b: str, code: str, spacing: str
    ) -> None:
        """`1 kr 50` is one krona fifty. It must not become 150, and it must not become 1."""
        text = f"{a}{spacing}{code}{spacing}{b}"
        note(text)
        out = normalise(text, FieldType.MONEY)
        assert out is ABSENT, f"{text!r} silently parsed to {out!r}"

    @given(a=digits, b=digits, x=st.sampled_from(["x", "X"]),
           spacing=st.sampled_from(["", " ", "  "]))
    def test_a_multiplier_between_two_numbers_never_yields_a_number(
        self, a: str, b: str, x: str, spacing: str
    ) -> None:
        """`2 x 4` is a dimension or a quantity times a size; it is never 24."""
        text = f"{a}{spacing}{x}{spacing}{b}"
        note(text)
        assert normalise(text, FieldType.NUMBER) is ABSENT

    @given(a=digits, x=st.sampled_from(["x", "X"]), spacing=st.sampled_from(["", " ", "  "]))
    def test_a_multiplier_at_either_end_is_stripped(self, a: str, x: str, spacing: str) -> None:
        """`1 x`, `x1`, `2X`: the token says "times", which the column already means."""
        assert normalise(f"{a}{spacing}{x}", FieldType.NUMBER) == Decimal(a)
        assert normalise(f"{x}{spacing}{a}", FieldType.NUMBER) == Decimal(a)

    @given(a=digits, x=st.sampled_from(["x", "X"]))
    def test_a_multiplier_not_adjacent_to_a_digit_is_not_stripped(self, a: str, x: str) -> None:
        """`x` followed by a letter is a word, not a multiplier."""
        assert normalise(f"{x}abc {a}", FieldType.NUMBER) is ABSENT

    @given(a=digits, b=digits, code=st.sampled_from(INTERIOR_CODES))
    def test_leading_and_trailing_codes_are_stripped_but_only_at_the_ends(
        self, a: str, b: str, code: str
    ) -> None:
        assert normalise(f"{code} {a}", FieldType.MONEY) == Decimal(a)
        assert normalise(f"{a} {code}", FieldType.MONEY) == Decimal(a)
        assert normalise(f"{code} {a} {code} {b}", FieldType.MONEY) is ABSENT

    @given(a=digits, b=digits)
    def test_two_numbers_separated_by_space_are_not_a_number(self, a: str, b: str) -> None:
        """NBSP is a thousands separator in European invoices, and the parser removes it.
        The consequence -- `12 34` reads as 1234 -- is a documented spec choice, but only
        the *space* class does that; a genuinely foreign token between them must refuse."""
        assume(a != b)
        assert normalise(f"{a} | {b}", FieldType.NUMBER) is ABSENT
        assert normalise(f"{a} to {b}", FieldType.NUMBER) is ABSENT


# ---------------------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------------------


class TestDates:
    @given(d=st.dates(min_value=date(1000, 1, 1)))
    def test_iso_round_trips_under_every_order(self, d: date) -> None:
        for order in DATE_ORDERS:
            assert normalise(d.isoformat(), FieldType.DATE, date_order=order) == d

    @given(d=st.dates(min_value=date(1000, 1, 1)), sep=st.sampled_from(["/", "-", ".", " "]))
    def test_dmy_and_mdy_renderings_parse_back_under_their_own_order(
        self, d: date, sep: str
    ) -> None:
        dmy = f"{d.day:02d}{sep}{d.month:02d}{sep}{d.year:04d}"
        mdy = f"{d.month:02d}{sep}{d.day:02d}{sep}{d.year:04d}"
        assert normalise(dmy, FieldType.DATE, date_order="DMY") == d
        assert normalise(mdy, FieldType.DATE, date_order="MDY") == d

    @given(d=st.dates(min_value=date(1000, 1, 1)))
    def test_month_name_forms_parse(self, d: date) -> None:
        long = d.strftime("%d %B %Y")
        us = d.strftime("%B %d, %Y")
        assert normalise(long, FieldType.DATE) == d
        assert normalise(us, FieldType.DATE) == d

    @given(d=st.dates(), sep=st.sampled_from(["/", "-", "."]))
    def test_two_digit_years_are_never_guessed(self, d: date, sep: str) -> None:
        """`03/14/26` could be 1926 or 2026. Inventing a century is confident-wrong."""
        text = f"{d.day:02d}{sep}{d.month:02d}{sep}{d.year % 100:02d}"
        out = normalise(text, FieldType.DATE)
        assert not isinstance(out, date)

    @given(d=st.dates(min_value=date(1000, 1, 1)))
    def test_a_parsed_date_never_equals_its_unparsed_neighbour(self, d: date) -> None:
        assert not values_equal(d.isoformat(), f"{d.isoformat()}x", FieldType.DATE)


# ---------------------------------------------------------------------------------------
# Idempotence
# ---------------------------------------------------------------------------------------


def _norm_kw(locale: str, order: str) -> dict[str, str]:
    return {"locale": locale, "date_order": order}


class TestIdempotence:
    """`normalise(normalise(x)) == normalise(x)`.

    Holds unconditionally for every *parsed* outcome (Decimal, date, bool, ABSENT). For the
    string fall-through it holds except for one documented defect, pinned below as a strict
    xfail so it is tracked rather than forgotten: `_base_clean` matches the absent/bool token
    sets BEFORE `_normalise_string` strips terminal punctuation, so `"None."` normalises to
    the string `"none"`, which on a second pass is ABSENT. The property test excludes exactly
    that class (and nothing else) so it keeps guarding everything around it.
    """

    @given(raw=hostile_text, ftype=st.sampled_from([FieldType.NUMBER, FieldType.MONEY]),
           locale=st.sampled_from(LOCALES))
    def test_numbers(self, raw: str, ftype: FieldType, locale: str) -> None:
        once = normalise(raw, ftype, locale=locale)
        twice = normalise(once, ftype, locale=locale)
        assert twice == once

    @given(d=st.dates(min_value=date(1000, 1, 1)), order=st.sampled_from(DATE_ORDERS),
           render=st.sampled_from(["%Y-%m-%d", "%d/%m/%Y", "%d %B %Y", "%B %d, %Y", "%d.%m.%Y"]))
    def test_parsed_dates(self, d: date, order: str, render: str) -> None:
        raw = d.strftime(render)
        if render in ("%d/%m/%Y", "%d.%m.%Y"):
            order = "DMY"
        once = normalise(raw, FieldType.DATE, date_order=order)
        assert once == d
        assert normalise(once, FieldType.DATE, date_order=order) == once

    @given(raw=st.sampled_from(["true", "Yes", "Y", "1", "T", "FALSE", "no", "n", "0", "f",
                                None, "", "N/A", "-", True, False]))
    def test_parsed_bools(self, raw: object) -> None:
        once = normalise(raw, FieldType.BOOL)
        assert isinstance(once, bool | Absent)
        assert normalise(once, FieldType.BOOL) == once

    @given(raw=hostile_text, ftype=st.sampled_from([FieldType.STRING, FieldType.ENUM]),
           locale=st.sampled_from(LOCALES), order=st.sampled_from(DATE_ORDERS))
    def test_strings(self, raw: str, ftype: FieldType, locale: str, order: str) -> None:
        kw = _norm_kw(locale, order)
        once = normalise(raw, ftype, enum_values=["alpha", "beta"], **kw)
        if isinstance(once, str):
            # The tracked defect: the first pass can leave a bare absent token behind.
            assume(normalise(once) is not ABSENT)
        twice = normalise(once, ftype, enum_values=["alpha", "beta"], **kw)
        assert twice == once

    @given(raw=hostile_text)
    def test_unparsed_dates_stay_put(self, raw: str) -> None:
        once = normalise(raw, FieldType.DATE)
        assume(isinstance(once, str))
        assume(normalise(once) is not ABSENT)
        twice = normalise(once, FieldType.DATE)
        assert twice == once

    @pytest.mark.xfail(
        strict=True,
        reason="src/ledger/normalise.py: _base_clean checks absent/bool tokens before "
        "_normalise_string strips terminal punctuation. normalise('None.') -> 'none' but "
        "normalise('none') -> ABSENT; normalise('Yes.', BOOL) -> 'yes' but normalise('yes', "
        "BOOL) -> True. Consequence: pred 'None.' vs gold 'None' scores WRONG. Tracked "
        "regression; fix belongs in src, not here.",
    )
    @pytest.mark.parametrize(
        ("raw", "ftype"),
        [("None.", FieldType.STRING), ("-.", FieldType.STRING), ("N/A:", FieldType.STRING),
         ("Yes.", FieldType.BOOL), ("no,", FieldType.BOOL)],
    )
    def test_known_non_idempotent_inputs(self, raw: str, ftype: FieldType) -> None:
        once = normalise(raw, ftype)
        assert normalise(once, ftype) == once

    @pytest.mark.xfail(
        strict=True,
        reason="Same root cause as above, seen through the scorer: a trailing full stop on "
        "an absent-token or bool-token prediction is charged as an error.",
    )
    def test_trailing_punctuation_on_a_token_is_charged_to_the_model(self) -> None:
        assert values_equal("None.", "None", FieldType.STRING)
        assert values_equal("Yes.", "Yes", FieldType.BOOL)
