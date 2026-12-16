"""Ingestion -- turn a file into page evidence the rest of the engine can reason over.

The important output is not the rendered image; it is `PageEvidence.text` and its token
boxes. That text is the ground the anchor stands on: it is how we check, without a model
call, that a value the model returned actually appears on the page it claims to have read it
from. A document with no recoverable text is a document where our strongest hallucination
defence is unavailable, and the engine needs to know that explicitly rather than discover it
implicitly -- hence `text_layer` on every page.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from PIL import Image

__all__ = [
    "DocumentRejected",
    "Ingestor",
    "PageEvidence",
    "PageTooLarge",
    "Token",
    "TooManyPages",
    "ingest",
]

TextLayer = Literal["native", "ocr", "none", "unavailable"]

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp"})

# Hard ceiling on pages, checked BEFORE any per-page work. `ledger.extract` caps what the
# MODEL sees at 20 pages, but ingestion happily ran pdfplumber word extraction, 200-DPI
# rasterisation and OCR over every page of the file. A valid 0.27 MB 3,000-page PDF -- under
# 1% of the API's upload limit -- did not finish in three minutes. The size limit could not
# prevent it because page count and byte count are unrelated.
MAX_PAGES = 200

# Hard ceiling on the pixels ONE page may rasterise to, or an uploaded image may decode to.
# Neither the byte cap nor the page cap bounds this: a valid 2 KB PDF can declare a single
# 200,000-point-square page, which pdftoppm at 200 DPI would faithfully try to rasterise to
# ~300 gigapixels; a 70-byte PNG can declare 20,000 x 20,000 and decode to 1.2 GB. Both pass
# every other gate. 50 megapixels is about three A3 pages at 300 DPI -- well above anything a
# document scanner produces, well below anything that hurts a worker.
MAX_RENDER_PIXELS = 50_000_000

# Pillow's own decompression-bomb guard, set explicitly rather than inherited: it warns above
# this value and raises `DecompressionBombError` above twice it. `_ingest_image` checks the
# same limit itself so the refusal is a `PageTooLarge` with a clear message, not a warning
# that scrolls past, and so the check runs BEFORE OCR decodes the file with OpenCV, which has
# no such guard at all.
Image.MAX_IMAGE_PIXELS = MAX_RENDER_PIXELS


class DocumentRejected(ValueError):
    """Ingestion refused the document before doing the expensive work.

    `detail` is safe to hand straight to an API caller: it names the limit that was hit and
    never a path. The exception message itself may name the file, for CLI users.
    """

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = detail if detail is not None else message


class TooManyPages(DocumentRejected):
    """The document has more pages than ingestion will process."""


class PageTooLarge(DocumentRejected):
    """A page or image would rasterise to more pixels than ingestion will hold in memory."""


# A text layer is worth searching only when it holds at least this many letters/digits
# spread over at least two tokens. One glyph, a bare page number or a watermark fragment is
# not a text layer, and a page that fails this is rendered and OCR'd like a scan. The bar is
# deliberately low: a sparse page is still readable text, and the failure being guarded is
# the single artefact glyph that turned every value on a scan into an invention charge.
MIN_USABLE_TEXT_CHARS = 8
MIN_USABLE_TEXT_TOKENS = 2


def usable_text(text: str) -> bool:
    return (
        sum(ch.isalnum() for ch in text) >= MIN_USABLE_TEXT_CHARS
        and len(text.split()) >= MIN_USABLE_TEXT_TOKENS
    )


@dataclass(frozen=True)
class Token:
    """One word with its position on the page, in PDF points, origin top-left."""

    text: str
    x0: float
    top: float
    x1: float
    bottom: float

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x0, self.top, self.x1, self.bottom)


@dataclass
class PageEvidence:
    """Everything we know about one page before any model sees it."""

    page_number: int  # 1-indexed, matching how a human refers to a page
    text: str = ""
    tokens: list[Token] = field(default_factory=list)
    width: float = 0.0
    height: float = 0.0
    text_layer: TextLayer = "none"
    image_path: Path | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def has_text(self) -> bool:
        """Whether the anchor's strongest check is available for this page.

        "Available" means USABLE: a page whose text layer is one stray glyph (a page number,
        a watermark fragment, a form-field artefact) has no text to search, and treating it
        as searchable turned every value on that page into an "appears nowhere" verdict --
        an invention charge with nothing behind it.
        """
        return usable_text(self.text)

    def as_dict(self) -> dict[str, Any]:
        return {
            "page_number": self.page_number,
            "text_layer": self.text_layer,
            "n_tokens": len(self.tokens),
            "n_chars": len(self.text),
            "width": self.width,
            "height": self.height,
            "has_image": self.image_path is not None,
        }


@dataclass
class IngestResult:
    doc_hash: str
    path: Path
    pages: list[PageEvidence]
    kind: Literal["pdf", "image"]
    warnings: list[str] = field(default_factory=list)

    @property
    def n_pages(self) -> int:
        return len(self.pages)
    # Set only by the `ingest()` wrapper: a directory of copied page renders this result owns.
    owned_dir: Path | None = None

    def release(self) -> None:
        """Delete page renders this result owns. Idempotent; a no-op for Ingestor-managed
        results, whose renders belong to the Ingestor's own temp dir."""
        if self.owned_dir is not None:
            shutil.rmtree(self.owned_dir, ignore_errors=True)
            self.owned_dir = None
            for page in self.pages:
                page.image_path = None

    def __enter__(self) -> IngestResult:
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()

    @property
    def native_text_available(self) -> bool:
        """True only if EVERY page has a NATIVE text layer.

        Deliberately strict on two counts. A mixed document where page 3 is a scan cannot
        use the fast path wholesale -- that would skip escalation exactly where escalation
        was needed. And OCR text does not count: it is good enough to anchor against, but
        not good enough to skip the cross-check on.
        """
        return bool(self.pages) and all(p.text_layer == "native" for p in self.pages)

    @property
    def any_text_available(self) -> bool:
        """Whether anchoring can run at all, from any source."""
        return any(p.has_text for p in self.pages)

    @property
    def ocr_used(self) -> bool:
        return any(p.text_layer == "ocr" for p in self.pages)

    def full_text(self) -> str:
        return "\n\n".join(p.text for p in self.pages)

    def as_dict(self) -> dict[str, Any]:
        return {
            "doc_hash": self.doc_hash,
            "path": str(self.path),
            "kind": self.kind,
            "n_pages": self.n_pages,
            "native_text_available": self.native_text_available,
            "ocr_used": self.ocr_used,
            "pages": [p.as_dict() for p in self.pages],
            "warnings": self.warnings,
        }


