"""Property tests for `ledger.tables.match_rows` -- row alignment bookkeeping.

The row matcher decides which predicted line item is compared against which gold line item.
If it ever uses a row twice, or loses one, every line-item accuracy figure downstream is
computed against the wrong denominator -- and the numbers still look plausible. These
properties are the conservation laws the matcher must obey for any input whatsoever,
including empty tables, duplicate keys, missing keys and rows that are not even dicts.
"""

from __future__ import annotations

from typing import Any

from hypothesis import given, note
from hypothesis import strategies as st

from ledger.normalise import ABSENT, normalise
from ledger.schema import FieldSpec, TableSpec
from ledger.tables import RowMatch, match_rows

SPEC = TableSpec(
    name="items",
    description="line items",
    columns=[
        FieldSpec(name="description", type="string", description="what"),  # type: ignore[arg-type]
        FieldSpec(name="qty", type="number", description="how many"),  # type: ignore[arg-type]
        FieldSpec(name="total", type="money", description="line total"),  # type: ignore[arg-type]
    ],
)

# A deliberately tiny vocabulary so duplicate keys are common, plus the ways a key can be
# missing (None, empty, an absent token) and a few near-misses to exercise the fuzzy
# positional fallback.
KEYS = ["Hex bolt kit", "hex bolt kit", "Hex b0lt kit", "Widget", "widget.", "Gadget",
        "Gizmo", None, "", "N/A", "-"]

row = st.fixed_dictionaries({
    "description": st.sampled_from(KEYS),
    "qty": st.one_of(st.none(), st.integers(0, 20).map(str)),
    "total": st.one_of(st.none(), st.integers(0, 10**5).map(lambda c: f"{c / 100:.2f}")),
})
rows = st.lists(row, max_size=8)


def _split(matches: list[RowMatch]) -> tuple[list[RowMatch], list[RowMatch], list[RowMatch]]:
    paired = [m for m in matches if m.predicted is not None and m.gold is not None]
    invented = [m for m in matches if m.is_invented_row]
    missed = [m for m in matches if m.is_missed_row]
    return paired, invented, missed


class TestConservation:
    @given(predicted=rows, gold=rows)
    def test_every_index_is_used_exactly_once(
        self, predicted: list[dict[str, Any]], gold: list[dict[str, Any]]
    ) -> None:
        matches = match_rows(predicted, gold, SPEC)
        note(str(matches))
        pred_used = [m.predicted_index for m in matches if m.predicted_index is not None]
        gold_used = [m.gold_index for m in matches if m.gold_index is not None]
        assert sorted(pred_used) == list(range(len(predicted)))
        assert sorted(gold_used) == list(range(len(gold)))

    @given(predicted=rows, gold=rows)
    def test_counts_reconcile(
        self, predicted: list[dict[str, Any]], gold: list[dict[str, Any]]
    ) -> None:
        matches = match_rows(predicted, gold, SPEC)
        paired, invented, missed = _split(matches)
        assert len(paired) + len(invented) + len(missed) == len(matches)
        assert len(paired) + len(invented) == len(predicted)
        assert len(paired) + len(missed) == len(gold)
        # An empty side of a match is exactly one side, never both.
        assert all(m.predicted is not None or m.gold is not None for m in matches)

    @given(predicted=rows, gold=rows)
    def test_indices_point_at_the_rows_they_claim(
        self, predicted: list[dict[str, Any]], gold: list[dict[str, Any]]
    ) -> None:
        for m in match_rows(predicted, gold, SPEC):
            if m.predicted_index is not None:
                assert m.predicted is predicted[m.predicted_index]
            else:
                assert m.predicted is None
            if m.gold_index is not None:
                assert m.gold is gold[m.gold_index]
            else:
                assert m.gold is None

    @given(predicted=rows, gold=rows)
    def test_a_pairing_by_key_has_equal_normalised_keys_or_is_a_fallback(
        self, predicted: list[dict[str, Any]], gold: list[dict[str, Any]]
    ) -> None:
        """Exact-key pairs share a key; a fallback pair is only ever between two rows that
        could NOT be exact-matched to anything -- so no exact pairing is ever displaced."""
        matches = match_rows(predicted, gold, SPEC)
        paired, _, _ = _split(matches)
        unpaired_pred_keys = [
            normalise(pm.predicted.get("description"))
            for pm in matches if pm.is_invented_row and pm.predicted is not None
        ]
        for m in paired:
            assert m.predicted is not None and m.gold is not None
            pk, gk = normalise(m.predicted.get("description")), normalise(m.gold.get("description"))
            if pk is ABSENT or pk != gk:
                # Fallback pair. Its gold row must not have had an exact twin among the
                # predictions that went unpaired -- otherwise the greedy pass missed it.
                assert gk is ABSENT or gk not in unpaired_pred_keys


