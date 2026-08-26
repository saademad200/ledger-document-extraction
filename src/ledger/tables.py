"""Line items -- extracting and, harder, *scoring* repeating rows.

Extraction of a table is not the difficult part; comparison is. Two questions have to be
answered before any line-item accuracy number means anything, and both are easy to answer in
a way that flatters the result:

**1. Which predicted row corresponds to which gold row?**
Position is the strict answer and the wrong one: a single spurious or dropped row shifts every
subsequent comparison and turns one mistake into N. Rows are therefore matched on a **key
column** (the item description, normally), one-to-one, and only then compared field by field.
Unmatched rows are not quietly dropped -- a gold row with no match is a *missed row*, and a
predicted row with no match is an *invented row*, which is the line-item form of the failure
this whole product exists to prevent.

**2. Are line-item fields the same kind of thing as scalar fields?**
No, and averaging them together is how a table-mangling engine hides behind good header
extraction. A receipt with 4 scalar fields and 30 line-item cells is 88% line items by count;
one number over both says almost nothing about either. They are scored as separate field
classes and reported separately.

Row misalignment is the specific failure that arithmetic validation cannot see: shift a column
by one and the line totals still sum to the invoice total, because the same numbers are all
still there.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any

from ledger.normalise import ABSENT, normalise, values_equal

# How similar two row keys must be before the positional fallback will pair them. Set low on
# purpose: it exists to rescue a MISREAD description on an obviously-corresponding row
# (`Hex b0lt kit` for `Hex bolt kit`), not to pair unrelated products.
ROW_FALLBACK_SIMILARITY = 0.6

if TYPE_CHECKING:
    from ledger.schema import DocumentSchema, TableSpec

__all__ = [
    "RowMatch",
    "TableComparison",
    "compare_tables",
    "match_rows",
    "table_row_outcomes",
]


@dataclass(frozen=True)
class RowMatch:
    """One aligned pair. Either side may be None -- that is the interesting case."""

    predicted_index: int | None
    gold_index: int | None
    predicted: dict[str, Any] | None
    gold: dict[str, Any] | None

    @property
    def is_missed_row(self) -> bool:
        return self.gold is not None and self.predicted is None

    @property
    def is_invented_row(self) -> bool:
        return self.predicted is not None and self.gold is None


@dataclass
class TableComparison:
    table_name: str
    matches: list[RowMatch] = field(default_factory=list)
    n_gold_rows: int = 0
    n_predicted_rows: int = 0

    @property
    def n_matched(self) -> int:
        return sum(1 for m in self.matches if m.predicted is not None and m.gold is not None)

    @property
    def n_missed_rows(self) -> int:
        return sum(1 for m in self.matches if m.is_missed_row)

    @property
    def n_invented_rows(self) -> int:
        return sum(1 for m in self.matches if m.is_invented_row)

    @property
    def row_recall(self) -> float:
        return self.n_matched / self.n_gold_rows if self.n_gold_rows else 0.0

    @property
    def row_precision(self) -> float:
        return self.n_matched / self.n_predicted_rows if self.n_predicted_rows else 0.0

    @property
    def row_count_exact(self) -> bool:
        return self.n_gold_rows == self.n_predicted_rows

    def as_dict(self) -> dict[str, Any]:
        return {
            "table": self.table_name,
            "n_gold_rows": self.n_gold_rows,
            "n_predicted_rows": self.n_predicted_rows,
            "n_matched": self.n_matched,
            "n_missed_rows": self.n_missed_rows,
            "n_invented_rows": self.n_invented_rows,
            "row_precision": round(self.row_precision, 4),
            "row_recall": round(self.row_recall, 4),
            "row_count_exact": self.row_count_exact,
        }


def _key_of(row: dict[str, Any], key_column: str, spec: TableSpec) -> Any:
    column = next((c for c in spec.columns if c.name == key_column), None)
    ftype = column.type if column else "string"
    return normalise(row.get(key_column), ftype)


def match_rows(
    predicted: list[dict[str, Any]],
    gold: list[dict[str, Any]],
    spec: TableSpec,
    *,
    key_column: str | None = None,
) -> list[RowMatch]:
    """Align predicted rows to gold rows one-to-one on a key column.

    Greedy first-fit on the normalised key, then anything left over is paired positionally --
    which handles the common case where a description was misread but the row is plainly the
    same row. Whatever remains after that is an outright missed or invented row.

    Deliberately NOT positional-first: one dropped row would otherwise misalign every row
    after it and report N failures for a single mistake, which overstates the damage as badly
    as ignoring it understates it.
    """
    key = key_column or (spec.columns[0].name if spec.columns else None)
    if key is None:
        return []

    unused_gold = list(range(len(gold)))
    matches: list[RowMatch] = []
    unmatched_pred: list[int] = []

    for pi, prow in enumerate(predicted):
        pkey = _key_of(prow, key, spec)
        hit: int | None = None
        if pkey is not ABSENT:
            for gi in unused_gold:
                if _key_of(gold[gi], key, spec) == pkey:
                    hit = gi
                    break
        if hit is None:
            unmatched_pred.append(pi)
        else:
            unused_gold.remove(hit)
            matches.append(RowMatch(pi, hit, predicted[pi], gold[hit]))

    # Positional fallback for leftovers -- but ONLY when the two keys actually resemble each
    # other. Pairing unconditionally made `n_invented_rows` and `n_missed_rows` structurally
    # impossible whenever the row counts happened to match: a table of entirely wrong rows
    # paired one-to-one with gold and reported row_precision 1.0, row_recall 1.0, zero
    # invented, zero missed. Cell accuracy was flattered from an honest 0.333 to 0.625, and
    # K4 -- a release blocker -- ended up decided by row COUNT rather than row CONTENT.
    still_unused = list(unused_gold)
    for pi in list(unmatched_pred):
        if not still_unused:
            break
        gi = still_unused[0]
        ratio = SequenceMatcher(
            None,
            str(_key_of(predicted[pi], key, spec) or ""),
            str(_key_of(gold[gi], key, spec) or ""),
        ).ratio()
        if ratio < ROW_FALLBACK_SIMILARITY:
            continue  # not the same row misread -- leave both to be counted honestly
        still_unused.pop(0)
        unmatched_pred.remove(pi)
        matches.append(RowMatch(pi, gi, predicted[pi], gold[gi]))
    unused_gold = still_unused

    paired_pred = {m.predicted_index for m in matches}
    paired_gold = {m.gold_index for m in matches}

    for pi in unmatched_pred:
        if pi not in paired_pred:
            matches.append(RowMatch(pi, None, predicted[pi], None))
    for gi in unused_gold:
        if gi not in paired_gold:
            matches.append(RowMatch(None, gi, None, gold[gi]))

    return matches


def compare_tables(
    predicted: dict[str, Any],
    gold: dict[str, Any],
    schema: DocumentSchema,
) -> dict[str, TableComparison]:
    """Row-level comparison for every table the schema declares."""
    out: dict[str, TableComparison] = {}
    for spec in schema.tables:
        p_rows = predicted.get(spec.name) or []
        g_rows = gold.get(spec.name) or []
        if not isinstance(p_rows, list):
            p_rows = []
        if not isinstance(g_rows, list):
            g_rows = []
        out[spec.name] = TableComparison(
            table_name=spec.name,
            matches=match_rows(p_rows, g_rows, spec),
            n_gold_rows=len(g_rows),
            n_predicted_rows=len(p_rows),
        )
    return out


def table_row_outcomes(
    doc_id: str,
    comparison: TableComparison,
    spec: TableSpec,
    schema: DocumentSchema,
    *,
    confidence: float,
    row_confidences: Mapping[int, float] | None = None,
) -> list[Any]:
    """One outcome per ROW, correct only if EVERY cell in it is correct.

    Line items are calibrated at this granularity rather than per cell, and the reason is
    structural rather than stylistic. Every cell in a row shares that row's confidence, so a
    per-cell calibration set of 368 cells contains at most 92 distinct scores -- the tie-mass
    gate refuses it, correctly, because a bound read off tied scores is a bound read off far
    fewer observations than its `n` claims. The effective sample size IS the row count, and
    pretending otherwise is how a guarantee gets quietly overstated by a factor of four.

    Calibrating on rows also states a claim a client can act on. "This cell is right with
    probability 1-alpha" is nearly useless for a line item: a row with one wrong cell is a
    wrong row, whichever cell it was. All-or-nothing is both the honest unit and the strict
    one -- it can only ever make the measured accuracy look worse than per-cell scoring.

    A MISSED row is recorded at confidence 0.0. There is no prediction to stand behind, so it
    must never be accepted; it stays in the denominator so that coverage reflects the rows the
    engine failed to produce rather than quietly ignoring them.
    """
    from ledger.metrics import FieldOutcome

    outcomes: list[FieldOutcome] = []
    for match in comparison.matches:
        row_conf = confidence
        if row_confidences is not None and match.predicted_index is not None:
            row_conf = row_confidences.get(match.predicted_index, confidence)
        if match.predicted is None:
            row_conf = 0.0

        cells_correct = all(
            values_equal(
                (match.predicted or {}).get(column.name),
                (match.gold or {}).get(column.name),
                column.type,
                locale=column.locale or schema.locale,
                date_order=column.date_order or schema.date_order,
                enum_values=column.enum_values,
            )
            for column in spec.columns
        )
        correct = (
            match.predicted is not None and match.gold is not None and cells_correct
        )
        outcomes.append(
            FieldOutcome(
                doc_id=doc_id,
                field_name=f"{spec.name}[]",
                predicted=match.predicted,
                gold=match.gold,
                correct=correct,
                confidence=row_conf,
                gold_present=match.gold is not None,
                predicted_present=match.predicted is not None,
                required=spec.required,
                field_class="line_item_row",
            )
        )
    return outcomes


def table_field_outcomes(
    doc_id: str,
    comparison: TableComparison,
    spec: TableSpec,
    schema: DocumentSchema,
    *,
    confidence: float,
    row_confidences: Mapping[int, float] | None = None,
) -> list[Any]:
    """Turn a row comparison into per-cell outcomes, scored as `line_item`.

    A cell in a missed row counts as a miss; a cell in an invented row counts as an
    invention. Both are recorded rather than skipped -- dropping unmatched rows from the
    denominator is precisely how a table-mangling engine reports good line-item accuracy.

    `row_confidences` is keyed by PREDICTED row index, which is the only index that means
    anything here: a confidence is a statement about something the engine produced. A missed
    row has no prediction to be confident about and falls back to the table-level number.
    """
    from ledger.metrics import FieldOutcome

    outcomes: list[FieldOutcome] = []
    for row_i, match in enumerate(comparison.matches):
        row_conf = confidence
        if row_confidences is not None and match.predicted_index is not None:
            row_conf = row_confidences.get(match.predicted_index, confidence)
        for column in spec.columns:
            pred = (match.predicted or {}).get(column.name)
            gold_value = (match.gold or {}).get(column.name)
            outcomes.append(
                FieldOutcome(
                    doc_id=doc_id,
                    field_name=f"{spec.name}[].{column.name}",
                    predicted=pred,
                    gold=gold_value,
                    correct=values_equal(
                        pred, gold_value, column.type,
                        locale=column.locale or schema.locale,
                        date_order=column.date_order or schema.date_order,
                        enum_values=column.enum_values,
                    ),
                    confidence=row_conf,
                    gold_present=normalise(gold_value) is not ABSENT,
                    predicted_present=normalise(pred) is not ABSENT,
                    required=spec.required,
                    field_class="line_item",
                )
            )
        del row_i
    return outcomes