class Ingestor:
    """Reads PDFs and images into `PageEvidence`.

    Rasterisation is lazy: PDFs with a usable text layer never need to be rendered, which is
    both the cost fast-path and the accuracy fast-path.
    """

    def __init__(
        self,
        *,
        dpi: int = 200,
        render_dir: str | Path | None = None,
        ocr: bool = True,
        max_pages: int = MAX_PAGES,
        max_pixels: int = MAX_RENDER_PIXELS,
        discard_renders_after_ocr: bool = False,
        ocr_cache_dir: str | Path | None = None,
    ) -> None:
        self.dpi = dpi
        self.max_pages = max_pages
        self.max_pixels = max_pixels
        # A rendered page is needed twice: by OCR (here) and by the model (the engine sends
        # page images). The Shadow Audit never calls a model, so it can drop each document's
        # renders as soon as they have been read; on a 10k-document scan batch that is the
        # difference between a bounded temp dir and 12-37 GB of PNGs living until the run
        # ends (the one operational hazard the performance audit found). Off by default,
        # because the engine still needs the images after ingest.
        self.discard_renders_after_ocr = discard_renders_after_ocr
        # On by default: without a text layer the anchor cannot run, and the primary
        # hallucination defence is silently unavailable on exactly the hardest documents.
        self.use_ocr = ocr
        # Where OCR results are kept: the transcript cache's `ocr` folder when that cache is
        # on (`ledger.backends.ocr_cache_dir`), else None, and then nothing is written.
        self.ocr_cache_dir = Path(ocr_cache_dir) if ocr_cache_dir is not None else None
        self._ocr_engine: Any | None = None
        self._render_dir = Path(render_dir) if render_dir else None
        self._owns_render_dir = render_dir is None
        self._tempdir: tempfile.TemporaryDirectory[str] | None = None

    # --- lifecycle ----------------------------------------------------------------------

    @property
    def render_dir(self) -> Path:
        if self._render_dir is None:
            self._tempdir = tempfile.TemporaryDirectory(prefix="ledger-render-")
            self._render_dir = Path(self._tempdir.name)
        self._render_dir.mkdir(parents=True, exist_ok=True)
        return self._render_dir

    @property
    def ocr_engine(self) -> Any | None:
        if not self.use_ocr:
            return None
        if self._ocr_engine is None:
            from ledger.ocr import OcrEngine, ocr_available

            if not ocr_available():
                return None
            self._ocr_engine = OcrEngine(cache_dir=self.ocr_cache_dir)
        return self._ocr_engine

    def _apply_ocr(self, pages: list[PageEvidence], warnings: list[str]) -> None:
        """Give text-less pages a text layer so values can be anchored against something.

        Only pages that have no text of their own are touched: a native text layer is
        strictly better evidence than OCR and must never be overwritten by it.
        """
        targets = [p for p in pages if not p.has_text and p.image_path is not None]
        if not targets:
            return
        engine = self.ocr_engine
        if engine is None:
            warnings.append(
                f"{len(targets)} page(s) have no text layer and OCR is unavailable: values "
                f"on those pages cannot be anchored, so nothing on them can be auto-accepted"
            )
            return

        for page in targets:
            assert page.image_path is not None
            result = engine.read(page.image_path)
            if not result.usable:
                warnings.append(
                    f"page {page.page_number}: OCR recovered no usable text; anchoring "
                    f"unavailable for this page"
                )
                continue
            page.text = result.text
            page.tokens = result.tokens
            page.text_layer = "ocr"
            page.meta["ocr_confidence"] = round(result.mean_confidence, 4)
            page.meta["ocr_boxes"] = result.n_boxes

    def close(self) -> None:
        if self._tempdir is not None:
            self._tempdir.cleanup()
            self._tempdir = None
            self._render_dir = None

    def __enter__(self) -> Ingestor:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- entry point --------------------------------------------------------------------

    def ingest(self, path: str | Path, *, render: bool | None = None) -> IngestResult:
        """Read a document.

        `render=None` renders only when there is no text layer to fall back on; `True` forces
        rasterisation (needed when we want the model to *see* the page rather than read its
        text), `False` never renders.
        """
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(p)
        doc_hash = hashlib.sha256(p.read_bytes()).hexdigest()

        if p.suffix.lower() == ".pdf":
            return self._ingest_pdf(p, doc_hash, render=render)
        if p.suffix.lower() in IMAGE_SUFFIXES:
            return self._ingest_image(p, doc_hash)
        raise ValueError(f"unsupported document type {p.suffix!r} ({p.name})")

    # --- pdf ----------------------------------------------------------------------------

    def _ingest_pdf(
        self, path: Path, doc_hash: str, *, render: bool | None
    ) -> IngestResult:
        warnings: list[str] = []
        pages: list[PageEvidence] = []

        # Before ANY per-page work. Counting is cheap; rasterising and OCR are not.
        self._reject_oversized_pdf(path)

        try:
            import pdfplumber
        except ImportError:
            warnings.append(
                "pdfplumber not installed: no text layer, no anchoring. "
                "Every field loses its strongest hallucination check."
            )
            return self._pdf_without_text(path, doc_hash, warnings)

        try:
            with pdfplumber.open(str(path)) as pdf:
                for i, page in enumerate(pdf.pages, start=1):
                    text = page.extract_text() or ""
                    tokens = [
                        Token(
                            text=w["text"],
                            x0=float(w["x0"]),
                            top=float(w["top"]),
                            x1=float(w["x1"]),
                            bottom=float(w["bottom"]),
                        )
                        for w in page.extract_words()
                    ]
                    pages.append(
                        PageEvidence(
                            page_number=i,
                            text=text,
                            tokens=tokens,
                            width=float(page.width),
                            height=float(page.height),
                            text_layer="native" if usable_text(text) else "none",
                        )
                    )
        except Exception as exc:  # a malformed PDF must degrade, not crash the batch
            warnings.append(f"pdfplumber failed to read {path.name}: {exc}")
            return self._pdf_without_text(path, doc_hash, warnings)

        needs_render = render is True or (render is None and not all(p.has_text for p in pages))
        if needs_render:
            rendered = self._render_pdf(path, doc_hash, warnings)
            for evidence in pages:
                evidence.image_path = rendered.get(evidence.page_number)

        if not any(p.has_text for p in pages):
            warnings.append(
                f"{path.name}: no native text layer (scanned or image-only)."
            )
        self._apply_ocr(pages, warnings)
        if needs_render and self.discard_renders_after_ocr:
            self._discard_renders(doc_hash, pages)
        return IngestResult(doc_hash=doc_hash, path=path, pages=pages, kind="pdf",
                            warnings=warnings)

    def _discard_renders(self, doc_hash: str, pages: list[PageEvidence]) -> None:
        """Delete this document's rendered pages; the OCR text they yielded stays on the
        page evidence, and the OCR cache is keyed by image hash so a re-run is not a re-OCR."""
        out_dir = self.render_dir / doc_hash[:16]
        shutil.rmtree(out_dir, ignore_errors=True)
        for page in pages:
            page.image_path = None

    def _reject_oversized_pdf(self, path: Path) -> None:
        """Count pages cheaply and refuse before doing per-page work.

        Uses pypdf's lazy reader rather than pdfplumber: counting must not cost the very
        work the cap exists to avoid.
        """
        try:
            from pypdf import PdfReader

            n_pages = len(PdfReader(str(path)).pages)
        except Exception:  # unreadable header -- let the normal path report it
            return
        if n_pages > self.max_pages:
            raise TooManyPages(
                f"{path.name} has {n_pages} pages; this build processes at most "
                f"{self.max_pages}. Split the document, or raise Ingestor(max_pages=...) "
                f"knowing that rendering and OCR cost scales linearly with pages.",
                detail=(
                    f"document has {n_pages} pages; this service processes at most "
                    f"{self.max_pages}. Split the document."
                ),
            )

    def _reject_oversized_render(self, path: Path) -> None:
        """Refuse to rasterise a page that would exceed the pixel budget at this DPI.

        Page count and byte size say nothing about page *area*: a valid few-kilobyte PDF can
        declare a page 200,000 points square, and pdftoppm would faithfully try to allocate
        the result. The page boxes are read lazily with pypdf -- the cheap check must not cost
        the work it prevents -- and the largest page is compared to the cap. pdftoppm renders
        the MediaBox by default, so that is the box measured.
        """
        try:
            from pypdf import PdfReader

            boxes = [
                (abs(float(page.mediabox.width)), abs(float(page.mediabox.height)))
                for page in PdfReader(str(path)).pages
            ]
        except Exception:  # unreadable -- pdftoppm reports it as a render warning
            return
        scale = self.dpi / 72.0
        for n, (w_pt, h_pt) in enumerate(boxes, start=1):
            pixels = int(w_pt * scale) * int(h_pt * scale)
            if pixels > self.max_pixels:
                raise PageTooLarge(
                    f"{path.name} page {n} is {w_pt:.0f} x {h_pt:.0f} pt, which at "
                    f"{self.dpi} DPI would rasterise to {pixels:,} pixels; this build renders "
                    f"at most {self.max_pixels:,}. Lower the DPI or split the page.",
                    detail=(
                        f"page {n} would render to {pixels:,} pixels at {self.dpi} DPI; this "
                        f"service renders at most {self.max_pixels:,} per page."
                    ),
                )

    def _pdf_without_text(
        self, path: Path, doc_hash: str, warnings: list[str]
    ) -> IngestResult:
        rendered = self._render_pdf(path, doc_hash, warnings)
        pages = [
            PageEvidence(page_number=n, text_layer="unavailable", image_path=img)
            for n, img in sorted(rendered.items())
        ]
        if not pages:
            pages = [PageEvidence(page_number=1, text_layer="unavailable")]
        self._apply_ocr(pages, warnings)
        return IngestResult(doc_hash=doc_hash, path=path, pages=pages, kind="pdf",
                            warnings=warnings)

    def _render_pdf(
        self, path: Path, doc_hash: str, warnings: list[str]
    ) -> dict[int, Path]:
        """Rasterise with poppler's pdftoppm (free, already on the box)."""
        # Before the tool check, so the refusal is the same with or without poppler.
        self._reject_oversized_render(path)
        if shutil.which("pdftoppm") is None:
            warnings.append(
                "pdftoppm not found (install poppler-utils); scanned pages cannot be rendered"
            )
            return {}

        out_dir = self.render_dir / doc_hash[:16]
        out_dir.mkdir(parents=True, exist_ok=True)
        prefix = out_dir / "page"

        try:
            subprocess.run(
                ["pdftoppm", "-png", "-r", str(self.dpi), str(path), str(prefix)],
                capture_output=True,
                check=True,
                timeout=300,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            warnings.append(f"pdftoppm failed on {path.name}: {exc}")
            return {}

        rendered: dict[int, Path] = {}
        for img in sorted(out_dir.glob("page-*.png")):
            try:
                rendered[int(img.stem.rsplit("-", 1)[1])] = img
            except (ValueError, IndexError):  # pragma: no cover - naming is poppler's
                continue
        return rendered

    # --- image --------------------------------------------------------------------------

    def _image_dimensions(self, path: Path) -> tuple[float, float]:
        """Read the declared size from the header and refuse a pixel flood before decoding.

        `Image.open` is lazy -- it parses the header, not the pixels -- so this costs nothing
        and runs BEFORE OCR, which decodes the file with OpenCV and has no bomb guard of its
        own. An undecodable image still degrades as before: size unknown, OCR reports it.
        """
        try:
            with warnings.catch_warnings():
                # Between the cap and twice the cap Pillow only warns; the explicit check
                # below turns that whole band into the same refusal, so the warning is noise.
                warnings.simplefilter("ignore", Image.DecompressionBombWarning)
                with Image.open(path) as img:
                    width, height = img.width, img.height
        except Image.DecompressionBombError as exc:
            raise PageTooLarge(
                f"{path.name} declares more than {2 * self.max_pixels:,} pixels; this build "
                f"decodes at most {self.max_pixels:,}.",
                detail=(
                    f"image declares more than {2 * self.max_pixels:,} pixels; this service "
                    f"decodes at most {self.max_pixels:,}."
                ),
            ) from exc
        except Exception:
            return 0.0, 0.0
        if width * height > self.max_pixels:
            raise PageTooLarge(
                f"{path.name} is {width} x {height} = {width * height:,} pixels; this build "
                f"decodes at most {self.max_pixels:,}. Downscale the image.",
                detail=(
                    f"image is {width} x {height} = {width * height:,} pixels; this service "
                    f"decodes at most {self.max_pixels:,}. Downscale the image."
                ),
            )
        return float(width), float(height)

    def _ingest_image(self, path: Path, doc_hash: str) -> IngestResult:
        width, height = self._image_dimensions(path)

        page = PageEvidence(
            page_number=1,
            text_layer="unavailable",  # an image has no text layer, by definition
            image_path=path,
            width=width,
            height=height,
        )
        warnings: list[str] = []
        self._apply_ocr([page], warnings)
        return IngestResult(
            doc_hash=doc_hash,
            path=path,
            pages=[page],
            kind="image",
            warnings=warnings,
        )


def ingest(path: str | Path, *, dpi: int = 200, render: bool | None = None) -> IngestResult:
    """Convenience wrapper. Rendered pages are copied into a directory the RESULT owns;
    call `result.release()` (or use it as a context manager) when done with the images.
    Prefer `with Ingestor() as ing: ing.ingest(...)` in anything long-running."""
    with Ingestor(dpi=dpi) as ing:
        result = ing.ingest(path, render=render)
        # Copy rendered pages out before the tempdir dies, else the paths dangle.
        if any(p.image_path is not None for p in result.pages) and ing._tempdir is not None:
            keep = Path(tempfile.mkdtemp(prefix="ledger-pages-"))
            for page in result.pages:
                if page.image_path is not None and page.image_path.exists():
                    dest = keep / page.image_path.name
                    shutil.copy2(page.image_path, dest)
                    page.image_path = dest
            result.owned_dir = keep
        return result