class TestDegenerateInputs:
    @given(gold=rows)
    def test_no_predictions_means_every_gold_row_is_missed(
        self, gold: list[dict[str, Any]]
    ) -> None:
        matches = match_rows([], gold, SPEC)
        assert len(matches) == len(gold)
        assert all(m.is_missed_row for m in matches)

    @given(predicted=rows)
    def test_no_gold_means_every_prediction_is_invented(
        self, predicted: list[dict[str, Any]]
    ) -> None:
        matches = match_rows(predicted, [], SPEC)
        assert len(matches) == len(predicted)
        assert all(m.is_invented_row for m in matches)

    @given(table=rows)
    def test_a_table_matched_against_itself_is_perfect(self, table: list[dict[str, Any]]) -> None:
        """Identity is the floor: an exact copy of gold must produce zero missed, zero
        invented, and pair index i with index i whenever keys are distinct."""
        matches = match_rows(table, table, SPEC)
        paired, invented, missed = _split(matches)
        assert not invented and not missed
        assert len(paired) == len(table)
        keys = [normalise(r.get("description")) for r in table]
        if len({k for k in keys if k is not ABSENT}) == len(keys):
            assert all(m.predicted_index == m.gold_index for m in paired)

    @given(predicted=rows, gold=rows)
    def test_a_spec_with_no_columns_matches_nothing(
        self, predicted: list[dict[str, Any]], gold: list[dict[str, Any]]
    ) -> None:
        empty = TableSpec(name="t", description="d", columns=[])
        assert match_rows(predicted, gold, empty) == []

    @given(predicted=rows, gold=rows)
    def test_an_unknown_key_column_still_reconciles(
        self, predicted: list[dict[str, Any]], gold: list[dict[str, Any]]
    ) -> None:
        """A key column the rows do not carry means every key is ABSENT; nothing pairs by key
        and the fallback pairs by position only when the (empty) keys resemble each other."""
        matches = match_rows(predicted, gold, SPEC, key_column="sku")
        paired, invented, missed = _split(matches)
        assert len(paired) + len(invented) == len(predicted)
        assert len(paired) + len(missed) == len(gold)

    @given(predicted=rows, gold=rows)
    def test_rows_are_never_mutated(
        self, predicted: list[dict[str, Any]], gold: list[dict[str, Any]]
    ) -> None:
        p_before = [dict(r) for r in predicted]
        g_before = [dict(r) for r in gold]
        match_rows(predicted, gold, SPEC)
        assert predicted == p_before and gold == g_before


class TestOrderInvariance:
    @given(predicted=rows, gold=rows)
    def test_reordering_gold_does_not_change_how_many_rows_pair_by_key(
        self, predicted: list[dict[str, Any]], gold: list[dict[str, Any]]
    ) -> None:
        """The whole point of key-based matching: a shuffled table is the same table.

        Only exact-key pairs are compared -- the positional fallback is order-dependent by
        design (it exists to rescue a misread description on the *corresponding* row).
        """
        def exact_pairs(g: list[dict[str, Any]]) -> int:
            n = 0
            for m in match_rows(predicted, g, SPEC):
                if m.predicted is None or m.gold is None:
                    continue
                pk = normalise(m.predicted.get("description"))
                if pk is not ABSENT and pk == normalise(m.gold.get("description")):
                    n += 1
            return n

        assert exact_pairs(gold) == exact_pairs(list(reversed(gold)))
