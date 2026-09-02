"""Property tests for `ledger.anchor.anchor_value` -- the invention detector.

`match_kind == "absent"` is the strongest hallucination signal the product has, and it is
computed with zero model calls. Two failure directions, both catastrophic in their own way:

* a value that IS printed on the page reported as `absent` -> a correct extraction is
  branded an invention and routed to review (cost, trust);
* a value printed on NO page reported as found -> an invention passes the one check that
  exists to catch it (the deadliest failure the product has).

These tests construct pages whose text is known exactly and assert the verdict from first
principles, across thousands of generated layouts, plus the two bookkeeping invariants the
engine leans on: `no_text` only when nothing could be read, and determinism.
"""

from __future__ import annotations

from hypothesis import assume, given, note
from hypothesis import strategies as st

from ledger.anchor import Anchor, MatchKind, anchor_value, match_quality
from ledger.ingest import PageEvidence, Token
from ledger.normalise import ABSENT, FieldType, normalise

# Two disjoint alphabets. A value spelled from `FOREIGN` can share no character with a page
# spelled from `PAGE_ALPHA`, so substring, normalised and fuzzy matching are all impossible.
PAGE_ALPHA = "abcdefghijklm"
FOREIGN = "nopqrstuvwxyz"

word = st.text(alphabet=PAGE_ALPHA, min_size=1, max_size=8)
words = st.lists(word, min_size=1, max_size=25)
foreign_word = st.text(alphabet=FOREIGN, min_size=1, max_size=8)

# `_try_fuzzy` refuses needles shorter than 4 chars, and the exact tier squashes case, so
# the value strategies keep every value long enough for all three tiers to be in play.
kinds: list[MatchKind] = [
    "exact", "normalised", "fuzzy", "absent", "null_corroborated", "null_contradicted",
    "null_unverified", "no_text",
]


# A page must hold USABLE text to be searchable (ingest.usable_text): one stray glyph is not
# a text layer. Non-blank pages get a header line spelled from a third alphabet that shares
# no character with PAGE_ALPHA or FOREIGN, so it can neither hide nor fake a match.
PREAMBLE = "ΑΒΓΔ ΕΖΗΘ ΙΚΛΜ ΝΞΟΠ"


def _page(text: str, page_number: int = 1, *, tokens: bool = True,
          layer: str = "native") -> PageEvidence:
    if text.strip():
        text = PREAMBLE + "\n" + text
    toks: list[Token] = []
    if tokens:
        y = 30.0
        for line in text.splitlines():
            x = 40.0
            for w in line.split():
                toks.append(Token(text=w, x0=x, top=y, x1=x + 6 * len(w), bottom=y + 12))
                x += 6 * len(w) + 5
            y += 20.0
    return PageEvidence(page_number=page_number, text=text, tokens=toks, width=595,
                        height=842, text_layer=layer)  # type: ignore[arg-type]


@st.composite
def page_with_value(draw: st.DrawFn) -> tuple[list[PageEvidence], str]:
    """Pages built from random words, and a value that is a contiguous run of them."""
    ws = draw(words)
    n_lines = draw(st.integers(min_value=1, max_value=4))
    # Break the words into lines so the line-based label logic sees realistic structure.
    breaks = sorted(draw(st.lists(st.integers(0, len(ws)), max_size=n_lines - 1)))
    lines, prev = [], 0
    for b in [*breaks, len(ws)]:
        if b > prev:
            lines.append(" ".join(ws[prev:b]))
        prev = b
    text = "\n".join(lines)

    start = draw(st.integers(min_value=0, max_value=len(ws) - 1))
    length = draw(st.integers(min_value=1, max_value=min(4, len(ws) - start)))
    run = ws[start:start + length]
    # Only claim "on the page" when the run does not straddle a line break: the value the
    # model returns is one line of print, and a straddling run is not exact text anyway.
    assume(" ".join(run) in " ".join(text.replace("\n", " ").split()))
    value = " ".join(run)
    pages = [_page(text, tokens=draw(st.booleans()))]
    # Optionally a second page with no text, in either position, to exercise page ordering.
    if draw(st.booleans()):
        blank = _page("", page_number=2, layer="none")
        pages = [blank, *pages] if draw(st.booleans()) else [*pages, blank]
        for i, p in enumerate(pages, start=1):
            p.page_number = i
    return pages, value


