"""Anchoring -- deterministic provenance, and the strongest hallucination signal we have.

Given a value the model returned and the page evidence it claims to have read, this module
answers: **does that value actually appear on that page?**

Two things fall out of one computation:

* **Provenance** -- page number, character span and bounding box, computed by us and
  therefore not hallucinable. Model-emitted citations came back empty in probing, and even
  when they work they are the model's own claim about itself. This is not.
* **Confidence** -- `match_kind == "absent"` means the value appears nowhere on the page it
  was allegedly read from. That is invention, detected with zero model calls, and it is the
  primary defence against the deadliest failure mode in this product.

Fuzzy matching lives here and **only** here. It is used to *locate* a value and to grade how
cleanly it was found; it never decides whether an extraction is correct. Scoring stays exact
(`ledger.normalise`). Letting fuzziness cross that line is the standard way document-AI
accuracy gets quietly inflated.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from difflib import SequenceMatcher
from itertools import pairwise
from typing import TYPE_CHECKING, Any, Literal

from ledger.normalise import Absent, FieldType, normalise

if TYPE_CHECKING:
    from ledger.ingest import PageEvidence, Token

__all__ = ["Anchor", "MatchKind", "anchor_value", "match_quality"]

MatchKind = Literal[
    "exact",
    "normalised",
    "fuzzy",
    "absent",              # a VALUE was returned that appears nowhere -> invention
    "null_corroborated",   # nothing returned, and the field's label is not on the page either
    "null_contradicted",   # nothing returned, but the field's label IS on the page -> a miss
    "null_unverified",     # nothing returned and we had no labels to check it against
    "no_text",             # we could not look
]

# A fuzzy match below this similarity is not evidence of anything.
FUZZY_THRESHOLD = 0.85
# Longest token span considered when looking for a multi-word value.
MAX_NGRAM = 8
MAX_NGRAM_TEXT_ONLY = 4

_STRENGTH: dict[MatchKind, float] = {
    "exact": 1.0,
    "normalised": 0.9,
    # Returning nothing for a field whose label does not appear on the page is a CORRECT
    # answer, and a well-corroborated one. Scoring it like an invention -- which an earlier
    # version did -- makes correct absence handling unacceptable, which in turn crushes
    # document straight-through on any schema with optional fields.
    "null_corroborated": 0.88,
    "fuzzy": 0.55,
    # No aliases configured, so the absence could not actually be checked. This must NOT
    # score like a corroborated null: doing so meant a schema with no aliases confidently
    # accepted every missed field.
    "null_unverified": 0.40,
    "no_text": 0.35,        # we could not check: neither evidence for nor against
    "null_contradicted": 0.15,  # the label is right there and nothing was returned
    "absent": 0.0,          # a value was returned that is on no page we could read
}


@dataclass(frozen=True)
class Anchor:
    """Where a value was found, and how convincingly."""

    match_kind: MatchKind
    page_number: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    similarity: float = 0.0
    occurrences: int = 0
    context: str = ""
    # Set when the located value sits closer to a DIFFERENT field's label than to its own.
    # Presence on the page is not provenance: a subtotal read as the total, or a due date
    # read as the invoice date, is present, unique, exactly matched -- and wrong.
    label_conflict: str | None = None
    # No occurrence of the value sits under a label this field recognises, and none sits
    # under another declared field's label either. Weaker than a conflict -- an absence of
    # positive placement evidence, not evidence of misplacement -- so it damps the score
    # rather than overriding the decision.
    ambiguous_placement: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def found(self) -> bool:
        return self.match_kind in {"exact", "normalised", "fuzzy"}

    @property
    def is_invention_signal(self) -> bool:
        """A returned value appears nowhere on a page whose text we could actually read."""
        return self.match_kind == "absent"

    @property
    def is_miss_signal(self) -> bool:
        """Nothing was returned, but the field's own label is printed on the page."""
        return self.match_kind == "null_contradicted"

    @property
    def is_unverifiable(self) -> bool:
        """We had no way to check this value against the page at all."""
        return self.match_kind in {"no_text", "null_unverified"}

    @property
    def is_wrong_field_signal(self) -> bool:
        """Located, but under someone else's label."""
        return self.label_conflict is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "match_kind": self.match_kind,
            "page_number": self.page_number,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "bbox": list(self.bbox) if self.bbox else None,
            "similarity": round(self.similarity, 4),
            "occurrences": self.occurrences,
            "context": self.context,
            "label_conflict": self.label_conflict,
            "ambiguous_placement": self.ambiguous_placement,
        }


