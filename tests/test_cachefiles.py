"""The transcript cache on disk (ledger.cachefiles): private, git-ignored, tagged, and a
purge that deletes cache entries and nothing else. Also `ledger cache purge`, and the parts
of `ledger extract` the plugin relies on."""

from __future__ import annotations

import argparse
import json
import os
import stat
import time
from pathlib import Path

import pytest

from ledger.backends import BackendResult, TranscriptCache, Usage
from ledger.cachefiles import CACHEDIR_TAG, prepare_cache_folder, purge
from ledger.calibrate import CalibrationCertificate
from ledger.cli import DEFAULT_HUNTER, DEFAULT_MAPPER, _models, main

KEY = "a" * 64


def result() -> BackendResult:
    return BackendResult(structured={"x": 1}, text="", usage=Usage(1, 1), cost_usd=0.0,
                         model="m", backend="b")


def entry(folder: Path, n: int, *, age_days: float = 0) -> Path:
    path = folder / f"{n:064x}.json"
    path.write_text("{}")
    then = time.time() - age_days * 86400
    os.utime(path, (then, then))
    return path


class TestTheCacheFolder:
    def test_a_new_cache_is_owner_only_git_ignored_and_tagged(self, tmp_path: Path) -> None:
        cache = TranscriptCache(tmp_path / "c")
        cache.put(KEY, result())
        assert stat.S_IMODE((tmp_path / "c").stat().st_mode) == 0o700
        assert stat.S_IMODE((tmp_path / "c" / f"{KEY}.json").stat().st_mode) == 0o600
        assert (tmp_path / "c" / ".gitignore").read_text() == "*\n"
        assert (tmp_path / "c" / "CACHEDIR.TAG").read_text() == CACHEDIR_TAG
        assert cache.get(KEY) is not None
        assert cache.stats() == {"entries": 1}

    def test_an_old_cache_holding_only_entries_is_tightened_and_marked(
        self, tmp_path: Path
    ) -> None:
        old = tmp_path / "old"
        old.mkdir(mode=0o755)
        entry(old, 1)
        prepare_cache_folder(old)
        assert stat.S_IMODE(old.stat().st_mode) == 0o700
        assert (old / ".gitignore").exists() and (old / "CACHEDIR.TAG").exists()

    def test_a_folder_with_anything_else_in_it_is_left_alone(self, tmp_path: Path) -> None:
        """`--cache .` in a project must not git-ignore the project."""
        project = tmp_path / "project"
        project.mkdir(mode=0o755)
        (project / "main.py").write_text("print(1)")
        TranscriptCache(project).put(KEY, result())
        assert not (project / ".gitignore").exists()
        assert not (project / "CACHEDIR.TAG").exists()
        assert stat.S_IMODE(project.stat().st_mode) == 0o755
        assert stat.S_IMODE((project / f"{KEY}.json").stat().st_mode) == 0o600

    def test_a_disabled_cache_writes_nothing(self, tmp_path: Path) -> None:
        TranscriptCache(tmp_path / "off", enabled=False).put(KEY, result())
        assert not (tmp_path / "off").exists()


class TestPurge:
    def test_by_age_and_nothing_else(self, tmp_path: Path) -> None:
        old, new = entry(tmp_path, 1, age_days=10), entry(tmp_path, 2, age_days=1)
        keep = [tmp_path / "notes.txt", tmp_path / ".gitignore", tmp_path / "x.json"]
        for p in keep:
            p.write_text("k")
        report = purge(tmp_path, older_than_days=7)
        assert (report.deleted, report.kept) == (1, 1)
        assert not old.exists() and new.exists() and all(p.exists() for p in keep)

    def test_everything(self, tmp_path: Path) -> None:
        for n in range(3):
            entry(tmp_path, n)
        assert purge(tmp_path, everything=True).deleted == 3

    def test_a_folder_that_is_a_link_is_refused(self, tmp_path: Path) -> None:
        real = tmp_path / "real"
        real.mkdir()
        victim = entry(real, 1, age_days=30)
        (tmp_path / "link").symlink_to(real, target_is_directory=True)
        with pytest.raises(ValueError, match="symbolic link"):
            purge(tmp_path / "link", everything=True)
        assert victim.exists()

    def test_a_link_inside_is_neither_followed_nor_deleted(self, tmp_path: Path) -> None:
        victim = tmp_path / "precious"
        victim.write_text("mine")
        cache = tmp_path / "cache"
        cache.mkdir()
        link = cache / f"{7:064x}.json"
        link.symlink_to(victim)
        report = purge(cache, everything=True)
        assert report.refused_links == [link.name]
        assert victim.read_text() == "mine" and link.is_symlink()

    @pytest.mark.parametrize("kwargs", [{}, {"older_than_days": 1, "everything": True},
                                        {"older_than_days": -1}])
    def test_one_or_the_other(self, tmp_path: Path, kwargs: dict[str, object]) -> None:
        with pytest.raises(ValueError):
            purge(tmp_path, **kwargs)  # type: ignore[arg-type]

    def test_the_command(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        entry(tmp_path, 1, age_days=10)
        assert main(["cache", "purge", "--cache", str(tmp_path), "--older-than", "7",
                     "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["deleted"] == 1

    def test_the_command_names_its_folder(self) -> None:
        with pytest.raises(SystemExit):
            main(["cache", "purge", "--all"])


class TestExtractForThePlugin:
    def _args(self, hunter: str | None = None, mapper: str | None = None) -> argparse.Namespace:
        return argparse.Namespace(hunter_model=hunter, mapper_model=mapper)

    def test_models_come_from_the_certificate_unless_given(self) -> None:
        cert = CalibrationCertificate.load(
            Path(__file__).resolve().parents[1] / "certs" / "invoice.v1.json")
        cert.binding = {**cert.binding, "hunter_model": "h-cal", "mapper_model": "m-cal"}
        assert _models(self._args(), cert) == ("h-cal", "m-cal")
        assert _models(self._args("h", None), cert) == ("h", "m-cal")
        assert _models(self._args(), None) == (DEFAULT_HUNTER, DEFAULT_MAPPER)

    def test_a_certificate_and_a_folder_together_are_refused(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        schema = Path(__file__).resolve().parents[1] / "configs" / "invoice.json"
        doc = tmp_path / "a.pdf"
        doc.write_bytes(b"%PDF-1.4")
        code = main(["extract", str(doc), "--schema", str(schema), "--certificate",
                     str(tmp_path / "c.json"), "--certificate-dir", str(tmp_path)])
        assert code == 1
        assert "not both" in capsys.readouterr().err

    def test_version(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit) as done:
            main(["--version"])
        assert done.value.code == 0
        assert capsys.readouterr().out.startswith("ledger ")
