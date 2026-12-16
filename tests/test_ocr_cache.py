"""Where OCR results go (fixed in 0.2.1).

OCR reads the text off a photographed or scanned page, so a result on disk is page text.
Ledger 0.2.0 wrote every result to `.ledger_cache/ocr` in the working folder, readable by
others, whatever `--cache` or `--no-cache` said. Since 0.2.1 a result is kept only in the
transcript cache's `ocr` subfolder, owner-only, and only while that cache is on; with it off,
nothing is written. These tests use a stand-in for RapidOCR, so they run without its model.
"""

from __future__ import annotations

import stat
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import INVOICE_LINES, TRUTH, FakeBackend

import ledger.cli as cli_module
import ledger.ocr as ocr_module
from ledger.backends import TranscriptCache, ocr_cache_dir
from ledger.cachefiles import CACHEDIR_TAG, purge
from ledger.ingest import Ingestor
from ledger.ocr import OcrEngine

REPO = Path(__file__).resolve().parents[1]
SCHEMA = REPO / "configs" / "invoice.json"


class StandInOcr:
    """Answers like RapidOCR: one box per line of the conftest invoice. Counts its calls."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, path: str) -> tuple[list[Any], float]:
        self.calls += 1
        boxes = [[[[30.0, 20.0 + 40 * i], [600.0, 20.0 + 40 * i], [600.0, 40.0 + 40 * i],
                   [30.0, 40.0 + 40 * i]], line, 0.9] for i, line in enumerate(INVOICE_LINES)]
        return boxes, 0.01


@pytest.fixture
def stand_in(monkeypatch: pytest.MonkeyPatch) -> StandInOcr:
    engine = StandInOcr()
    monkeypatch.setattr(ocr_module, "ocr_available", lambda: True)
    monkeypatch.setattr(OcrEngine, "_load", lambda self: engine)
    return engine


def files_under(folder: Path) -> set[Path]:
    return {p.relative_to(folder) for p in folder.rglob("*")}


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def read(path: Path, **kwargs: Any) -> Any:
    with Ingestor(**kwargs) as ing:
        result = ing.ingest(path)
    return result.pages[0]


class TestTheOcrEngine:
    def test_with_no_folder_nothing_is_written(
        self, stand_in: StandInOcr, scanned_invoice_png: Path, tmp_path: Path
    ) -> None:
        before = files_under(tmp_path)
        page = read(scanned_invoice_png)
        assert page.text_layer == "ocr" and "INV-2026-0871" in page.text
        assert files_under(tmp_path) == before

    def test_a_folder_is_owner_only_git_ignored_and_tagged(
        self, stand_in: StandInOcr, scanned_invoice_png: Path, tmp_path: Path
    ) -> None:
        cache = tmp_path / "cache"
        read(scanned_invoice_png, ocr_cache_dir=cache / "ocr")
        entries = list((cache / "ocr").glob("*.json"))
        assert len(entries) == 1 and mode(entries[0]) == 0o600
        for folder in (cache, cache / "ocr"):
            assert mode(folder) == 0o700
            assert (folder / ".gitignore").read_text() == "*\n"
            assert (folder / "CACHEDIR.TAG").read_text() == CACHEDIR_TAG

    def test_a_kept_result_is_read_back_and_not_read_again(
        self, stand_in: StandInOcr, scanned_invoice_png: Path, tmp_path: Path
    ) -> None:
        first = read(scanned_invoice_png, ocr_cache_dir=tmp_path / "cache" / "ocr")
        second = read(scanned_invoice_png, ocr_cache_dir=tmp_path / "cache" / "ocr")
        assert stand_in.calls == 1
        assert (second.text, second.tokens) == (first.text, first.tokens)

    def test_the_cache_changes_nothing_ocr_reads(
        self, stand_in: StandInOcr, scanned_invoice_png: Path, tmp_path: Path
    ) -> None:
        off = read(scanned_invoice_png)
        on = read(scanned_invoice_png, ocr_cache_dir=tmp_path / "cache" / "ocr")
        replayed = read(scanned_invoice_png, ocr_cache_dir=tmp_path / "cache" / "ocr")
        assert off.text == on.text == replayed.text
        assert off.tokens == on.tokens == replayed.tokens
        assert off.meta == on.meta == replayed.meta

    def test_a_native_pdf_creates_no_folder(
        self, stand_in: StandInOcr, invoice_pdf: Path, tmp_path: Path
    ) -> None:
        page = read(invoice_pdf, ocr_cache_dir=tmp_path / "cache" / "ocr")
        assert page.text_layer == "native"
        assert not (tmp_path / "cache").exists() and stand_in.calls == 0

    def test_a_folder_left_by_0_2_0_is_tightened_and_marked_when_reused(
        self, stand_in: StandInOcr, scanned_invoice_png: Path, tmp_path: Path
    ) -> None:
        old = tmp_path / ".ledger_cache" / "ocr"
        old.mkdir(parents=True)
        (tmp_path / ".ledger_cache").chmod(0o775)
        old.chmod(0o775)
        (old / ("0" * 32 + ".json")).write_text("{}")
        read(scanned_invoice_png, ocr_cache_dir=old)
        for folder in (old.parent, old):
            assert mode(folder) == 0o700 and (folder / "CACHEDIR.TAG").exists()


class TestTheTranscriptCacheSaysWhere:
    def test_beside_the_transcripts_when_on(self, tmp_path: Path) -> None:
        cache = TranscriptCache(tmp_path / "c")
        assert cache.ocr_dir == tmp_path / "c" / "ocr"

    def test_nowhere_when_off(self, tmp_path: Path) -> None:
        assert TranscriptCache(tmp_path / "c", enabled=False).ocr_dir is None
        assert not (tmp_path / "c").exists()

    def test_a_backend_without_a_cache_keeps_ocr_in_memory(self) -> None:
        assert ocr_cache_dir(FakeBackend([dict(TRUTH)])) is None

    def test_an_old_cache_holding_only_an_ocr_folder_is_tightened(
        self, tmp_path: Path
    ) -> None:
        """What 0.2.0 left after `--no-cache` on an image: `.ledger_cache/ocr/` and nothing
        else. Reused as a cache, it is Ledger's, so it is made owner-only and marked."""
        root = tmp_path / ".ledger_cache"
        (root / "ocr").mkdir(parents=True)
        root.chmod(0o775)
        TranscriptCache(root)
        assert mode(root) == 0o700 and (root / ".gitignore").read_text() == "*\n"


