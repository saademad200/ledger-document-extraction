"""Rendered pages must not accumulate for the life of a batch on the model-call-free path."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ledger.ingest import Ingestor, ingest

pytestmark = pytest.mark.skipif(shutil.which("pdftoppm") is None, reason="needs poppler")


@pytest.fixture
def image_only_pdf(tmp_path: Path) -> Path:
    """A PDF with no text layer at all, so ingest must render it."""
    from reportlab.pdfgen import canvas

    path = tmp_path / "scan.pdf"
    c = canvas.Canvas(str(path), pagesize=(200, 200))
    c.rect(20, 20, 160, 160, fill=1)
    c.save()
    return path


def test_renders_are_discarded_per_document_when_asked(
    image_only_pdf: Path, tmp_path: Path,
) -> None:
    render_dir = tmp_path / "renders"
    with Ingestor(dpi=50, ocr=False, render_dir=render_dir, discard_renders_after_ocr=True) as ing:
        result = ing.ingest(image_only_pdf)
        assert all(p.image_path is None for p in result.pages)
        assert not list(render_dir.rglob("*.png"))


def test_renders_are_kept_by_default_for_the_model(
    image_only_pdf: Path, tmp_path: Path,
) -> None:
    render_dir = tmp_path / "renders"
    with Ingestor(dpi=50, ocr=False, render_dir=render_dir) as ing:
        result = ing.ingest(image_only_pdf)
        assert any(p.image_path is not None and p.image_path.exists() for p in result.pages)
        assert list(render_dir.rglob("*.png"))


def test_the_wrapper_result_owns_its_copies_and_can_release_them(image_only_pdf: Path) -> None:
    result = ingest(image_only_pdf, dpi=50)
    owned = result.owned_dir
    assert owned is not None and owned.exists()
    result.release()
    assert not owned.exists()
    assert all(p.image_path is None for p in result.pages)
    result.release()  # idempotent
