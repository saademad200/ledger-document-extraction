"""Tests for leakage-proof corpus splitting.

The guard is the point: these tests assert that held-out data *cannot* reach a prompt, not
merely that it usually does not.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ledger.corpus import (
    Corpus,
    Document,
    LeakageError,
    assert_promptable,
    content_hash,
    split_for_hash,
)


def make_doc(tmp_path: Path, name: str, content: bytes) -> Document:
    p = tmp_path / name
    p.write_bytes(content)
    return Document.from_path(p, gold={"total": "1"})


def build_corpus(tmp_path: Path, n: int = 200) -> Corpus:
    docs = [make_doc(tmp_path, f"doc{i}.txt", f"content-{i}".encode()) for i in range(n)]
    return Corpus(name="synthetic", documents=docs, root=tmp_path)


class TestSplitAssignment:
    def test_deterministic_from_content(self) -> None:
        h = content_hash(b"the same bytes")
        assert split_for_hash(h) == split_for_hash(h)

    def test_identical_content_lands_in_the_same_split(self, tmp_path: Path) -> None:
        """Otherwise a duplicated document could be in train AND test simultaneously."""
        a = make_doc(tmp_path, "a.txt", b"identical")
        b = make_doc(tmp_path, "b.txt", b"identical")
        assert a.split == b.split

    def test_independently_recomputable(self, tmp_path: Path) -> None:
        """A reviewer can verify a document's split without trusting our manifest."""
        doc = make_doc(tmp_path, "x.txt", b"payload")
        assert doc.split == split_for_hash(content_hash((tmp_path / "x.txt").read_bytes()))

    def test_roughly_respects_the_declared_60_20_20(self, tmp_path: Path) -> None:
        corpus = build_corpus(tmp_path, 600)
        counts = corpus.counts()
        assert counts["train"] / 600 == pytest.approx(0.60, abs=0.06)
        assert counts["cal"] / 600 == pytest.approx(0.20, abs=0.05)
        assert counts["test"] / 600 == pytest.approx(0.20, abs=0.05)


class TestLeakageGuard:
    def test_train_documents_pass(self, tmp_path: Path) -> None:
        corpus = build_corpus(tmp_path)
        assert_promptable(corpus.split("train"))  # must not raise

    def test_test_documents_raise(self, tmp_path: Path) -> None:
        corpus = build_corpus(tmp_path)
        with pytest.raises(LeakageError, match="held-out"):
            assert_promptable(corpus.split("test"))

    def test_calibration_documents_raise(self, tmp_path: Path) -> None:
        """Calibration data in a prompt corrupts the threshold as surely as test data does."""
        corpus = build_corpus(tmp_path)
        with pytest.raises(LeakageError):
            assert_promptable(corpus.split("cal"))

    def test_one_bad_document_poisons_the_batch(self, tmp_path: Path) -> None:
        corpus = build_corpus(tmp_path)
        mixed = corpus.split("train")[:5] + corpus.split("test")[:1]
        with pytest.raises(LeakageError):
            assert_promptable(mixed)

    def test_few_shot_pool_is_train_only(self, tmp_path: Path) -> None:
        corpus = build_corpus(tmp_path)
        assert {d.split for d in corpus.few_shot_pool()} == {"train"}

    def test_error_message_names_the_offenders(self, tmp_path: Path) -> None:
        corpus = build_corpus(tmp_path)
        offender = corpus.split("test")[0]
        with pytest.raises(LeakageError, match=offender.doc_id):
            assert_promptable(offender)