class TestPresenceIsNeverCalledAbsent:
    @given(data=page_with_value())
    def test_a_value_printed_on_the_page_is_never_absent(
        self, data: tuple[list[PageEvidence], str]
    ) -> None:
        pages, value = data
        note(f"value={value!r} pages={[p.text for p in pages]}")
        anchor = anchor_value(value, pages)
        assert anchor.match_kind != "absent"
        if normalise(value) is not ABSENT:
            # It is literally there, so the strongest tier must claim it.
            assert anchor.match_kind == "exact"
            assert anchor.found
            assert anchor.page_number is not None
            assert anchor.occurrences >= 1
            assert anchor.similarity == 1.0

    @given(data=page_with_value(), case=st.sampled_from([str.upper, str.title, str.lower]))
    def test_case_is_not_evidence_of_absence(
        self, data: tuple[list[PageEvidence], str], case: object
    ) -> None:
        pages, value = data
        assert anchor_value(case(value), pages).match_kind != "absent"  # type: ignore[operator]

    @given(data=page_with_value(), padding=st.sampled_from([" ", "  ", "\t", "\n"]))
    def test_whitespace_is_not_evidence_of_absence(
        self, data: tuple[list[PageEvidence], str], padding: str
    ) -> None:
        pages, value = data
        assert anchor_value(f"{padding}{value}{padding}", pages).match_kind != "absent"

    @given(data=page_with_value())
    def test_the_reported_span_actually_contains_the_value(
        self, data: tuple[list[PageEvidence], str]
    ) -> None:
        """Provenance must be reconstructible: the char span must point at the value."""
        pages, value = data
        anchor = anchor_value(value, pages)
        if anchor.match_kind == "exact":
            assert anchor.char_start is not None and anchor.char_end is not None
            page = next(p for p in pages if p.page_number == anchor.page_number)
            hay = " ".join(page.text.split()).casefold()
            assert hay[anchor.char_start:anchor.char_end] == " ".join(value.split()).casefold()


class TestAbsenceIsNeverCalledPresent:
    @given(ws=words, value=st.lists(foreign_word, min_size=1, max_size=3).map(" ".join))
    def test_a_value_on_no_page_is_never_found(self, ws: list[str], value: str) -> None:
        pages = [_page(" ".join(ws))]
        anchor = anchor_value(value, pages)
        assert anchor.match_kind not in {"exact", "normalised", "fuzzy"}
        assert not anchor.found
        if normalise(value) is not ABSENT:
            # The page had text and the value is not on it: that is exactly `absent`.
            assert anchor.match_kind == "absent"
            assert anchor.is_invention_signal

    @given(ws=words, value=st.lists(foreign_word, min_size=1, max_size=3).map(" ".join),
           n_pages=st.integers(min_value=1, max_value=4))
    def test_more_pages_of_the_wrong_text_do_not_help(
        self, ws: list[str], value: str, n_pages: int
    ) -> None:
        pages = [_page(" ".join(ws), page_number=i) for i in range(1, n_pages + 1)]
        anchor = anchor_value(value, pages)
        assert not anchor.found
        if normalise(value) is not ABSENT:
            assert anchor.meta["pages_searched"] == list(range(1, n_pages + 1))

    @given(ws=words, amount=st.integers(min_value=1, max_value=10**7))
    def test_a_number_on_no_page_is_absent_under_money_semantics(
        self, ws: list[str], amount: int
    ) -> None:
        """Numbers go through the normalised tier; letters-only text can never equal one."""
        pages = [_page(" ".join(ws))]
        anchor = anchor_value(f"{amount:,}.00", pages, field_type=FieldType.MONEY)
        assert anchor.match_kind == "absent"


