"""Review queue, corrections, and the audit record -- SQLite, local by default.

Three jobs, and the second one is the one that is usually got wrong:

1. **Queue** the fields the engine declined to auto-accept, with everything a reviewer needs
   to decide in seconds: the value, why it was flagged, and where on the page it came from.

2. **Keep corrections when the engine changes.** Corrections are keyed to
   `(schema_id, document_hash, field_path)` -- deliberately *not* to an extraction run. Re-run
   the corpus with an improved prompt and every prior human correction survives; key them to
   the run and the engine that "learns from corrections" silently forgets them on the first
   improvement, which is the exact opposite of the claim.

3. **Audit.** An append-only record of every decision with the certificate, schema, model and
   normalisation-spec versions that produced it. A decision you cannot reconstruct eighteen
   months later is a decision you cannot defend.

Privacy: document *bytes* are never stored, only hashes. Extracted values are stored because
a review queue without values is useless, so `purge_document()` exists and is tested -- the
erasure half of PII handling is the half that gets forgotten and the half regulators ask about.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ledger.corpus import Document
    from ledger.engine import DocumentResult

__all__ = ["Correction", "ReviewItem", "ReviewStore"]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS extractions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id              TEXT NOT NULL,
    doc_hash            TEXT NOT NULL,
    schema_id           TEXT NOT NULL,
    schema_version      TEXT NOT NULL,
    certificate_id      TEXT,
    threshold           REAL,
    model               TEXT NOT NULL,
    backend             TEXT NOT NULL,
    spec_hash           TEXT NOT NULL,
    calibrated          INTEGER NOT NULL,
    straight_through    INTEGER NOT NULL,
    cost_usd            REAL NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL,
    payload             TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_extractions_doc ON extractions(doc_hash, schema_id);

CREATE TABLE IF NOT EXISTS review_queue (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    extraction_id       INTEGER NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    doc_id              TEXT NOT NULL,
    doc_hash            TEXT NOT NULL,
    schema_id           TEXT NOT NULL,
    field_path          TEXT NOT NULL,
    value               TEXT,
    confidence          REAL NOT NULL,
    decision            TEXT NOT NULL,
    reasons             TEXT NOT NULL,
    page                INTEGER,
    bbox                TEXT,
    anchor_kind         TEXT,
    status              TEXT NOT NULL DEFAULT 'pending',
    created_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_queue_status ON review_queue(status, schema_id);

-- Keyed by (schema, document content, field). NOT by extraction run: a correction must
-- outlive the extraction that prompted it, or improving the engine erases what humans taught it.
CREATE TABLE IF NOT EXISTS corrections (
    schema_id           TEXT NOT NULL,
    doc_hash            TEXT NOT NULL,
    field_path          TEXT NOT NULL,
    corrected_value     TEXT,
    original_value      TEXT,
    was_wrong           INTEGER NOT NULL,
    reviewer            TEXT,
    note                TEXT,
    created_at          TEXT NOT NULL,
    PRIMARY KEY (schema_id, doc_hash, field_path)
);
"""


@dataclass(frozen=True)
class ReviewItem:
    id: int
    doc_id: str
    doc_hash: str
    schema_id: str
    field_path: str
    value: Any
    confidence: float
    decision: str
    reasons: list[str]
    page: int | None
    bbox: list[float] | None
    anchor_kind: str | None
    status: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "doc_id": self.doc_id, "field": self.field_path,
            "value": self.value, "confidence": self.confidence,
            "decision": self.decision, "reasons": self.reasons,
            "page": self.page, "bbox": self.bbox, "anchor_kind": self.anchor_kind,
            "status": self.status,
        }


@dataclass(frozen=True)
class Correction:
    schema_id: str
    doc_hash: str
    field_path: str
    corrected_value: Any
    original_value: Any
    was_wrong: bool
    reviewer: str | None = None
    note: str | None = None