def match_quality(anchor: Anchor) -> float:
    """Continuous anchor quality in [0, 1] -- a confidence feature, not a verdict.

    Continuity matters: a discrete signal collapses the fused score onto a handful of tied
    values, which destroys threshold calibration *without raising an error*. So strength is
    blended with similarity and damped by ambiguity rather than returned as a category.

    Ambiguity damping: a value found in twelve places on the page (`0.00`, a repeated date)
    is much weaker evidence than one found once, because "it appears somewhere" stops
    discriminating.

    Label conflict overrides everything: a value sitting under a different field's label is
    not evidence for this field at all, however exactly it matched.
    """
    base = _STRENGTH[anchor.match_kind]
    if not anchor.found:
        return base

    if anchor.label_conflict is not None:
        # Located, but under another field's label. Presence proves the string is on the
        # page; it says nothing about whether it is THIS field's value, and the adjacent
        # competing label is positive evidence that it is not. This is the wrong-field read
        # -- exact, unique, and wrong -- so it must score below anything acceptable.
        return 0.12

    if anchor.match_kind == "fuzzy":
        # Similarity is >= FUZZY_THRESHOLD by construction, so blending it in would push a
        # fuzzy match ABOVE its own base strength -- the opposite of the intent. Instead,
        # scale within the band: a match sitting exactly at the threshold is barely evidence,
        # and only a near-perfect one approaches the full fuzzy strength.
        headroom = (anchor.similarity - FUZZY_THRESHOLD) / (1.0 - FUZZY_THRESHOLD)
        blended = base * (0.6 + 0.4 * max(0.0, min(1.0, headroom)))
    else:
        blended = base * (0.85 + 0.15 * anchor.similarity)

    if anchor.occurrences > 1:
        # Halve the *shortfall from certainty* growth: 1 occurrence keeps full strength,
        # many occurrences decay smoothly towards ~0.6 of it rather than falling off a cliff.
        blended *= 1.0 / (1.0 + 0.12 * (anchor.occurrences - 1))
    if anchor.ambiguous_placement:
        # Never once under a label this field recognises. Presence has stopped being
        # evidence: the string is as consistent with a neighbouring quantity as with this
        # one. Damped below the weak-anchor threshold on purpose, so the decision layer
        # routes it to review -- accepting a value nothing confirms is the failure this
        # product exists to prevent, and a correct value sent to review costs far less.
        blended *= 0.30
    return max(0.0, min(1.0, blended))


# --- text helpers -----------------------------------------------------------------------

_WS = re.compile(r"\s+")


def _squash(text: str) -> str:
    return _WS.sub(" ", text).strip().casefold()


def _bbox_for_tokens(tokens: list[Token]) -> tuple[float, float, float, float] | None:
    if not tokens:
        return None
    return (
        min(t.x0 for t in tokens),
        min(t.top for t in tokens),
        max(t.x1 for t in tokens),
        max(t.bottom for t in tokens),
    )


def _context(text: str, start: int, end: int, window: int = 40) -> str:
    lo = max(0, start - window)
    hi = min(len(text), end + window)
    return _WS.sub(" ", text[lo:hi]).strip()


