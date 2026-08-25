"""Corpus loading with leakage-proof splits.

My organisation has lost three campaigns to an unverified measuring instrument. This module
is the countermeasure, and it is written as an *enforcement*, not a guideline:

* Split assignment is derived from the document's own content hash, so it is stable,
  reproducible, and **independently checkable by anyone** -- a reviewer can recompute which
  split a document belongs to without trusting our manifest.
* `assert_promptable()` raises on any attempt to put a `cal` or `test` document into a
  prompt. Few-shot leakage is the single most common way document-AI accuracy gets inflated,
  and a policy note in a README does not prevent it. A raised exception does.

See `docs/ACCURACY_SPEC.md` §3.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

__all__ = [
    "Corpus",
    "Document",
    "LeakageError",
    "Split",
    "assert_promptable",
    "split_for_hash",
]

Split = Literal["train", "cal", "test"]

# 60 / 20 / 20, frozen in ACCURACY_SPEC §3. Buckets are contiguous over 0..999 so the
# mapping is trivially auditable by hand.
_SPLIT_BOUNDS: tuple[tuple[Split, int, int], ...] = (
    ("train", 0, 600),
    ("cal", 600, 800),
    ("test", 800, 1000),
)

PROMPTABLE_SPLITS: frozenset[str] = frozenset({"train"})


class LeakageError(RuntimeError):
    """Raised when held-out data was about to enter a prompt.

    This is a correctness failure, not a warning: any number produced after a leak is
    meaningless, so the run must stop rather than continue and report an inflated result.
    """


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def split_for_hash(doc_hash: str) -> Split:
    """Deterministic split from a document's content hash.

    Uses the hash's own entropy rather than a seeded RNG so the assignment survives library
    upgrades and can be recomputed by anyone with the file.
    """
    bucket = int(doc_hash[:8], 16) % 1000
    for name, lo, hi in _SPLIT_BOUNDS:
        if lo <= bucket < hi:
            return name
    raise AssertionError(f"unreachable bucket {bucket}")  # pragma: no cover


@dataclass(frozen=True)
class Document:
    """One corpus document plus its ground truth."""

    doc_id: str
    path: Path
    doc_hash: str
    split: Split
    gold: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_path(
        cls,
        path: str | Path,
        gold: dict[str, Any] | None = None,
        *,
        doc_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> Document:
        p = Path(path)
        h = content_hash(p.read_bytes())
        return cls(
            doc_id=doc_id or p.stem,
            path=p,
            doc_hash=h,
            split=split_for_hash(h),
            gold=dict(gold or {}),
            meta=dict(meta or {}),
        )

    @property
    def promptable(self) -> bool:
        return self.split in PROMPTABLE_SPLITS


def assert_promptable(doc: Document | Sequence[Document]) -> None:
    """Guard every path that builds prompt content. Raises `LeakageError` on held-out data.

    Call this at the boundary where a document becomes prompt text -- few-shot selection,
    example rendering, prompt caching. Cheap to call, and the only thing standing between us
    and an accuracy number that means nothing.
    """
    docs = [doc] if isinstance(doc, Document) else list(doc)
    offenders = [d for d in docs if not d.promptable]
    if offenders:
        detail = ", ".join(f"{d.doc_id}({d.split})" for d in offenders[:5])
        more = f" and {len(offenders) - 5} more" if len(offenders) > 5 else ""
        raise LeakageError(
            f"held-out documents were about to enter a prompt: {detail}{more}. "
            f"Only {sorted(PROMPTABLE_SPLITS)} may be used as few-shot examples "
            f"(ACCURACY_SPEC §3)."
        )


@dataclass
class Corpus:
    """A named set of documents with ground truth, partitioned by content hash."""

    name: str
    documents: list[Document] = field(default_factory=list)
    root: Path | None = None

    def __len__(self) -> int:
        return len(self.documents)

    def __iter__(self) -> Iterator[Document]:
        return iter(self.documents)

    # --- splits -------------------------------------------------------------------------

    def split(self, which: Split) -> list[Document]:
        return [d for d in self.documents if d.split == which]

    def few_shot_pool(self) -> list[Document]:
        """The ONLY sanctioned source of few-shot examples.

        Re-asserts the guard rather than trusting the filter above it: if the split logic is
        ever changed, this still fails loudly instead of quietly leaking.
        """
        pool = self.split("train")
        assert_promptable(pool)
        return pool

    def calibration_halves(self) -> tuple[list[Document], list[Document]]:
        """Split `cal` into disjoint fit / threshold halves, **by document**.

        Two documented failure modes converge here (ACCURACY_SPEC §4):
        fitting the score and its threshold on the same fields transfers the score's
        optimism into the threshold, and splitting by *field* rather than *document*
        violates exchangeability because fields cluster within a document.
        """
        cal = sorted(self.split("cal"), key=lambda d: d.doc_hash)
        # Second-order hash bit, so the fit/threshold halving is independent of the
        # train/cal/test bucketing that used the first 8 hex digits.
        fit = [d for d in cal if int(d.doc_hash[8:16], 16) % 2 == 0]
        thresh = [d for d in cal if int(d.doc_hash[8:16], 16) % 2 == 1]
        return fit, thresh

    # --- integrity ----------------------------------------------------------------------

    def split_manifest_hash(self) -> str:
        """Hash of the (doc_id, hash, split) assignment. Printed in every report.

        Makes a silently re-split corpus detectable after the fact: two reports with
        different manifest hashes did not measure the same thing.
        """
        rows = sorted((d.doc_id, d.doc_hash, d.split) for d in self.documents)
        return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]

    def counts(self) -> dict[str, int]:
        return {name: len(self.split(name)) for name, _, _ in _SPLIT_BOUNDS}

    def verify(self) -> list[str]:
        """Integrity problems that would invalidate a run. Empty list means clean."""
        problems: list[str] = []

        seen: dict[str, str] = {}
        for d in self.documents:
            if d.doc_hash in seen and seen[d.doc_hash] != d.doc_id:
                # The same bytes under two ids would land in the same split, but would
                # double-count in every metric.
                problems.append(f"duplicate content: {d.doc_id} and {seen[d.doc_hash]}")
            seen[d.doc_hash] = d.doc_id

            expected = split_for_hash(d.doc_hash)
            if d.split != expected:
                problems.append(
                    f"{d.doc_id}: split {d.split!r} does not match its content hash "
                    f"(expected {expected!r}) -- manifest may have been hand-edited"
                )

        counts = self.counts()
        for name in ("cal", "test"):
            if counts[name] == 0 and len(self.documents) > 0:
                problems.append(f"split {name!r} is empty; no valid measurement is possible")
        return problems

    # --- io -----------------------------------------------------------------------------

    @classmethod
    def from_manifest(cls, path: str | Path) -> Corpus:
        """Load from `manifest.json`. Verifies every document hash against the file on disk.

        Documents are never committed, so a manifest is the only thing under version control.
        A manifest that has drifted from the files it names must fail loudly.
        """
        mpath = Path(path)
        data = json.loads(mpath.read_text(encoding="utf-8"))
        root = mpath.parent

        documents: list[Document] = []
        mismatches: list[str] = []
        for entry in data["documents"]:
            doc_path = (root / entry["path"]).resolve()
            if not doc_path.exists():
                mismatches.append(f"{entry['doc_id']}: file missing at {doc_path}")
                continue
            actual = content_hash(doc_path.read_bytes())
            if actual != entry["doc_hash"]:
                mismatches.append(
                    f"{entry['doc_id']}: content hash mismatch "
                    f"(manifest {entry['doc_hash'][:12]}, file {actual[:12]})"
                )
                continue
            documents.append(
                Document(
                    doc_id=entry["doc_id"],
                    path=doc_path,
                    doc_hash=actual,
                    split=split_for_hash(actual),
                    gold=entry.get("gold", {}),
                    meta=entry.get("meta", {}),
                )
            )

        if mismatches:
            raise ValueError(
                f"corpus {data.get('name', mpath)} failed integrity check:\n  "
                + "\n  ".join(mismatches)
            )
        return cls(name=data.get("name", mpath.parent.name), documents=documents, root=root)

    def write_manifest(self, path: str | Path) -> None:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        root = out.parent
        payload = {
            "name": self.name,
            "split_manifest_hash": self.split_manifest_hash(),
            "counts": self.counts(),
            "documents": [
                {
                    "doc_id": d.doc_id,
                    "path": _relative_or_absolute(d.path, root),
                    "doc_hash": d.doc_hash,
                    "split": d.split,
                    "gold": d.gold,
                    "meta": d.meta,
                }
                for d in sorted(self.documents, key=lambda d: d.doc_id)
            ],
        }
        out.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")


def _relative_or_absolute(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path.resolve())
