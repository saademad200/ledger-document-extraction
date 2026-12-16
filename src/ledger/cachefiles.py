"""The transcript cache on disk: a private folder, kept out of git, and a purge.

A cached transcript holds what the model read off a document, so the folder is treated as
private data. Ledger creates it owner-only (0700), writes each entry owner-only (0600), and
puts a `.gitignore` holding `*` in it, so the folder never reaches a commit even when it
sits in a repository's working tree. It also writes a `CACHEDIR.TAG`, the standard marker
backup tools use to skip cache folders. OCR results, the text read off a photographed or
scanned page, are kept in its `ocr` subfolder under the same rules, and only when the
transcript cache is on.

An existing folder is only tightened and marked when it is already Ledger's: it carries the
tag, or it holds nothing but cache entries (a cache written before this change). Any other
folder passed as a cache is left as it is: a `.gitignore` holding `*` written into a
project's own folder would hide the whole project from git.

`purge` deletes cache entries and nothing else: transcripts in the folder, OCR results in its
`ocr` subfolder. It refuses a cache folder that is a symbolic link, never follows a link
inside it, and deletes only regular files named like an entry that sit directly in the
resolved folder or its resolved `ocr` subfolder.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["CACHEDIR_TAG", "OCR_FOLDER", "PurgeReport", "is_entry_name", "is_ocr_entry_name",
           "prepare_cache_folder", "purge", "write_entry"]

CACHEDIR_TAG = (
    "Signature: 8a477f597d28d172789f06886806bc55\n"
    "# This file is a cache directory tag created by Ledger (ledger-extract).\n"
    "# For information about cache directory tags, see https://bford.info/cachedir/\n"
)
TAG_NAME = "CACHEDIR.TAG"
GITIGNORE = "*\n"

# OCR results sit in this subfolder of the transcript cache, keyed by the first 32 hex digits
# of the image's SHA-256 (the key Ledger has always used for them).
OCR_FOLDER = "ocr"

_ENTRY = re.compile(r"[0-9a-f]{64}\.json")
_PARTIAL = re.compile(r"\.[0-9a-f]{64}\.[A-Za-z0-9_]+\.tmp")
_OCR_ENTRY = re.compile(r"[0-9a-f]{32}\.json")
_OCR_PARTIAL = re.compile(r"\.[0-9a-f]{32}\.[A-Za-z0-9_]+\.tmp")


def is_entry_name(name: str) -> bool:
    """A cache entry, or a write of one that never finished."""
    return bool(_ENTRY.fullmatch(name) or _PARTIAL.fullmatch(name))


def is_ocr_entry_name(name: str) -> bool:
    """An OCR result, or a write of one that never finished."""
    return bool(_OCR_ENTRY.fullmatch(name) or _OCR_PARTIAL.fullmatch(name))


def _is_ledger_folder(root: Path) -> bool:
    if (root / TAG_NAME).is_file():
        return True
    with os.scandir(root) as it:
        return all(
            is_entry_name(e.name) or is_ocr_entry_name(e.name) or e.name == ".gitignore"
            or (e.name == OCR_FOLDER and e.is_dir(follow_symlinks=False))
            for e in it
        )


def prepare_cache_folder(root: Path) -> None:
    """Create the folder owner-only, or tighten and mark one that is already Ledger's."""
    try:
        root.mkdir(mode=0o700, parents=True)
    except FileExistsError:  # there already, or another benchmark worker made it first
        if root.is_symlink() or not _is_ledger_folder(root):
            return
    with contextlib.suppress(OSError):
        os.chmod(root, 0o700)
    for name, text in ((".gitignore", GITIGNORE), (TAG_NAME, CACHEDIR_TAG)):
        path = root / name
        if not path.exists():
            with contextlib.suppress(OSError):
                path.write_text(text, encoding="utf-8")


def write_entry(root: Path, key: str, text: str) -> None:
    """Write one entry owner-only, all at once: a reader never sees half an entry."""
    fd, tmp = tempfile.mkstemp(prefix=f".{key}.", suffix=".tmp", dir=root)  # created 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, root / f"{key}.json")
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@dataclass
class PurgeReport:
    folder: str
    deleted: int = 0
    deleted_bytes: int = 0
    kept: int = 0
    refused_links: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {"folder": self.folder, "deleted": self.deleted,
                "deleted_bytes": self.deleted_bytes, "kept": self.kept,
                "refused_links": list(self.refused_links)}


def purge(root: Path, *, older_than_days: float | None = None, everything: bool = False,
          now: float | None = None) -> PurgeReport:
    """Delete cache entries older than `older_than_days` (by modification time), or all of
    them with `everything`: transcripts in `root`, OCR results in `root/ocr`. Raises
    ValueError for a folder that is a symbolic link; an `ocr` subfolder that is a link is
    left alone and reported."""
    if everything == (older_than_days is not None):
        raise ValueError("give either an age in days or everything, not both or neither")
    if older_than_days is not None and older_than_days < 0:
        raise ValueError("the age must not be negative")
    if root.is_symlink():
        raise ValueError(f"refusing to purge {root}: the cache folder is a symbolic link")
    report = PurgeReport(folder=str(root))
    if not root.exists():
        return report
    real = root.resolve(strict=True)
    if not real.is_dir():
        raise ValueError(f"refusing to purge {root}: it is not a folder")
    report.folder = str(real)
    cutoff = (now if now is not None else time.time()) - (older_than_days or 0) * 86400
    _purge_entries(real, is_entry_name, cutoff, everything, report, prefix="")
    ocr = real / OCR_FOLDER
    if ocr.is_symlink():
        report.refused_links.append(OCR_FOLDER)
    elif ocr.is_dir() and ocr.resolve().parent == real:
        _purge_entries(ocr.resolve(), is_ocr_entry_name, cutoff, everything, report,
                       prefix=f"{OCR_FOLDER}/")
    return report


def _purge_entries(real: Path, named: Callable[[str], bool], cutoff: float, everything: bool,
                   report: PurgeReport, *, prefix: str) -> None:
    with os.scandir(real) as it:
        entries = list(it)
    for entry in entries:
        if not named(entry.name):
            continue
        if entry.is_symlink():
            report.refused_links.append(prefix + entry.name)
            continue
        if not entry.is_file(follow_symlinks=False):
            continue
        path = Path(entry.path)
        if path.resolve().parent != real:  # pragma: no cover - guarded by the checks above
            report.refused_links.append(prefix + entry.name)
            continue
        st = entry.stat(follow_symlinks=False)
        if everything or st.st_mtime < cutoff:
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
                report.deleted += 1
                report.deleted_bytes += st.st_size
        else:
            report.kept += 1