def _adjacent(prev: Token, tok: Token) -> bool:
    """Same line and no more than a couple of glyph-heights of horizontal gap.

    Token order is reading order, and reading order alone let a run be assembled from the
    tail of one line and the head of the next -- or from two table cells a column apart --
    so that a value which appears NOWHERE on the page was "found" by concatenation. A run
    is provenance only when a reader would see its tokens as one printed thing.
    """
    height = max(prev.bottom - prev.top, tok.bottom - tok.top, 1.0)
    same_line = abs(tok.top - prev.top) <= 0.6 * height
    gap = tok.x0 - prev.x1
    return same_line and -0.5 * height <= gap <= 2.0 * height


def _ngrams(tokens: list[Token], max_n: int = MAX_NGRAM) -> list[tuple[list[Token], str]]:
    """Token runs (shortest first) and their joined text, over ADJACENT tokens only."""
    out: list[tuple[list[Token], str]] = []
    for n in range(1, max_n + 1):
        for i in range(len(tokens) - n + 1):
            run = tokens[i : i + n]
            if n > 1 and not all(_adjacent(a, b) for a, b in pairwise(run)):
                continue
            out.append((run, " ".join(t.text for t in run)))
    return out


# --- the matcher ------------------------------------------------------------------------


def anchor_value(
    value: object,
    pages: list[PageEvidence],
    *,
    field_type: FieldType | str = FieldType.STRING,
    locale: str = "en",
    date_order: str = "DMY",
    enum_values: list[str] | None = None,
    preferred_page: int | None = None,
    labels: Sequence[str] | None = None,
    competing_labels: Sequence[str] | None = None,
) -> Anchor:
    """Locate `value` in the page evidence.

    Search order is strongest-first, and stops as soon as a tier matches, so the reported
    `match_kind` is always the best available explanation for where the value came from.

    Returns `no_text` -- not `absent` -- when no page had readable text. The distinction is
    load-bearing: "we looked and it is not there" is evidence of invention, while "we could
    not look" is merely absence of evidence, and conflating them would punish every scanned
    document for a limitation of our own pipeline.
    """
    searchable = [p for p in pages if p.has_text]

    norm_target = normalise(
        value, field_type, locale=locale, date_order=date_order, enum_values=enum_values
    )
    if isinstance(norm_target, Absent):
        # Nothing was returned. That is a real answer, so check it rather than shrugging:
        # if the field's own label is printed on the page, returning nothing is probably a
        # miss; if the label is absent too, the null is corroborated.
        if not searchable:
            return Anchor(match_kind="no_text", meta={"reason": "no_page_had_readable_text"})
        return _check_absence(searchable, labels or [])

    if not searchable:
        return Anchor(match_kind="no_text", meta={"reason": "no_page_had_readable_text"})

    ordered = _page_order(searchable, preferred_page)
    raw = str(value)

    for tier in (_try_exact, _try_normalised, _try_fuzzy):
        for page in ordered:
            hit = tier(
                raw,
                norm_target,
                page,
                field_type=field_type,
                locale=locale,
                date_order=date_order,
                enum_values=enum_values,
            )
            if hit is None:
                continue
            # Presence established. Now ask the harder question: is it under the RIGHT label?
            if labels or competing_labels:
                # Check the text AS PRINTED. A normalised hit found `1,140.00` for a model
                # value of `1140.00`; searching the page for the model's spelling found no
                # line at all, so the wrong-field read under `Subtotal:` sailed through.
                printed = str(hit.meta.get("matched_text") or raw)
                conflict, ambiguous = _detect_label_conflict_by_line(
                    page.text, printed, labels or [], competing_labels or []
                )
                if conflict is not None:
                    return replace(hit, label_conflict=conflict)
                if ambiguous:
                    return replace(hit, ambiguous_placement=True)
            return hit

    return Anchor(match_kind="absent", occurrences=0,
                  meta={"pages_searched": [p.page_number for p in searchable]})


LABEL_LOOKBACK_CHARS = 70
# A label only "owns" the value printed immediately after it. Beyond this gap the two are
# just near each other on the page, which proves nothing -- and flagging on mere proximity
# produced false positives on any schema whose aliases did not happen to cover the exact
# wording the supplier used.
MAX_LABEL_ADJACENCY_CHARS = 25



