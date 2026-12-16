"""Free OCR -- used as the *anchoring substrate*, and separately as the baseline to beat.

The interesting role is the first one, and it is not the obvious one.

On a photographed or scanned page there is no text layer, so `ledger.anchor` has nothing to
search and returns `no_text` for every field. That disables our primary hallucination defence
on exactly the documents where the model is most likely to hallucinate. OCR fixes that: it is
poor at *extraction* -- it has no idea which string is the invoice total -- but it is
perfectly adequate at producing a bag of tokens to check a candidate value against. Even
noisy OCR text supports a fuzzy anchor, and a fuzzy anchor still catches a value that is not
on the page at all.

So the division of labour is:
    vision model  -> decides WHAT the value is
    OCR           -> corroborates THAT the value is physically present
Neither can do the other's job, and neither can check itself.

The same engine then serves as the head-to-head baseline (`scripts/ocr_baseline.py`), which
is the honest comparison: OCR + rules is what a client gets for free.

RapidOCR (PaddleOCR models via onnxruntime) rather than Tesseract: it is pip-installable
with no system packages, so it needs no root, and it is a *stronger* baseline than Tesseract
-- which makes the head-to-head harder on us, not easier.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ledger.cachefiles import OCR_FOLDER, prepare_cache_folder, write_entry

if TYPE_CHECKING:
    from ledger.ingest import Token

log = logging.getLogger(__name__)

__all__ = ["OcrEngine", "OcrResult", "OcrUnavailable", "ocr_available"]


class OcrUnavailable(RuntimeError):
    """OCR was requested but the optional dependency is not installed."""


@dataclass
class OcrResult:
    text: str
    tokens: list[Token]
    mean_confidence: float
    n_boxes: int
    engine: str = "rapidocr"

    @property
    def usable(self) -> bool:
        """Enough recognised text to anchor against at all."""
        return self.n_boxes > 0 and len(self.text.strip()) > 10


def ocr_available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


class OcrEngine:
    """Lazy wrapper around RapidOCR, with an optional cache on disk.

    The model loads on first use (a second or two) and each page costs roughly a second, so
    a benchmark keeps results on disk by image content hash: re-running it must not re-OCR a
    corpus that has not changed. A result is the text read off the page, so it is kept only
    when a cache folder is given, normally the `ocr` subfolder of the transcript cache
    (`TranscriptCache.ocr_dir`, None when that cache is off). The folder is created owner-only,
    git-ignored and tagged (`ledger.cachefiles`) when the first result is written, so a run
    that needs no OCR leaves no folder. With no folder, nothing is written.
    """

    def __init__(self, cache_dir: str | Path | None = None) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._engine: Any | None = None

    def _load(self) -> Any:
        if self._engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR
            except ImportError as exc:
                raise OcrUnavailable(
                    "OCR needs rapidocr-onnxruntime: pip install 'ledger-extract[ocr]'. "
                    "Without it, photographed and scanned pages have no text layer, so "
                    "values cannot be anchored and every field falls back to review."
                ) from exc
            self._engine = RapidOCR()
        return self._engine

    def read(self, image_path: str | Path) -> OcrResult:
        from ledger.ingest import Token

        path = Path(image_path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:32]
        cache_file = self.cache_dir / f"{digest}.json" if self.cache_dir is not None else None

        if cache_file is not None and cache_file.exists():
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            return OcrResult(
                text=data["text"],
                tokens=[Token(**t) for t in data["tokens"]],
                mean_confidence=data["mean_confidence"],
                n_boxes=data["n_boxes"],
            )

        engine = self._load()
        try:
            boxes, _elapsed = engine(str(path))
        except Exception as exc:  # a bad image must degrade, not kill the batch
            log.warning("OCR failed on %s: %s", path.name, exc)
            return OcrResult(text="", tokens=[], mean_confidence=0.0, n_boxes=0)

        boxes = boxes or []
        tokens: list[Token] = []
        lines: list[str] = []
        confidences: list[float] = []

        for box, text, score in boxes:
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            # RapidOCR returns a recognised *line*, not a word. Split it so the anchor can
            # match sub-spans; the whole line's box is shared by its words, which is a
            # deliberate approximation -- good enough to locate a value on a page, and we
            # never claim word-level geometry from OCR.
            words = text.split()
            for word in words:
                tokens.append(Token(text=word, x0=min(xs), top=min(ys),
                                    x1=max(xs), bottom=max(ys)))
            lines.append(text)
            confidences.append(float(score))

        result = OcrResult(
            text="\n".join(lines),
            tokens=tokens,
            mean_confidence=sum(confidences) / len(confidences) if confidences else 0.0,
            n_boxes=len(boxes),
        )

        if self.cache_dir is not None:
            self._store(digest, result)
        return result

    def _store(self, digest: str, result: OcrResult) -> None:
        assert self.cache_dir is not None
        # The transcript cache folder first, then its `ocr` subfolder: both owner-only, so
        # page text never sits in a folder other users can list.
        if self.cache_dir.name == OCR_FOLDER:
            prepare_cache_folder(self.cache_dir.parent)
        prepare_cache_folder(self.cache_dir)
        write_entry(self.cache_dir, digest, json.dumps({
            "text": result.text,
            "tokens": [
                {"text": t.text, "x0": t.x0, "top": t.top, "x1": t.x1, "bottom": t.bottom}
                for t in result.tokens
            ],
            "mean_confidence": result.mean_confidence,
            "n_boxes": result.n_boxes,
        }))
