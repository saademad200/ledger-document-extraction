"""Tests for the review queue, the correction loop, and erasure.

The load-bearing behaviour here is that corrections **survive re-extraction**. An engine that
loses what humans taught it the moment its prompts improve is the opposite of one that learns
from corrections, and the bug is invisible until the second release.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.conftest import TRUTH, FakeBackend
from tests.test_engine import make_certificate

from ledger.corpus import LeakageError
from ledger.engine import Decision, LedgerEngine
from ledger.review import ReviewStore
from ledger.schema import DocumentSchema


@pytest.fixture
def store(tmp_path: Path) -> ReviewStore:
    return ReviewStore(tmp_path / "review.sqlite")


def run_engine(
    schema: DocumentSchema, pdf: Path, values: dict[str, Any], threshold: float = 0.3
) -> Any:
    engine = LedgerEngine(schema, FakeBackend([values]), certificate=make_certificate(threshold))
    return engine.process(pdf)


class TestQueue:
    def test_only_non_accepted_fields_are_queued(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        invented = dict(TRUTH) | {"purchase_order_number": "PO-99999"}
        result = run_engine(invoice_schema, invoice_pdf, invented)
        store.record(result)

        queued = {i.field_path for i in store.pending()}
        accepted = {f.name for f in result.fields if f.decision is Decision.AUTO_ACCEPT}
        assert queued & accepted == set()
        assert "purchase_order_number" in queued

    def test_queue_carries_what_a_reviewer_needs(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """A flagged field with no reason and no location is a reviewer's whole afternoon."""
        invented = dict(TRUTH) | {"purchase_order_number": "PO-99999"}
        store.record(run_engine(invoice_schema, invoice_pdf, invented))
        item = next(i for i in store.pending() if i.field_path == "purchase_order_number")
        assert item.reasons
        assert item.anchor_kind == "absent"
        assert item.confidence > 0

    def test_lowest_confidence_first(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        store.record(run_engine(invoice_schema, invoice_pdf, dict(TRUTH), threshold=0.99))
        confidences = [i.confidence for i in store.pending()]
        assert confidences == sorted(confidences)


class TestCorrections:
    def test_a_correction_is_recorded_and_closes_the_item(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        invented = dict(TRUTH) | {"purchase_order_number": "PO-99999"}
        store.record(run_engine(invoice_schema, invoice_pdf, invented))
        item = next(i for i in store.pending() if i.field_path == "purchase_order_number")

        correction = store.submit_correction(item.id, None, reviewer="reviewer-1")
        assert correction.was_wrong is True
        assert not [i for i in store.pending() if i.id == item.id]

    def test_a_confirmation_is_also_recorded(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """Keeping only corrections would give the confidence model a training set made
        entirely of failures."""
        store.record(run_engine(invoice_schema, invoice_pdf, dict(TRUTH), threshold=0.99))
        item = store.pending()[0]
        correction = store.submit_correction(item.id, item.value)
        assert correction.was_wrong is False
        assert len(store.corrections(invoice_schema.id)) == 1

    def test_corrections_survive_re_extraction(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """THE test for this module.

        Corrections are keyed to (schema, document content, field) -- not to an extraction
        run. Improve the prompts, re-run the corpus, and what humans taught the system must
        still be there. Keyed to the run, the engine that "learns from corrections" silently
        forgets them on the first improvement.
        """
        invented = dict(TRUTH) | {"purchase_order_number": "PO-99999"}
        store.record(run_engine(invoice_schema, invoice_pdf, invented))
        item = next(i for i in store.pending() if i.field_path == "purchase_order_number")
        store.submit_correction(item.id, None, reviewer="reviewer-1")

        # Re-extract the same document under a "new prompt version".
        store.record(run_engine(invoice_schema, invoice_pdf, dict(TRUTH)))

        surviving = store.corrections(invoice_schema.id)
        assert len(surviving) == 1
        assert surviving[0].field_path == "purchase_order_number"

    def test_corrections_accumulate_into_ground_truth(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        store.record(run_engine(invoice_schema, invoice_pdf, dict(TRUTH), threshold=0.99))
        for item in store.pending():
            store.submit_correction(item.id, item.value)
        truth = store.ground_truth(invoice_schema.id)
        assert len(truth) == 1
        assert len(next(iter(truth.values()))) >= 5

    def test_field_priors_reflect_correction_history(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """A field humans keep correcting is a field to trust less."""
        store.record(run_engine(invoice_schema, invoice_pdf, dict(TRUTH), threshold=0.99))
        items = {i.field_path: i for i in store.pending()}
        store.submit_correction(items["total_amount"].id, items["total_amount"].value)
        store.submit_correction(items["subtotal"].id, "CHANGED")

        priors = store.field_priors(invoice_schema.id)
        assert priors["total_amount"] > priors["subtotal"]
        assert all(0.0 < v < 1.0 for v in priors.values())  # smoothed, never absolute


class TestFewShotSafety:
    def test_few_shot_examples_come_only_from_train(
        self, store: ReviewStore, invoice_schema: DocumentSchema, tmp_path: Path
    ) -> None:
        """A correction made on a test document must never reach a prompt."""
        from ledger.corpus import Document

        docs = []
        for i in range(60):
            p = tmp_path / f"d{i}.txt"
            p.write_bytes(f"content-{i}".encode())
            docs.append(Document.from_path(p, gold={"total_amount": "1"}))

        chosen = store.few_shot_documents(invoice_schema.id, docs, limit=3)
        assert all(d.split == "train" for d in chosen)

    def test_leakage_guard_is_re_asserted(
        self, store: ReviewStore, invoice_schema: DocumentSchema, tmp_path: Path
    ) -> None:
        from ledger.corpus import Document, assert_promptable

        p = tmp_path / "x.txt"
        p.write_bytes(b"content-1")
        doc = Document.from_path(p)
        if doc.promptable:
            pytest.skip("this fixture happened to land in train")
        with pytest.raises(LeakageError):
            assert_promptable([doc])


class TestAudit:
    def test_audit_trail_reconstructs_every_decision(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        result = run_engine(invoice_schema, invoice_pdf, dict(TRUTH))
        store.record(result)
        trail = store.audit_trail(result.doc_hash)
        assert len(trail) == 1
        entry = trail[0]
        assert entry["certificate_id"] and entry["schema_version"]
        assert entry["normalisation_spec_hash"]
        assert all("provenance" in f for f in entry["fields"])

    def test_re_extraction_appends_rather_than_overwrites(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """An audit record you can overwrite is not an audit record."""
        r1 = run_engine(invoice_schema, invoice_pdf, dict(TRUTH))
        store.record(r1)
        store.record(run_engine(invoice_schema, invoice_pdf, dict(TRUTH)))
        assert len(store.audit_trail(r1.doc_hash)) == 2


class TestErasure:
    def test_purge_removes_everything_derived_from_a_document(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """The half of PII handling that gets forgotten and that regulators ask about."""
        result = run_engine(invoice_schema, invoice_pdf, dict(TRUTH), threshold=0.99)
        store.record(result)
        item = store.pending()[0]
        store.submit_correction(item.id, item.value)

        counts = store.purge_document(result.doc_hash)
        assert counts["extractions"] == 1
        assert counts["review_queue"] > 0
        assert counts["corrections"] > 0

        assert store.audit_trail(result.doc_hash) == []
        assert store.pending() == []
        assert store.corrections(invoice_schema.id) == []

    def test_purge_is_scoped_to_one_document(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path,
        scanned_invoice_png: Path,
    ) -> None:
        a = run_engine(invoice_schema, invoice_pdf, dict(TRUTH))
        b = run_engine(invoice_schema, scanned_invoice_png, dict(TRUTH))
        store.record(a)
        store.record(b)
        store.purge_document(a.doc_hash)
        assert store.audit_trail(b.doc_hash) != []

    def test_document_bytes_are_never_stored(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """Only hashes. The queue holds extracted values, which is why purge exists."""
        store.record(run_engine(invoice_schema, invoice_pdf, dict(TRUTH)))
        raw = Path(store.path).read_bytes()
        assert invoice_pdf.read_bytes()[:200] not in raw


class TestStats:
    def test_stats_summarise_the_queue(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        store.record(run_engine(invoice_schema, invoice_pdf, dict(TRUTH), threshold=0.99))
        s = store.stats(invoice_schema.id)
        assert s["extractions"] == 1
        assert s["queue"]["pending"] > 0

    def test_a_fully_accepted_document_queues_nothing(
        self, store: ReviewStore, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """The happy path: a clean document should not create reviewer work."""
        store.record(run_engine(invoice_schema, invoice_pdf, dict(TRUTH), threshold=0.3))
        s = store.stats(invoice_schema.id)
        assert s["queue"] == {}
        assert s["straight_through"] == 1