def extract(monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    """`ledger extract` with the real cache wiring and a scripted model."""

    def backend(parsed: Any) -> FakeBackend:
        fake = FakeBackend([dict(TRUTH)])
        fake.cache = TranscriptCache(parsed.cache, enabled=not parsed.no_cache)  # type: ignore[attr-defined]
        return fake

    monkeypatch.setattr(cli_module, "_backend", backend)
    return cli_module.main(["extract", *args, "--schema", str(SCHEMA), "--json"])


class TestLedgerExtract:
    def test_no_cache_writes_nothing_on_an_image_page(
        self, stand_in: StandInOcr, scanned_invoice_png: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        before = files_under(tmp_path)
        assert extract(monkeypatch, str(scanned_invoice_png), "--no-cache") in (0, 2)
        assert stand_in.calls == 1
        assert files_under(tmp_path) == before

    def test_with_the_cache_on_ocr_goes_beside_the_transcripts(
        self, stand_in: StandInOcr, scanned_invoice_png: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        cache = tmp_path / "elsewhere" / "cache"
        assert extract(monkeypatch, str(scanned_invoice_png), "--cache", str(cache)) in (0, 2)
        entries = list((cache / "ocr").glob("*.json"))
        assert len(entries) == 1 and mode(entries[0]) == 0o600
        assert mode(cache / "ocr") == 0o700
        assert not (tmp_path / ".ledger_cache").exists()

    def test_a_native_pdf_creates_no_ocr_folder(
        self, stand_in: StandInOcr, invoice_pdf: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert extract(monkeypatch, str(invoice_pdf)) in (0, 2)
        assert (tmp_path / ".ledger_cache").is_dir()  # the transcript cache, on by default
        assert not (tmp_path / ".ledger_cache" / "ocr").exists()

    def test_the_certificate_folder_path_follows_the_cache_too(
        self, stand_in: StandInOcr, scanned_invoice_png: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The plugin's path: `--certificate-dir`, which ingests in the CLI itself."""
        certs = tmp_path / "certs"
        certs.mkdir()
        before = files_under(tmp_path)
        code = extract(monkeypatch, str(scanned_invoice_png), "--no-cache",
                       "--certificate-dir", str(certs))
        assert code in (0, 2)
        assert files_under(tmp_path) == before


class TestPurge:
    def test_ocr_results_go_by_age_with_the_transcripts(self, tmp_path: Path) -> None:
        import os
        import time

        ocr = tmp_path / "ocr"
        ocr.mkdir()
        old, new = ocr / ("1" * 32 + ".json"), ocr / ("2" * 32 + ".json")
        keep = ocr / "notes.txt"
        for p in (old, new, keep):
            p.write_text("{}")
        then = time.time() - 10 * 86400
        os.utime(old, (then, then))
        report = purge(tmp_path, older_than_days=7)
        assert (report.deleted, report.kept) == (1, 1)
        assert not old.exists() and new.exists() and keep.exists()

    def test_an_ocr_folder_that_is_a_link_is_left_alone(self, tmp_path: Path) -> None:
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        victim = elsewhere / ("3" * 32 + ".json")
        victim.write_text("{}")
        cache = tmp_path / "cache"
        cache.mkdir()
        (cache / "ocr").symlink_to(elsewhere, target_is_directory=True)
        report = purge(cache, everything=True)
        assert report.refused_links == ["ocr"] and victim.exists()


class TestTheService:
    def test_an_image_leaves_nothing_on_disk_by_default(
        self, stand_in: StandInOcr, scanned_invoice_png: Path, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from fastapi.testclient import TestClient

        import ledger.api as api_module
        from ledger.api import SchemaRegistry, build_app

        configs = tmp_path / "configs"
        configs.mkdir()
        (configs / "invoice.json").write_text(SCHEMA.read_text(encoding="utf-8"))
        monkeypatch.setattr(api_module, "get_backend",
                            lambda *a, **k: FakeBackend([dict(TRUTH)]))
        client = TestClient(build_app(SchemaRegistry(configs, None)))
        before = files_under(tmp_path)
        r = client.post("/extract",
                        files={"file": ("i.png", scanned_invoice_png.read_bytes(),
                                        "image/png")},
                        data={"schema_id": "invoice.v1"})
        assert r.status_code == 200, r.text
        assert stand_in.calls == 1
        assert files_under(tmp_path) == before