class TestCalibrationHalves:
    def test_halves_are_disjoint(self, tmp_path: Path) -> None:
        """Score fitting and threshold selection must never share a document."""
        corpus = build_corpus(tmp_path, 400)
        fit, thresh = corpus.calibration_halves()
        assert not ({d.doc_id for d in fit} & {d.doc_id for d in thresh})

    def test_halves_cover_calibration_exactly(self, tmp_path: Path) -> None:
        corpus = build_corpus(tmp_path, 400)
        fit, thresh = corpus.calibration_halves()
        assert len(fit) + len(thresh) == len(corpus.split("cal"))

    def test_halving_is_independent_of_the_split_bucketing(self, tmp_path: Path) -> None:
        """Uses different hash digits, so the halves are not correlated with the split edge."""
        corpus = build_corpus(tmp_path, 400)
        fit, thresh = corpus.calibration_halves()
        assert len(fit) > 0 and len(thresh) > 0

    def test_halving_is_stable_across_calls(self, tmp_path: Path) -> None:
        corpus = build_corpus(tmp_path, 400)
        a, _ = corpus.calibration_halves()
        b, _ = corpus.calibration_halves()
        assert [d.doc_id for d in a] == [d.doc_id for d in b]


class TestIntegrity:
    def test_clean_corpus_verifies(self, tmp_path: Path) -> None:
        assert build_corpus(tmp_path, 100).verify() == []

    def test_hand_edited_split_is_detected(self, tmp_path: Path) -> None:
        """The manifest cannot be quietly re-split to flatter numbers."""
        corpus = build_corpus(tmp_path, 50)
        victim = corpus.split("test")[0]
        corpus.documents = [
            Document(
                doc_id=victim.doc_id, path=victim.path, doc_hash=victim.doc_hash,
                split="train", gold=victim.gold,
            )
            if d.doc_id == victim.doc_id else d
            for d in corpus.documents
        ]
        problems = corpus.verify()
        assert any("does not match its content hash" in p for p in problems)

    def test_duplicate_content_is_flagged(self, tmp_path: Path) -> None:
        """Same bytes under two ids double-counts in every metric."""
        corpus = Corpus(
            name="dupes",
            documents=[
                make_doc(tmp_path, "a.txt", b"same"),
                make_doc(tmp_path, "b.txt", b"same"),
            ],
        )
        assert any("duplicate content" in p for p in corpus.verify())

    def test_empty_test_split_is_flagged(self, tmp_path: Path) -> None:
        train_only = [d for d in build_corpus(tmp_path, 60) if d.split == "train"]
        problems = Corpus(name="x", documents=train_only).verify()
        assert any("'test' is empty" in p or "test' is empty" in p for p in problems)


class TestManifest:
    def test_roundtrip(self, tmp_path: Path) -> None:
        corpus = build_corpus(tmp_path, 30)
        manifest = tmp_path / "manifest.json"
        corpus.write_manifest(manifest)
        loaded = Corpus.from_manifest(manifest)
        assert len(loaded) == len(corpus)
        assert loaded.split_manifest_hash() == corpus.split_manifest_hash()

    def test_tampered_file_fails_the_hash_check(self, tmp_path: Path) -> None:
        """A manifest that has drifted from the files it names must fail loudly."""
        corpus = build_corpus(tmp_path, 10)
        manifest = tmp_path / "manifest.json"
        corpus.write_manifest(manifest)
        (tmp_path / "doc0.txt").write_bytes(b"tampered")
        with pytest.raises(ValueError, match="content hash mismatch"):
            Corpus.from_manifest(manifest)

    def test_missing_file_is_reported(self, tmp_path: Path) -> None:
        corpus = build_corpus(tmp_path, 10)
        manifest = tmp_path / "manifest.json"
        corpus.write_manifest(manifest)
        (tmp_path / "doc0.txt").unlink()
        with pytest.raises(ValueError, match="file missing"):
            Corpus.from_manifest(manifest)

    def test_manifest_hash_changes_when_split_changes(self, tmp_path: Path) -> None:
        """Two reports with different manifest hashes did not measure the same thing."""
        a = build_corpus(tmp_path, 30)
        b = Corpus(name="synthetic", documents=a.documents[:-1])
        assert a.split_manifest_hash() != b.split_manifest_hash()

    def test_manifest_is_valid_json_with_counts(self, tmp_path: Path) -> None:
        corpus = build_corpus(tmp_path, 30)
        manifest = tmp_path / "manifest.json"
        corpus.write_manifest(manifest)
        data = json.loads(manifest.read_text())
        assert set(data["counts"]) == {"train", "cal", "test"}