class ReviewStore:
    """SQLite-backed queue, corrections and audit record."""

    def __init__(self, path: str | Path = "ledger.sqlite") -> None:
        self.path = Path(path)
        if self.path.parent != Path():
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        # Cascade deletes are OFF by default in SQLite; without this, purging a document
        # would orphan its queue rows instead of removing them -- a silent retention leak.
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # --- writing ------------------------------------------------------------------------

    def record(self, result: DocumentResult) -> int:
        """Persist one extraction and queue everything not auto-accepted."""
        from ledger.engine import Decision

        now = datetime.now(UTC).isoformat()
        payload = result.as_dict()

        with self._connect() as conn:
            cur = conn.execute(
                """INSERT INTO extractions (doc_id, doc_hash, schema_id, schema_version,
                       certificate_id, threshold, model, backend, spec_hash, calibrated,
                       straight_through, cost_usd, created_at, payload)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    result.doc_id, result.doc_hash, result.schema_id, result.schema_version,
                    result.certificate_id, result.threshold, result.model, result.backend,
                    result.normalisation_spec_hash, int(result.calibrated),
                    int(result.straight_through), result.cost_usd, now,
                    json.dumps(payload, default=str),
                ),
            )
            extraction_id = int(cur.lastrowid or 0)

            for f in result.fields:
                if f.decision is Decision.AUTO_ACCEPT:
                    continue
                conn.execute(
                    """INSERT INTO review_queue (extraction_id, doc_id, doc_hash, schema_id,
                           field_path, value, confidence, decision, reasons, page, bbox,
                           anchor_kind, status, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        extraction_id, result.doc_id, result.doc_hash, result.schema_id,
                        f.name, None if f.value is None else str(f.value), f.confidence,
                        str(f.decision), json.dumps(f.reasons), f.anchor.page_number,
                        json.dumps(list(f.anchor.bbox)) if f.anchor.bbox else None,
                        f.anchor.match_kind, "pending", now,
                    ),
                )
        return extraction_id

    def submit_correction(
        self,
        item_id: int,
        corrected_value: Any,
        *,
        reviewer: str | None = None,
        note: str | None = None,
    ) -> Correction:
        """Record a reviewer's decision and close the queue item.

        A correction that matches the extracted value is still recorded, with
        `was_wrong = 0`. Confirmations are as informative as corrections for calibration --
        keeping only the corrections would give the confidence model a training set made
        entirely of failures.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM review_queue WHERE id = ?", (item_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"no review item {item_id}")

            original = row["value"]
            new_value = None if corrected_value is None else str(corrected_value)
            was_wrong = (original or "") != (new_value or "")

            conn.execute(
                """INSERT INTO corrections (schema_id, doc_hash, field_path, corrected_value,
                       original_value, was_wrong, reviewer, note, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(schema_id, doc_hash, field_path) DO UPDATE SET
                       corrected_value = excluded.corrected_value,
                       original_value  = excluded.original_value,
                       was_wrong       = excluded.was_wrong,
                       reviewer        = excluded.reviewer,
                       note            = excluded.note,
                       created_at      = excluded.created_at""",
                (
                    row["schema_id"], row["doc_hash"], row["field_path"], new_value,
                    original, int(was_wrong), reviewer, note,
                    datetime.now(UTC).isoformat(),
                ),
            )
            conn.execute(
                "UPDATE review_queue SET status = ? WHERE id = ?",
                ("corrected" if was_wrong else "confirmed", item_id),
            )

        return Correction(
            schema_id=row["schema_id"], doc_hash=row["doc_hash"],
            field_path=row["field_path"], corrected_value=corrected_value,
            original_value=original, was_wrong=was_wrong, reviewer=reviewer, note=note,
        )

    # --- reading ------------------------------------------------------------------------

    def pending(self, schema_id: str | None = None, limit: int = 100) -> list[ReviewItem]:
        """Lowest-confidence first: the reviewer's time goes where it buys the most."""
        sql = "SELECT * FROM review_queue WHERE status = 'pending'"
        params: list[Any] = []
        if schema_id:
            sql += " AND schema_id = ?"
            params.append(schema_id)
        sql += " ORDER BY confidence ASC LIMIT ?"
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            ReviewItem(
                id=r["id"], doc_id=r["doc_id"], doc_hash=r["doc_hash"],
                schema_id=r["schema_id"], field_path=r["field_path"], value=r["value"],
                confidence=r["confidence"], decision=r["decision"],
                reasons=json.loads(r["reasons"]), page=r["page"],
                bbox=json.loads(r["bbox"]) if r["bbox"] else None,
                anchor_kind=r["anchor_kind"], status=r["status"],
            )
            for r in rows
        ]

    def corrections(self, schema_id: str) -> list[Correction]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM corrections WHERE schema_id = ? ORDER BY created_at",
                (schema_id,),
            ).fetchall()
        return [
            Correction(
                schema_id=r["schema_id"], doc_hash=r["doc_hash"],
                field_path=r["field_path"], corrected_value=r["corrected_value"],
                original_value=r["original_value"], was_wrong=bool(r["was_wrong"]),
                reviewer=r["reviewer"], note=r["note"],
            )
            for r in rows
        ]

    def ground_truth(self, schema_id: str) -> dict[str, dict[str, Any]]:
        """Human-verified values, as `{doc_hash: {field: value}}`.

        Corrections accumulate into a labelled corpus for free, which is what actually makes
        "the engine improves with use" true rather than a slogan: this is the calibration set
        for the next certificate.
        """
        out: dict[str, dict[str, Any]] = {}
        for c in self.corrections(schema_id):
            out.setdefault(c.doc_hash, {})[c.field_path] = c.corrected_value
        return out

    def field_priors(self, schema_id: str) -> dict[str, float]:
        """Per-field historic reliability, for the `field_prior` confidence signal.

        A field humans keep correcting is a field to trust less. Smoothed towards 0.5 so a
        single early correction cannot swing a field's prior to an extreme.
        """
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT field_path,
                          SUM(CASE WHEN was_wrong = 0 THEN 1 ELSE 0 END) AS ok,
                          COUNT(*) AS total
                   FROM corrections WHERE schema_id = ? GROUP BY field_path""",
                (schema_id,),
            ).fetchall()
        # Laplace-style smoothing with a pseudo-count of 2 at the 0.5 prior.
        return {
            r["field_path"]: (r["ok"] + 1.0) / (r["total"] + 2.0) for r in rows
        }

    def audit_trail(self, doc_hash: str) -> list[dict[str, Any]]:
        """Every recorded decision for a document, newest last."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM extractions WHERE doc_hash = ? ORDER BY id",
                (doc_hash,),
            ).fetchall()
        return [json.loads(r["payload"]) for r in rows]

    def stats(self, schema_id: str | None = None) -> dict[str, Any]:
        where = " WHERE schema_id = ?" if schema_id else ""
        params = (schema_id,) if schema_id else ()
        with closing(sqlite3.connect(self.path)) as conn:
            conn.row_factory = sqlite3.Row
            extractions = conn.execute(
                f"SELECT COUNT(*) n, SUM(straight_through) stp FROM extractions{where}",
                params,
            ).fetchone()
            queue = conn.execute(
                f"SELECT status, COUNT(*) n FROM review_queue{where} GROUP BY status", params
            ).fetchall()
            corr = conn.execute(
                f"SELECT COUNT(*) n, SUM(was_wrong) wrong FROM corrections{where}", params
            ).fetchone()
        return {
            "extractions": extractions["n"] or 0,
            "straight_through": extractions["stp"] or 0,
            "queue": {r["status"]: r["n"] for r in queue},
            "corrections": corr["n"] or 0,
            "corrections_that_changed_a_value": corr["wrong"] or 0,
        }

    # --- erasure ------------------------------------------------------------------------

    def purge_document(self, doc_hash: str) -> dict[str, int]:
        """Erase a document and everything derived from it. GDPR erasure path.

        Returns per-table counts so a deletion can be evidenced rather than asserted -- an
        erasure you cannot prove happened is not much use to the person who requested it.
        """
        with self._connect() as conn:
            queue_n = conn.execute(
                "DELETE FROM review_queue WHERE doc_hash = ?", (doc_hash,)
            ).rowcount
            corr_n = conn.execute(
                "DELETE FROM corrections WHERE doc_hash = ?", (doc_hash,)
            ).rowcount
            extr_n = conn.execute(
                "DELETE FROM extractions WHERE doc_hash = ?", (doc_hash,)
            ).rowcount
        return {
            "extractions": extr_n, "review_queue": queue_n, "corrections": corr_n
        }

    def few_shot_documents(
        self, schema_id: str, corpus_documents: list[Document], limit: int = 3
    ) -> list[Document]:
        """Turn human-verified corrections into few-shot examples.

        Only documents in the **train** split are eligible; `assert_promptable` is called on
        the result so a correction made on a test document can never leak into a prompt and
        quietly inflate the next accuracy number.
        """
        from ledger.corpus import assert_promptable

        verified = self.ground_truth(schema_id)
        by_hash = {d.doc_hash: d for d in corpus_documents}

        chosen = []
        for doc_hash, fields in verified.items():
            doc = by_hash.get(doc_hash)
            if doc is None or not doc.promptable:
                continue
            chosen.append(
                type(doc)(
                    doc_id=doc.doc_id, path=doc.path, doc_hash=doc.doc_hash,
                    split=doc.split, gold={**doc.gold, **fields}, meta=doc.meta,
                )
            )
            if len(chosen) >= limit:
                break

        assert_promptable(chosen)
        return chosen