def _line_labels_for(page_text: str, value: str) -> list[str | None]:
    """The label printed before this value, once per line the value appears on.

    Works on the RAW text rather than the whitespace-collapsed form, because a document's
    line structure is exactly what says which label owns which value. Collapsing newlines
    first made a regex swallow the preceding line's words, so `Subtotal: 1,140.00` on its own
    line looked like the label `acme supplies ltd invoice no ... subtotal`.

    `None` in the returned list means the value appeared on that line with nothing
    label-like before it -- a table row, typically.
    """
    needle = _squash(value)
    if not needle:
        return []

    out: list[str | None] = []
    for line in page_text.splitlines():
        squashed_line = _squash(line)
        pos = squashed_line.find(needle)
        if pos == -1:
            continue
        prefix = squashed_line[:pos].strip()
        if prefix.endswith(":"):
            prefix = prefix[:-1].strip()
        # A run of digits in the prefix means we are inside a table row, not after a label.
        out.append(prefix if prefix and not any(c.isdigit() for c in prefix) else None)
    return out


# Tokens that may follow an alias without changing WHICH field is meant. `VAT` and `VAT 20%`
# are the same field; `Total` and `Total Discount` are not. The list is deliberately tiny --
# anything not on it is treated as naming a different quantity.
_LABEL_QUALIFIERS: frozenset[str] = frozenset({
    "incl", "incl.", "including", "excl", "excl.", "excluding", "inc", "exc", "net",
    "gross", "amount", "amt", "due", "payable", "price", "value", "total",
})


def _is_qualifier(token: str) -> bool:
    """A trailing token that narrows an alias rather than renaming it."""
    if token in _LABEL_QUALIFIERS:
        return True
    # Rates and figures: `20%`, `(10%)`, `2026`.
    stripped = token.strip("()%:").replace(".", "").replace(",", "")
    return bool(stripped) and stripped.isdigit()


def _owns_label(own_labels: Sequence[str], printed: str) -> bool:
    """Would one of this field's labels account for the printed one?

    The word-prefix rule used to be unconditional, and it was the single worst defect in the
    product. `configs/cord_receipt.json` gives `total_price` the alias `Total`; unconditional
    prefixing meant that alias OWNED a printed `Total Discount`, so a receipt reading
    `Total Discount 5.000 / Total Bayar 48.000` had the discount accepted as the invoice
    total at confidence 0.98, straight-through. The one defence written to catch exactly that
    stayed silent because the wrong line's label began with a listed alias.

    A prefix now only counts when every token it adds is a **qualifier** -- something that
    narrows the same quantity (`VAT` -> `VAT 20%`) rather than naming a different one
    (`Total` -> `Total Discount`).

    Reverse containment (`printed_key in key`) is gone too. It let an alias of
    `total amount` own a bare printed `Amount`, which is the same failure wearing the other
    direction. A schema that needs `Amount` should say so; that is what aliases are for.
    """
    printed_key = _squash(printed)
    printed_words = printed_key.split()
    for label in own_labels:
        key = _squash(label)
        if len(key) < 3:
            continue
        if key == printed_key:
            return True
        key_words = key.split()
        extends_alias = (
            len(printed_words) > len(key_words)
            and printed_words[: len(key_words)] == key_words
        )
        if extends_alias and all(
            _is_qualifier(tok) for tok in printed_words[len(key_words):]
        ):
            return True
    return False


