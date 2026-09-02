"""Normalisation — the frozen comparison semantics.

Implements `docs/ACCURACY_SPEC.md` §2, which was written and frozen *before* the first
accuracy measurement. This module is deliberately boring and deliberately strict: it decides
what "equal" means, and every accuracy number the project publishes depends on it.

Two rules that are easy to break and expensive to break:

1. **Scoring is exact.** No fuzzy matching, no edit distance, no OCR tolerance lives here.
   Fuzzy matching exists only in `ledger.anchor`, to *locate* a value on a page, where the
   match quality becomes a confidence signal. Letting fuzziness leak into scoring is the
   standard way document-AI accuracy gets inflated.

2. **The spec hash is derived from the rules, not from this file.** Reformatting the module
   must not change the hash; changing a rule must. See `spec_hash()`.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation, Overflow, Underflow
from enum import StrEnum
from typing import Final

__all__ = [
    "ABSENT",
    "Absent",
    "FieldType",
    "normalise",
    "spec_hash",
    "values_equal",
]


class Absent:
    """The normalised form of "this field has no value".

    A singleton rather than `None` so that "the model returned nothing" and "we have not
    looked yet" cannot be confused -- that confusion is what turns a missing field into a
    silently-wrong one.
    """

    _instance: Absent | None = None

    def __new__(cls) -> Absent:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "ABSENT"

    def __bool__(self) -> bool:
        return False


ABSENT: Final = Absent()


class FieldType(StrEnum):
    STRING = "string"
    NUMBER = "number"
    MONEY = "money"
    DATE = "date"
    ENUM = "enum"
    BOOL = "bool"


# --- §2.2 tokens meaning "absent" -------------------------------------------------------
_ABSENT_TOKENS: Final[frozenset[str]] = frozenset(
    {"", "-", "--", "n/a", "na", "none", "null", "nil", "not present", "not found"}
)

_ZERO_WIDTH: Final = re.compile(r"[​-‏‪-‮﻿]")
_WS: Final = re.compile(r"\s+")

# Currency symbols stripped from money fields before parsing.
#
# `R` is deliberately NOT here. It used to be, for the South African Rand, and it silently
# broke every Indonesian receipt: `Rp. 118.000` had its `R` removed, leaving `p. 118.000`,
# which failed to parse and scored a correctly-read value as WRONG. 47 of 691 gold values on
# CORD were unparseable for this reason. Alphabetic currency prefixes are handled by
# `_CURRENCY_PREFIX` below, which requires a digit to follow and so cannot maul a word.
_CURRENCY_SYMBOLS: Final = "$€£¥₹₽₩฿₪₺₦₫"
_CURRENCY_CODES: Final[frozenset[str]] = frozenset(
    {"usd", "eur", "gbp", "jpy", "inr", "cad", "aud", "chf", "cny", "sek", "nok",
     "pkr", "aed", "sar", "zar", "sgd", "hkd", "nzd", "rub", "try", "krw", "idr", "thb",
     "rp", "r", "rs", "kr", "zl", "ft", "lei", "php", "myr", "vnd", "twd", "ils", "egp"}
)

# A currency written as letters immediately before the amount: `Rp. 118.000`, `Rs 40`,
# `USD1,234`. Only stripped when a digit or an opening bracket follows, so ordinary words are
# never touched.
_CURRENCY_PREFIX: Final = re.compile(r"^([A-Za-z]{1,3})\s*\.?\s*(?=[\d(])")

# A quantity written with its multiplier token: `1 x`, `x1`, `2X`, `3 x`. Extremely common on
# receipts, and the token carries no numeric information -- it says "times", which the column
# already means. Scoring charged the extractor for this: it read `1` correctly and CORD's gold
# said `1 x`, so 32 of 55 line-item cell errors on the CORD test split were the SCORER failing
# to parse, not the model failing to read. That is the same defect class as the Rupiah gold
# values the scorer could not parse.
#
# Deliberately anchored to the ends and required to be adjacent to digits, so it cannot touch
# an interior `x` -- `2 x 4` stays unparseable rather than silently becoming 24.
_MULTIPLIER_TOKEN: Final = re.compile(r"^\s*[xX]\s*(?=\d)|(?<=\d)\s*[xX]\s*$")

# `@` as an at-price marker: `@21,000`. Only ever leading, only ever when a digit follows.
_AT_PRICE_PREFIX: Final = re.compile(r"^\s*@\s*(?=[\d(])")

_TERMINAL_PUNCT: Final = ".,;:"

# Currencies with no circulating sub-unit, where a 3-digit tail after ANY separator is a
# thousands group rather than a fraction. Indonesian Rupiah is the case that forced this:
# CORD receipts use `.` and `,` interchangeably for thousands within the same corpus.
_NO_MINOR_UNIT_LOCALES: Final[frozenset[str]] = frozenset({"id", "vi", "kr", "ko", "ja", "cl"})

# Largest power of ten a document value may plausibly carry. A quantity or an
# amount beyond 1e30 is a misread, not a number, and accepting it would let a
# garbage value pass every downstream numeric check.
MAX_MAGNITUDE_EXPONENT: Final = 30

_DATE_SEP: Final = re.compile(r"[/\-.\s]+")
_MONTH_NAMES: Final[dict[str, int]] = {
    m: i
    for i, names in enumerate(
        [
            ("jan", "january"), ("feb", "february"), ("mar", "march"),
            ("apr", "april"), ("may",), ("jun", "june"),
            ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
            ("oct", "october"), ("nov", "november"), ("dec", "december"),
        ],
        start=1,
    )
    for m in names
}


def _base_clean(raw: object) -> str | Absent:
    """§2.1 and §2.2: unicode normalise, collapse whitespace, map absent tokens."""
    if raw is None or isinstance(raw, Absent):
        return ABSENT
    if isinstance(raw, bool):
        return "true" if raw else "false"
    text = raw if isinstance(raw, str) else str(raw)
    text = unicodedata.normalize("NFKC", text)
    text = _ZERO_WIDTH.sub("", text)
    text = _WS.sub(" ", text).strip()
    # Match the absent tokens both as written and with terminal punctuation stripped. A
    # model that answers `None.` or `N/A:` has answered "absent" -- the trailing period is a
    # sentence-ending habit, not information. Before this check ran only on the raw token,
    # `None.` normalised to the STRING "none" while `None` normalised to ABSENT, so a
    # prediction of `None.` against a gold of `None` was scored WRONG: an instrument charging
    # the model for a full stop. Found by a property test (idempotence of normalise).
    low = text.casefold()
    if low in _ABSENT_TOKENS or low.strip(_TERMINAL_PUNCT).strip() in _ABSENT_TOKENS:
        return ABSENT
    return text


def _strip_currency(text: str) -> str:
    out = _AT_PRICE_PREFIX.sub("", text)
    out = _MULTIPLIER_TOKEN.sub("", out)
    for sym in _CURRENCY_SYMBOLS:
        out = out.replace(sym, "")

    # A letter prefix glued to the amount, e.g. `Rp.118.000`. Checked against the known-code
    # set so an unrecognised prefix is left alone rather than silently truncating the value.
    match = _CURRENCY_PREFIX.match(out.strip())
    if match and match.group(1).casefold() in _CURRENCY_CODES:
        out = out.strip()[match.end():]

    # A leading or trailing code separated by whitespace: `EUR 1.234,50`, `1234.50 USD`.
    #
    # ONLY at the ends. Stripping a code token wherever it appeared corrupted real strings
    # into plausible wrong numbers -- `1 kr 50` (one krona fifty) became 150, `40 rs 50`
    # became 4050, `6 ft 2` became 62. A code sitting BETWEEN two numbers is a unit
    # separator, not a prefix, and removing it silently concatenates the digits either side.
    parts = out.split()
    while parts and parts[0].casefold().strip(_TERMINAL_PUNCT) in _CURRENCY_CODES:
        parts.pop(0)
    while parts and parts[-1].casefold().strip(_TERMINAL_PUNCT) in _CURRENCY_CODES:
        parts.pop()
    # Anything left with an interior code is ambiguous by construction; leave it whole and
    # let the parser fail rather than invent a number from the pieces.
    return " ".join(parts).strip()


def _normalise_number(text: str, *, locale: str) -> Decimal | Absent:
    """§2.3. Returns a Decimal, or ABSENT when the text carries no parseable number.

    Handles the grouping-vs-decimal ambiguity explicitly rather than hoping: `1.234` is
    1234 under `de` and 1.234 under `en`. Guessing here silently corrupts money by 1000x.
    """
    # NBSP and narrow-NBSP are common thousands separators in European invoices.
    body = _strip_currency(text).replace(" ", "").replace(" ", "")

    negative = False
    if body.startswith("(") and body.endswith(")"):  # accounting negatives
        negative, body = True, body[1:-1]
    if body.startswith("-"):
        negative, body = True, body[1:]
    elif body.startswith("+"):
        body = body[1:]

    body = body.rstrip("%")
    if not body or not any(ch.isdigit() for ch in body):
        return ABSENT

    has_comma, has_dot, has_apos = "," in body, "." in body, "'" in body
    body = body.replace("'", "") if has_apos else body

    if has_comma and has_dot:
        # Whichever separator appears last is the decimal point.
        decimal_sep = "," if body.rfind(",") > body.rfind(".") else "."
        group_sep = "." if decimal_sep == "," else ","
        body = body.replace(group_sep, "").replace(decimal_sep, ".")
    elif has_comma or has_dot:
        sep = "," if has_comma else "."
        tail = body.rsplit(sep, 1)[1]
        head = body.rsplit(sep, 1)[0]
        multiple = body.count(sep) > 1
        # A 3-digit tail is grouping only when it is unambiguous: either the separator
        # repeats (1.234.567) or the locale says that separator groups.
        #
        # NO_MINOR_UNIT locales are the exception and they need one: Indonesian receipts
        # write `118.000` and `111,000` interchangeably, both meaning 118000 and 111000.
        # Under `de` the comma form parsed as 111, and under `en` the dot form would parse
        # as 118 -- either way a thousand-fold error on real money, scored as the model's
        # mistake. Where the currency has no circulating sub-unit, a 3-digit tail is
        # grouping whichever separator produced it.
        lang = locale.lower()
        if lang.split("-")[0] in _NO_MINOR_UNIT_LOCALES:
            groups = len(tail) == 3 and tail.isdigit() and bool(head)
        else:
            locale_group_sep = "." if lang.startswith("de") else ","
            groups = (
                len(tail) == 3 and tail.isdigit() and sep == locale_group_sep and bool(head)
            )

        body = body.replace(sep, "") if (multiple or groups) else body.replace(sep, ".")

    try:
        value = Decimal(body)
        if negative:
            value = -value
        # `normalize()` can raise Overflow/Underflow on absurd exponents -- a vision model
        # misreading a smudged page really does occasionally emit something like `1e1000000`,
        # and an uncaught arithmetic error there would kill a whole benchmark document.
        # Anything outside a plausible magnitude for a document value is not a number we
        # should be silently rounding: treat it as unparseable.
        if value.is_finite() and abs(value.adjusted()) > MAX_MAGNITUDE_EXPONENT:
            return ABSENT
        return value.normalize() + Decimal(0)  # drop trailing zeros, keep 0 as 0 not 0E+1
    except (InvalidOperation, Overflow, Underflow, ValueError):
        return ABSENT


def _normalise_date(text: str, *, date_order: str) -> date | str:
    """§2.4. ISO date, or the cleaned string when unparseable.

    Two-digit years are NOT guessed: `03/14/26` could be 1926 or 2026 and inventing a
    century is exactly the kind of confident-wrong this project exists to avoid.
    """
    body = text.strip().strip(_TERMINAL_PUNCT)

    # Month-name forms: "14 March 2026", "March 14, 2026".
    tokens = [t for t in re.split(r"[\s,]+", body.casefold()) if t]
    month_from_name: int | None = None
    numeric: list[str] = []
    for tok in tokens:
        stripped = tok.strip(_TERMINAL_PUNCT)
        if stripped in _MONTH_NAMES and month_from_name is None:
            month_from_name = _MONTH_NAMES[stripped]
        elif stripped.isdigit():
            numeric.append(stripped)
        elif re.fullmatch(r"\d+(st|nd|rd|th)", stripped):
            numeric.append(re.sub(r"(st|nd|rd|th)$", "", stripped))

    if month_from_name is not None and len(numeric) == 2:
        day_s, year_s = (numeric if len(numeric[1]) == 4 else [numeric[1], numeric[0]])
        if len(year_s) == 4:
            built = _build_date(int(year_s), month_from_name, int(day_s))
            if built is not None:
                return built
        return body

    parts = [p for p in _DATE_SEP.split(body) if p]
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return body

    a, b, c = parts
    if len(a) == 4:  # unambiguous ISO-ish prefix
        y, m, d = int(a), int(b), int(c)
    elif len(c) == 4:
        if date_order.upper() == "MDY":
            m, d = int(a), int(b)
        else:
            d, m = int(a), int(b)
        y = int(c)
    else:
        return body  # two-digit year: refuse to guess the century

    built = _build_date(y, m, d)
    return built if built is not None else body


def _build_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _normalise_string(text: str) -> str:
    return _WS.sub(" ", text.strip().strip(_TERMINAL_PUNCT)).strip().casefold()


def normalise(
    raw: object,
    field_type: FieldType | str = FieldType.STRING,
    *,
    locale: str = "en",
    date_order: str = "DMY",
    enum_values: list[str] | None = None,
) -> object:
    """Normalise a raw value to its canonical comparable form (ACCURACY_SPEC §2).

    Returns `ABSENT`, a `Decimal`, a `date`, a `bool`, or a `str`. Applied identically to
    predictions, gold values, and anchor matching -- one definition of equality, so scoring
    and anchoring can never disagree about what counts as the same value.
    """
    ftype = FieldType(field_type) if not isinstance(field_type, FieldType) else field_type

    cleaned = _base_clean(raw)
    if isinstance(cleaned, Absent):
        return ABSENT

    if ftype in (FieldType.NUMBER, FieldType.MONEY):
        return _normalise_number(cleaned, locale=locale)

    if ftype is FieldType.DATE:
        return _normalise_date(cleaned, date_order=date_order)

    if ftype is FieldType.BOOL:
        # `Yes.` / `no,` -- same trailing-punctuation habit as the absent tokens above.
        low = (cleaned.casefold()).strip(_TERMINAL_PUNCT).strip()
        if low in {"true", "yes", "y", "1", "t"}:
            return True
        if low in {"false", "no", "n", "0", "f"}:
            return False
        return _normalise_string(cleaned)

    if ftype is FieldType.ENUM:
        low = _normalise_string(cleaned)
        for candidate in enum_values or []:
            if _normalise_string(candidate) == low:
                return _normalise_string(candidate)
        return low

    return _normalise_string(cleaned)


def values_equal(
    predicted: object,
    gold: object,
    field_type: FieldType | str = FieldType.STRING,
    *,
    locale: str = "en",
    date_order: str = "DMY",
    enum_values: list[str] | None = None,
) -> bool:
    """Exact match under the frozen spec. Two absent values are equal."""
    kwargs = {"locale": locale, "date_order": date_order, "enum_values": enum_values}
    p = normalise(predicted, field_type, **kwargs)  # type: ignore[arg-type]
    g = normalise(gold, field_type, **kwargs)  # type: ignore[arg-type]

    if isinstance(p, Absent) or isinstance(g, Absent):
        return isinstance(p, Absent) and isinstance(g, Absent)
    if isinstance(p, Decimal) and isinstance(g, Decimal):
        return p == g
    if isinstance(p, date) and isinstance(g, date):
        return p == g
    if isinstance(p, date) != isinstance(g, date):
        return False  # a parsed date never equals an unparsed string
    return p == g


# --- spec hash --------------------------------------------------------------------------
# Canonical rule list. Derived from the RULES, not from this file's bytes, so that
# reformatting cannot change the hash but changing a rule must. Every published report
# carries this value; a number computed under a different hash is a different measurement.
def _spec_rules() -> list[str]:
    """The canonical rule list, built at CALL time.

    Deliberately not a module constant. A constant is snapshotted at import, so a change to
    any table it interpolates is invisible until the process restarts -- and an audit showed
    exactly that: two runs under materially different definitions of "equal" published an
    identical hash. Derived from the RULES, never from this file's bytes, so reformatting
    cannot move the hash and changing a rule must.
    """
    return [
        "v1",
        "nfkc; strip-zero-width; collapse-ws; trim",
        f"absent-tokens={sorted(_ABSENT_TOKENS)}",
        f"currency-symbols={sorted(_CURRENCY_SYMBOLS)}",
        f"currency-codes={sorted(_CURRENCY_CODES)}",
        f"no-minor-unit-locales={sorted(_NO_MINOR_UNIT_LOCALES)}",
        "number: strip-currency incl. alphabetic prefixes (Rp./Rs/USD) when a digit follows; "
        "leading @ at-price marker stripped; multiplier token x/X stripped only at the ends "
        "and only adjacent to digits (`1 x`, `x1`), never interior; "
        "codes stripped only at the ends, never between numbers; grouping-vs-decimal by "
        "last-separator then locale; no-minor-unit locales treat any 3-digit tail as "
        "grouping; accounting-parens negative; Decimal exact; trailing zeros dropped; "
        "magnitude beyond 1e30 is unparseable",
        "date: ISO via date_order (default DMY); month names supported; "
        "two-digit years unparseable",
        "string: casefold; strip terminal .,;: ; collapse ws",
        "absent/bool tokens are matched after terminal .,;: are stripped (`None.` is absent, "
        "`Yes.` is true)",
        "enum: casefold exact against declared values",
        "bool: true/yes/y/1/t | false/no/n/0/f",
        "scoring is exact; fuzzy matching lives only in ledger.anchor",
    ]


def spec_hash() -> str:
    """Stable hash of the frozen normalisation rules (ACCURACY_SPEC §2)."""
    payload = json.dumps(_spec_rules(), sort_keys=True, ensure_ascii=True).encode()
    return hashlib.sha256(payload).hexdigest()[:16]
