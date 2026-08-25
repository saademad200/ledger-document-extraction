"""Output writers -- JSON, CSV, Parquet.

One rule governs all of them: **an integrator must not be able to consume a value the engine
did not stand behind.** So every writer defaults to `accepted_only=True`, and a field routed
to review is emitted as null with its decision alongside, never as a bare value in a column
that looks exactly like an accepted one.

A flat "just give me the values" export is available, but it is opt-in and it says what it is.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ledger.engine import DocumentResult

__all__ = ["to_rows", "write_csv", "write_json", "write_parquet"]


def to_rows(
    results: Sequence[DocumentResult], *, accepted_only: bool = True
) -> list[dict[str, Any]]:
    """One row per document, one column per field, plus decision metadata.

    With `accepted_only`, reviewed fields become `None` and the row carries
    `n_review` and `straight_through` so a downstream system can tell an empty cell caused by
    "not on the document" from one caused by "we would not vouch for it".
    """
    rows: list[dict[str, Any]] = []
    for result in results:
        row: dict[str, Any] = {
            "doc_id": result.doc_id,
            "doc_hash": result.doc_hash[:16],
            "straight_through": result.straight_through,
            "n_review": result.n_review,
            "calibrated": result.calibrated,
            "certificate_id": result.certificate_id,
        }
        values = result.accepted_values() if accepted_only else result.values()
        row.update(values)
        for f in result.fields:
            row[f"{f.name}__confidence"] = round(f.confidence, 4)
            row[f"{f.name}__decision"] = str(f.decision)
            row[f"{f.name}__page"] = f.anchor.page_number
        rows.append(row)
    return rows


def write_json(
    results: Sequence[DocumentResult], path: str | Path, *, accepted_only: bool = True
) -> Path:
    """Full fidelity: every signal, reason and provenance record."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "accepted_only": accepted_only,
        "n_documents": len(results),
        "documents": [r.as_dict() for r in results],
    }
    out.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return out


def write_csv(
    results: Sequence[DocumentResult], path: str | Path, *, accepted_only: bool = True
) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = to_rows(results, accepted_only=accepted_only)
    if not rows:
        out.write_text("", encoding="utf-8")
        return out

    # Union of keys, not the first row's keys: documents processed under different schema
    # versions can differ, and silently dropping a column would lose data without an error.
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)

    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return out


def write_parquet(
    results: Sequence[DocumentResult], path: str | Path, *, accepted_only: bool = True
) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:  # pragma: no cover - optional extra
        raise ImportError(
            "parquet output needs pyarrow: pip install 'ledger-extract[parquet]'"
        ) from exc

    rows = to_rows(results, accepted_only=accepted_only)
    if not rows:
        pq.write_table(pa.table({}), out)
        return out

    columns: dict[str, list[Any]] = {}
    for row in rows:
        for key in row:
            columns.setdefault(key, [])
    for row in rows:
        for key, bucket in columns.items():
            value = row.get(key)
            # Arrow infers a column type from the values; mixed types in one column throw.
            # Stringifying the odd non-scalar is better than failing an export at the end
            # of an expensive run.
            bucket.append(
                value if value is None or isinstance(value, str | int | float | bool)
                else str(value)
            )
    pq.write_table(pa.table(columns), out)
    return out