def _detect_label_conflict_by_line(
    page_text: str,
    value: str,
    own_labels: Sequence[str],
    competing_labels: Sequence[str],
) -> tuple[str | None, bool]:
    """(conflicting label, placement_is_unconfirmed) for a value across the whole page.

    Three outcomes, in decreasing strength of evidence:

    * **Conflict** -- no occurrence sits under one of this field's labels, and at least one
      sits under a label belonging to a *different declared field*. That is positive evidence
      of a misread, and the caller overrides the decision.
    * **Unconfirmed** -- the value only ever appears under labels we do not recognise. We
      cannot say it is the wrong field, only that nothing confirms it is the right one. The
      caller damps the score instead of asserting a misread.
    * **Clear** -- some occurrence sits under one of this field's own labels.

    The previous version collapsed the middle case into the first via
    `len(lab.split()) <= 4`, which accepted *any* short non-numeric prefix as a "foreign
    label". A correct total printed under `Amount Due:` was declared a probable wrong-field
    read and forced to review. That is the same false-positive class the adjacency comment
    above says was removed, returning through a different door.
    """
    labels = _line_labels_for(page_text, value)
    if not labels:
        return None, False

    named = [lab for lab in labels if lab]
    if any(_owns_label(own_labels, lab) for lab in named):
        return None, False

    # Positive evidence of misattribution: the label belongs to another declared field.
    for lab in named:
        if competing_labels and _owns_label(list(competing_labels), lab):
            return lab, False

    if named:
        # Printed under something, but nothing we can identify. Not a misread claim.
        return None, True

    # Only ever in unlabelled positions (a bare table row). A single such occurrence is
    # common and uninformative; several mean "it appears somewhere" has stopped saying much.
    return None, len(labels) > 1


def _check_absence(pages: list[PageEvidence], labels: Sequence[str]) -> Anchor:
    """Corroborate a returned null by looking for the field's label on the page.

    Symmetry with the presence check: "the model returned nothing" is only good news if the
    document does not visibly offer that field. With no labels configured we cannot check,
    so the null is corroborated by default -- being unable to check must not be scored as a
    failure (the same reasoning as `no_text`).
    """
    if not labels:
        # Cannot check. Scoring this as a corroborated null is what made a schema with no
        # aliases accept every missed field with confidence.
        return Anchor(match_kind="null_unverified", similarity=1.0,
                      meta={"reason": "no_labels_configured"})

    for page in pages:
        hay = _squash(page.text)
        for label in labels:
            needle = _squash(label)
            if len(needle) < 3 or needle not in hay:
                continue
            start = hay.find(needle)
            # A label followed by nothing but whitespace or another label is not an offer of
            # a value; require some content after it on the same line.
            tail = hay[start + len(needle) : start + len(needle) + 40]
            if tail.strip(" :\t-"):
                return Anchor(
                    match_kind="null_contradicted",
                    page_number=page.page_number,
                    char_start=start,
                    char_end=start + len(needle),
                    similarity=1.0,
                    occurrences=1,
                    context=_context(hay, start, start + len(needle)),
                    meta={"label_found": label},
                )

    return Anchor(match_kind="null_corroborated", similarity=1.0,
                  meta={"labels_checked": list(labels)})


def _page_order(pages: list[PageEvidence], preferred: int | None) -> list[PageEvidence]:
    if preferred is None:
        return pages
    return sorted(pages, key=lambda p: (p.page_number != preferred, p.page_number))


def _inside_number(hay: str, i: int, needle: str) -> bool:
    """`needle` at offset `i` continues a digit run through a thousands/decimal separator."""
    j = i + len(needle)
    if needle[0].isdigit() and i >= 2 and hay[i - 1] in ",." and hay[i - 2].isdigit():
        return True
    return bool(
        needle[-1].isdigit() and j + 1 < len(hay) and hay[j] in ",." and hay[j + 1].isdigit()
    )


def _bounded_occurrences(hay: str, needle: str) -> list[int]:
    """Offsets where `needle` occurs as a whole token, not as a fragment of a longer one.

    `123` inside `5123`, or `368.00` inside `1,368.00`, is not the value on the page: it is a
    different number that happens to contain these digits. The old `needle in hay` accepted
    both, and an exact-tier hit is the strongest provenance the engine can assert.
    """
    if not needle:
        return []
    out: list[int] = []
    i = hay.find(needle)
    while i != -1:
        j = i + len(needle)
        before = hay[i - 1] if i > 0 else " "
        after = hay[j] if j < len(hay) else " "
        glued_before = needle[0].isalnum() and before.isalnum()
        glued_after = needle[-1].isalnum() and after.isalnum()
        if not glued_before and not glued_after and not _inside_number(hay, i, needle):
            out.append(i)
        i = hay.find(needle, i + 1)
    return out