class TestNoTextMeansNothingCouldBeRead:
    @given(texts=st.lists(st.one_of(st.just(""), st.just("   \n\t"), words.map(" ".join)),
                          min_size=0, max_size=4),
           value=st.lists(foreign_word, min_size=1, max_size=2).map(" ".join))
    def test_no_text_iff_no_page_has_text(self, texts: list[str], value: str) -> None:
        pages = [_page(t, page_number=i) for i, t in enumerate(texts, start=1)]
        anchor = anchor_value(value, pages)
        nothing_readable = not any(p.has_text for p in pages)
        assert (anchor.match_kind == "no_text") == nothing_readable
        if nothing_readable:
            assert anchor.is_unverifiable
            assert not anchor.is_invention_signal

    @given(texts=st.lists(st.one_of(st.just(""), words.map(" ".join)), min_size=0, max_size=4))
    def test_a_null_return_is_never_absent_and_never_found(self, texts: list[str]) -> None:
        pages = [_page(t, page_number=i) for i, t in enumerate(texts, start=1)]
        for nothing in (None, "", "N/A", "-", "none"):
            anchor = anchor_value(nothing, pages, labels=["total"])
            assert not anchor.found
            assert anchor.match_kind != "absent"
            assert anchor.match_kind.startswith("null_") or anchor.match_kind == "no_text"
            if not any(p.has_text for p in pages):
                assert anchor.match_kind == "no_text"


class TestDeterminism:
    @given(data=page_with_value(), foreign=foreign_word,
           preferred=st.one_of(st.none(), st.integers(1, 3)),
           labels=st.lists(word, max_size=2))
    def test_same_inputs_same_anchor(
        self, data: tuple[list[PageEvidence], str], foreign: str, preferred: int | None,
        labels: list[str]
    ) -> None:
        pages, value = data
        for v in (value, foreign):
            a = anchor_value(v, pages, preferred_page=preferred, labels=labels,
                             competing_labels=["zzz total"])
            b = anchor_value(v, pages, preferred_page=preferred, labels=labels,
                             competing_labels=["zzz total"])
            assert a == b

    @given(data=page_with_value())
    def test_the_input_pages_are_not_mutated(self, data: tuple[list[PageEvidence], str]) -> None:
        pages, value = data
        before = [(p.page_number, p.text, list(p.tokens)) for p in pages]
        anchor_value(value, pages)
        anchor_value("zzzz", pages)
        assert [(p.page_number, p.text, list(p.tokens)) for p in pages] == before


class TestMatchQualityIsAScore:
    @given(kind=st.sampled_from(kinds),
           similarity=st.floats(min_value=0.0, max_value=1.0),
           occurrences=st.integers(min_value=0, max_value=500),
           conflict=st.one_of(st.none(), st.just("subtotal")),
           ambiguous=st.booleans())
    def test_always_within_unit_interval(
        self, kind: MatchKind, similarity: float, occurrences: int, conflict: str | None,
        ambiguous: bool
    ) -> None:
        a = Anchor(match_kind=kind, similarity=similarity, occurrences=occurrences,
                   label_conflict=conflict, ambiguous_placement=ambiguous)
        q = match_quality(a)
        assert 0.0 <= q <= 1.0

    @given(similarity=st.floats(min_value=0.0, max_value=1.0),
           occurrences=st.integers(min_value=1, max_value=500))
    def test_more_occurrences_never_raise_the_score(
        self, similarity: float, occurrences: int
    ) -> None:
        """A value found in twelve places is weaker evidence than one found once."""
        one = match_quality(Anchor("exact", similarity=similarity, occurrences=1))
        many = match_quality(Anchor("exact", similarity=similarity, occurrences=occurrences))
        assert many <= one

    @given(kind=st.sampled_from(["exact", "normalised", "fuzzy"]),
           similarity=st.floats(min_value=0.85, max_value=1.0))
    def test_a_label_conflict_scores_below_every_unconflicted_find(
        self, kind: MatchKind, similarity: float
    ) -> None:
        """Present, unique, exact -- and under someone else's label -- must never outscore
        an honest find. This is the wrong-column read the product exists to stop."""
        clean = match_quality(Anchor(kind, similarity=similarity, occurrences=1))
        conflicted = match_quality(
            Anchor(kind, similarity=similarity, occurrences=1, label_conflict="other")
        )
        assert conflicted < clean
        assert conflicted < match_quality(Anchor("null_unverified"))

    @given(similarity=st.floats(min_value=0.85, max_value=1.0))
    def test_fuzzy_never_outscores_exact_or_normalised(self, similarity: float) -> None:
        fuzzy = match_quality(Anchor("fuzzy", similarity=similarity, occurrences=1))
        assert fuzzy < match_quality(Anchor("normalised", similarity=1.0, occurrences=1))
        assert fuzzy < match_quality(Anchor("exact", similarity=1.0, occurrences=1))
