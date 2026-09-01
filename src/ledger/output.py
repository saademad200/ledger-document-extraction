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
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ledger.engine import DocumentResult

__all__ = ["REDACTION_MARKER", "to_rows", "write_csv", "write_json", "write_parquet"]

# What a PII value becomes in a redacted export. Field-level redaction (the `pii` flag on a
# FieldSpec) is honoured HERE, on the export path -- the audit's "redacted-export mode". The
# decision, confidence and page metadata are kept (they are not PII and a reviewer needs them);
# only the value itself, and the provenance context string that quotes it, are hidden.
REDACTION_MARKER = "[REDACTED]"


def _redact_document_dict(doc: dict[str, Any], redact: Collection[str]) -> dict[str, Any]:
    """Return a copy of a `DocumentResult.as_dict()` with PII field values hidden.

    Redacts the scalar field `value` and the provenance `context`/`bbox` that would otherwise
    quote it, plus any matching `<table>.<column>` cell in the tables block. Everything else
    (decisions, confidence, hashes, versions) is preserved so the export is still auditable.
    """
    if not redact:
        return doc
    redact = set(redact)
    out = dict(doc)
    out["fields"] = []
    for f in doc.get("fields", []):
        if f.get("name") in redact and f.get("value") is not None:
            f = dict(f)
            f["value"] = REDACTION_MARKER
            prov = dict(f.get("provenance") or {})
            if prov:
                prov["context"] = REDACTION_MARKER if prov.get("context") else prov.get(
                    "context")
                prov["bbox"] = None
                f["provenance"] = prov
        out["fields"].append(f)

    tables = doc.get("tables") or {}
    if tables:
        new_tables = dict(tables)
        for tname, payload in tables.items():
            cols = {c.split(".", 1)[1] for c in redact if c.startswith(f"{tname}.")}
            if not cols or not isinstance(payload, dict) or "rows" not in payload:
                continue
            payload = dict(payload)
            payload["rows"] = [
                {k: (REDACTION_MARKER if k in cols and v is not None else v)
                 for k, v in row.items()} if isinstance(row, dict) else row
                for row in (payload.get("rows") or [])
            ]
            new_tables[tname] = payload
        out["tables"] = new_tables
    return out


def to_rows(
    results: Sequence[DocumentResult], *, accepted_only: bool = True,
    redact: Collection[str] | None = None,
) -> list[dict[str, Any]]:
    """One row per document, one column per field, plus decision metadata.

    With `accepted_only`, reviewed fields become `None` and the row carries
    `n_review` and `straight_through` so a downstream system can tell an empty cell caused by
    "not on the document" from one caused by "we would not vouch for it".

    `redact` names fields whose VALUE is replaced with the redaction marker (their
    confidence/decision/page metadata is kept). Used for a PII-safe export.
    """
    redact_set = set(redact or ())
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
        if redact_set:
            values = {k: (REDACTION_MARKER if k in redact_set and v is not None else v)
                      for k, v in values.items()}
        row.update(values)
        for f in result.fields:
            row[f"{f.name}__confidence"] = round(f.confidence, 4)
            row[f"{f.name}__decision"] = str(f.decision)
            row[f"{f.name}__page"] = f.anchor.page_number
        rows.append(row)
    return rows


def write_json(
    results: Sequence[DocumentResult], path: str | Path, *, accepted_only: bool = True,
    redact: Collection[str] | None = None,
) -> Path:
    """Full fidelity: every signal, reason and provenance record."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    docs = [_redact_document_dict(r.as_dict(), redact) if redact else r.as_dict()
            for r in results]
    payload = {
        "accepted_only": accepted_only,
        "redacted": bool(redact),
        "n_documents": len(results),
        "documents": docs,
    }
    out.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return out


def write_csv(
    results: Sequence[DocumentResult], path: str | Path, *, accepted_only: bool = True,
    redact: Collection[str] | None = None,
) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = to_rows(results, accepted_only=accepted_only, redact=redact)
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
    results: Sequence[DocumentResult], path: str | Path, *, accepted_only: bool = True,
    redact: Collection[str] | None = None,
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

    rows = to_rows(results, accepted_only=accepted_only, redact=redact)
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