def _try_exact(
    raw: str,
    norm_target: object,
    page: PageEvidence,
    **_: Any,
) -> Anchor | None:
    """Literal substring, case-insensitively, exactly as the model returned it -- as a whole
    token, never as a fragment of a longer one."""
    hay = _squash(page.text)
    needle = _squash(raw)
    starts = _bounded_occurrences(hay, needle)
    if not starts:
        return None

    occurrences = len(starts)
    start = starts[0]
    tokens = _tokens_covering(page, needle)
    return Anchor(
        match_kind="exact",
        page_number=page.page_number,
        char_start=start,
        char_end=start + len(needle),
        bbox=_bbox_for_tokens(tokens),
        similarity=1.0,
        occurrences=occurrences,
        context=_context(hay, start, start + len(needle)),
    )


def _try_normalised(
    raw: str,
    norm_target: object,
    page: PageEvidence,
    *,
    field_type: FieldType | str = FieldType.STRING,
    locale: str = "en",
    date_order: str = "DMY",
    enum_values: list[str] | None = None,
) -> Anchor | None:
    """Match after normalisation -- `1,368.00` on the page vs `1368.00` from the model.

    This tier is why a correctly-read money field does not get flagged as invention merely
    because the model dropped a thousands separator.
    """
    if not page.tokens:
        return _normalised_via_text(raw, norm_target, page, field_type=field_type,
                                    locale=locale, date_order=date_order,
                                    enum_values=enum_values)

    matches: list[tuple[list[Token], str]] = []
    for run, joined in _ngrams(page.tokens):
        candidate = normalise(
            joined, field_type, locale=locale, date_order=date_order, enum_values=enum_values
        )
        if isinstance(candidate, Absent):
            continue
        if _equal_normalised(candidate, norm_target):
            matches.append((run, joined))

    if not matches:
        return None

    # Prefer the shortest run: "1,368.00" beats "TOTAL DUE: 1,368.00" as a value location.
    matches.sort(key=lambda m: (len(m[0]), m[0][0].top, m[0][0].x0))
    run, joined = matches[0]
    hay = _squash(page.text)
    start = hay.find(_squash(joined))
    return Anchor(
        match_kind="normalised",
        page_number=page.page_number,
        char_start=start if start >= 0 else None,
        char_end=(start + len(_squash(joined))) if start >= 0 else None,
        bbox=_bbox_for_tokens(run),
        similarity=1.0,
        occurrences=len({tuple(t.bbox for t in m[0]) for m in matches}),
        context=_context(hay, start, start + len(joined)) if start >= 0 else joined,
        meta={"matched_text": joined},
    )


def _normalised_via_text(
    raw: str,
    norm_target: object,
    page: PageEvidence,
    *,
    field_type: FieldType | str,
    locale: str,
    date_order: str,
    enum_values: list[str] | None,
) -> Anchor | None:
    """Fallback when a page has text but no token boxes (so: no bbox, still real provenance)."""
    # No geometry here, so adjacency cannot be checked; short runs limit how much of a
    # value can be assembled from words that merely follow each other in reading order.
    words = page.text.split()
    for n in range(1, MAX_NGRAM_TEXT_ONLY + 1):
        for i in range(len(words) - n + 1):
            joined = " ".join(words[i : i + n])
            candidate = normalise(
                joined, field_type, locale=locale, date_order=date_order,
                enum_values=enum_values,
            )
            if isinstance(candidate, Absent):
                continue
            if _equal_normalised(candidate, norm_target):
                hay = _squash(page.text)
                start = hay.find(_squash(joined))
                return Anchor(
                    match_kind="normalised",
                    page_number=page.page_number,
                    meta={"matched_text": joined},
                    char_start=start if start >= 0 else None,
                    char_end=(start + len(joined)) if start >= 0 else None,
                    similarity=1.0,
                    occurrences=1,
                    context=joined,
                )
    return None


def _try_fuzzy(
    raw: str,
    norm_target: object,
    page: PageEvidence,
    **_: Any,
) -> Anchor | None:
    """Near-miss location -- an OCR slip, a hyphen the model dropped.

    A fuzzy hit is deliberately weak evidence (`_STRENGTH["fuzzy"] == 0.55`): it says the
    value is *probably* on the page, which is a reason to send the field to review, not a
    reason to accept it.
    """
    needle = _squash(raw)
    if len(needle) < 4:
        # Short strings fuzzy-match far too easily; a 2-character near-miss is noise.
        return None

    best_ratio = 0.0
    best_run: list[Token] = []
    best_text = ""

    candidates: list[tuple[list[Token], str]] = (
        _ngrams(page.tokens)
        if page.tokens
        else [([], " ".join(page.text.split()[i : i + n]))
              for n in range(1, MAX_NGRAM + 1)
              for i in range(max(0, len(page.text.split()) - n + 1))]
    )

    for run, joined in candidates:
        squashed = _squash(joined)
        # Cheap length prefilter: a candidate half or double the length cannot clear 0.85.
        if not squashed or not (0.5 <= len(squashed) / len(needle) <= 2.0):
            continue
        ratio = SequenceMatcher(None, needle, squashed).ratio()
        if ratio > best_ratio:
            best_ratio, best_run, best_text = ratio, run, joined

    if best_ratio < FUZZY_THRESHOLD:
        return None

    hay = _squash(page.text)
    start = hay.find(_squash(best_text))
    return Anchor(
        match_kind="fuzzy",
        page_number=page.page_number,
        char_start=start if start >= 0 else None,
        char_end=(start + len(best_text)) if start >= 0 else None,
        bbox=_bbox_for_tokens(best_run),
        similarity=best_ratio,
        occurrences=1,
        context=best_text,
    )


def _equal_normalised(a: object, b: object) -> bool:
    if isinstance(a, Decimal) and isinstance(b, Decimal):
        return a == b
    if isinstance(a, Absent) or isinstance(b, Absent):
        return isinstance(a, Absent) and isinstance(b, Absent)
    return type(a) is type(b) and a == b


def _tokens_covering(page: PageEvidence, needle: str) -> list[Token]:
    """Token run whose joined text contains `needle` -- best effort, for the bounding box."""
    if not page.tokens:
        return []
    for run, joined in _ngrams(page.tokens):
        if _bounded_occurrences(_squash(joined), needle):
            return run
    return []


def spatial_coherence(anchors: list[Anchor]) -> float:
    """How plausibly a group of related fields sits together on the page, in [0, 1].

    Catches the failure that arithmetic validation cannot: subtotal, tax and total that all
    check out numerically because all three were read from the *wrong column*. Values that
    belong to one total block should be near each other; values scattered across pages or
    across the full page height are suspicious even when the sums work.

    Returns 1.0 when there is nothing to compare (fewer than two located anchors) -- absence
    of a signal must not read as a negative signal.
    """
    located = [a for a in anchors if a.found and a.bbox is not None]
    if len(located) < 2:
        return 1.0

    pages = {a.page_number for a in located}
    if len(pages) > 1:
        return 0.3  # related totals split across pages is a genuine red flag

    tops = [a.bbox[1] for a in located if a.bbox]
    lefts = [a.bbox[0] for a in located if a.bbox]
    vertical_spread = max(tops) - min(tops)
    horizontal_spread = max(lefts) - min(lefts)

    # Normalise against a typical A4 page (595 x 842 pt). A total block spanning more than
    # half the page height is not a block.
    v = max(0.0, 1.0 - vertical_spread / 400.0)
    h = max(0.0, 1.0 - horizontal_spread / 300.0)
    return round(0.6 * v + 0.4 * h, 4)
