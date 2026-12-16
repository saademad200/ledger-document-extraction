#!/usr/bin/env python3
"""Ledger's MCP server for Claude Code.

Standard library only, so it starts before anything is installed: until setup has run, every
tool still answers, and the ones that need Ledger say how to install it.

Tools
  ledger_check      read-only: what is installed, what is missing, which certificates apply
  ledger_install    installs the pinned Ledger wheel into the plugin's data folder
  extract_document  reads one document with Ledger; never overwrites a file
  ledger_purge      deletes cached transcripts, and nothing else

Where things live
  ${CLAUDE_PLUGIN_ROOT}  this plugin: schemas/, certs/, server/
  ${CLAUDE_PLUGIN_DATA}  venv/ (Ledger), cache/ (transcripts), cli-context/ (the empty folder
                         each Claude call runs in). Nothing is written to the user's project
                         unless extract_document is asked to save a result there.

The MCP host passes the data folder and the user's settings as LEDGER_PLUGIN_DATA,
LEDGER_PLUGIN_CACHE and LEDGER_PLUGIN_RETENTION_DAYS (see .mcp.json).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SERVER_NAME = "ledger"
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MIN_PYTHON = (3, 11)
DEFAULT_RETENTION_DAYS = 7
EXTRACT_TIMEOUT_S = 30 * 60
NO_CERTIFICATE = (
    "No certificate ships with this plugin version. Every field goes to your review, with the "
    "page and position it was read from."
)
NOT_APPLIED = (
    "none applied. Every field goes to your review, with the page and position it was read "
    "from. Any reason Ledger gave is in the warnings below."
)
TIER_MEANING = {
    "tier1_practical": "an expected-error bound, not a PAC guarantee",
    "tier3_rigorous": "a finite-sample PAC bound",
}
PAGE_KINDS = {"native": "native-text PDF pages", "ocr": "image pages read with OCR"}

_ENTRY = re.compile(r"[0-9a-f]{64}\.json")
_PARTIAL = re.compile(r"\.[0-9a-f]{64}\.[A-Za-z0-9_]+\.tmp")


class ToolError(Exception):
    """A tool could not do what was asked; the message goes back to the model as is."""


# --- settings -------------------------------------------------------------------------------


def _manifest() -> dict[str, Any]:
    return json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))


def _setting(name: str) -> str | None:
    """An environment value, or None when unset or left unsubstituted by the host."""
    value = os.environ.get(name, "").strip()
    if not value or value.startswith("${"):
        return None
    return value


def data_dir() -> Path:
    value = _setting("LEDGER_PLUGIN_DATA") or _setting("CLAUDE_PLUGIN_DATA")
    if value is None:
        raise ToolError("The plugin's data folder is not set (CLAUDE_PLUGIN_DATA). Ledger "
                        "runs as a Claude Code plugin; start it from Claude Code.")
    return Path(value).expanduser()


def cache_enabled() -> bool:
    value = _setting("LEDGER_PLUGIN_CACHE")
    return value is None or value.lower() not in ("false", "0", "off", "no")


def retention_days() -> float:
    value = _setting("LEDGER_PLUGIN_RETENTION_DAYS")
    try:
        days = float(value) if value is not None else DEFAULT_RETENTION_DAYS
    except ValueError:
        return DEFAULT_RETENTION_DAYS
    return days if days >= 1 else DEFAULT_RETENTION_DAYS


def install_spec() -> dict[str, Any]:
    return json.loads((ROOT / "server" / "install.json").read_text(encoding="utf-8"))


def venv_python(data: Path) -> Path:
    unix = data / "venv" / "bin" / "python"
    return unix if os.name != "nt" else data / "venv" / "Scripts" / "python.exe"


def schemas() -> dict[str, Path]:
    return {p.stem: p for p in sorted((ROOT / "schemas").glob("*.json"))}


# --- the cache ------------------------------------------------------------------------------


def cache_dir(data: Path) -> Path:
    """The cache folder, checked: not a link, and inside the data folder once resolved."""
    cache = data / "cache"
    if cache.is_symlink():
        raise ToolError(f"Refusing: {cache} is a symbolic link. The cache must be a real "
                        "folder inside the plugin's data folder.")
    if cache.exists():
        real, root = cache.resolve(), data.resolve()
        if root not in real.parents:
            raise ToolError(f"Refusing: {cache} resolves to {real}, outside the plugin's data "
                            f"folder {root}.")
    return cache


def cache_stats(data: Path) -> dict[str, int]:
    cache = data / "cache"
    entries = size = 0
    if cache.is_dir() and not cache.is_symlink():
        for e in os.scandir(cache):
            if _ENTRY.fullmatch(e.name) and e.is_file(follow_symlinks=False):
                entries += 1
                size += e.stat(follow_symlinks=False).st_size
    return {"entries": entries, "bytes": size}


def purge_cache(data: Path, *, older_than_days: float | None = None,
                everything: bool = False, now: float | None = None) -> dict[str, Any]:
    """Delete cached transcripts older than the age given, or all of them. Only regular files
    named like a cache entry, directly in the checked cache folder; links are never followed
    and never deleted."""
    cache = cache_dir(data)
    report: dict[str, Any] = {"folder": str(cache), "deleted": 0, "deleted_bytes": 0,
                              "kept": 0, "refused_links": []}
    if not cache.exists():
        return report
    real = cache.resolve()
    cutoff = (now if now is not None else time.time()) - (older_than_days or 0) * 86400
    with os.scandir(real) as it:
        entries = list(it)
    for e in entries:
        if not (_ENTRY.fullmatch(e.name) or _PARTIAL.fullmatch(e.name)):
            continue
        if e.is_symlink():
            report["refused_links"].append(e.name)
            continue
        if not e.is_file(follow_symlinks=False):
            continue
        path = Path(e.path)
        if path.resolve().parent != real:
            report["refused_links"].append(e.name)
            continue
        st = e.stat(follow_symlinks=False)
        if everything or st.st_mtime < cutoff:
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            report["deleted"] += 1
            report["deleted_bytes"] += st.st_size
        else:
            report["kept"] += 1
    return report


def apply_retention() -> dict[str, Any] | None:
    """At start-up: delete transcripts older than the retention setting. Never raises."""
    try:
        data = data_dir()
        if not (data / "cache").exists():
            return None
        return purge_cache(data, older_than_days=retention_days())
    except Exception as exc:  # a failed clean-up must not stop the server
        print(f"ledger: retention purge skipped: {exc}", file=sys.stderr)
        return None


# --- certificates ---------------------------------------------------------------------------


def bundled_certificates() -> list[dict[str, Any]]:
    """The certificates shipped with this plugin version, default set and native set."""
    found = []
    for folder, label in ((ROOT / "certs", "default"), (ROOT / "certs" / "native", "native")):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            if path.name.endswith((".model.json", ".scores.json")) or path.name == \
                    "calibration.json":
                continue
            try:
                cert = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if "certificate_id" not in cert:
                continue
            found.append({"set": label, "file": path.name, **{
                k: cert.get(k) for k in ("certificate_id", "schema_id", "tier", "alpha", "delta",
                                         "evidence_mix", "corpus_name")}})
    return found


def calibration_records() -> dict[str, dict[str, Any]]:
    """certificate_id -> what the run that issued it recorded, and what has been measured
    since (certs/calibration.json, written from the calibration reports)."""
    path = ROOT / "certs" / "calibration.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def bare_version(text: str | None) -> str | None:
    """'claude-code 2.1.348' and '2.1.348' are the same version."""
    m = re.search(r"\d+\.\d+\.\d+", text or "")
    return m.group(0) if m else None


def calibrated_cli_versions() -> dict[str, list[str]]:
    """certificate_id -> the Claude Code versions its calibration ran on, as bare numbers."""
    out = {}
    for cert_id, rec in calibration_records().items():
        versions = {bare_version(str(v)) for v in rec.get("claude_code_versions") or []}
        out[cert_id] = sorted(v for v in versions if v)
    return out


def describe_certificate(c: dict[str, Any]) -> str:
    """One certificate, stated exactly: its tier and what the tier means, alpha and delta, the
    corpus and kind of page it was calibrated on, and what has not been measured."""
    rec = calibration_records().get(str(c.get("certificate_id")), {})
    tier = c.get("tier")
    meaning = TIER_MEANING.get(str(tier))
    pages = " and ".join(PAGE_KINDS.get(k, str(k)) for k in sorted(c.get("evidence_mix") or {}))
    parts = [f"{c['set']} set", f"{tier}, {meaning}" if meaning else str(tier),
             f"alpha {c['alpha']}, delta {c['delta']}"]
    corpus = rec.get("corpus") or c.get("corpus_name")
    parts.append(f"calibrated on {corpus}" + (f" ({pages})" if pages else ""))
    if rec.get("held_out_test"):
        parts.append(f"held-out test {rec['held_out_test']}")
    if rec.get("line_items"):
        parts.append(f"line items {rec['line_items']}")
    return f"{c['schema_id']}: {c['certificate_id']} (" + "; ".join(parts) + ")"


def certificate_lines() -> list[str]:
    certs = bundled_certificates()
    if not certs:
        return [NO_CERTIFICATE]
    return [describe_certificate(c) for c in certs]


# --- running things -------------------------------------------------------------------------


def _run(cmd: list[str], *, timeout: float, cwd: Path | None = None,
         env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          cwd=str(cwd) if cwd else None, env=env, stdin=subprocess.DEVNULL)


def claude_version() -> str | None:
    exe = shutil.which("claude")
    if exe is None:
        return None
    try:
        out = _run([exe, "--version"], timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"\d+\.\d+\.\d+", out.stdout)
    return m.group(0) if m else None


def installed_ledger(data: Path) -> str | None:
    py = venv_python(data)
    if not py.exists():
        return None
    try:
        out = _run([str(py), "-m", "ledger.cli", "--version"], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"ledger (\S+)", out.stdout)
    return m.group(1) if out.returncode == 0 and m else None


# --- tools ----------------------------------------------------------------------------------


def tool_check(_args: dict[str, Any]) -> str:
    spec = install_spec()
    lines = [f"Ledger plugin {_manifest().get('version')}: setup check (changes nothing)"]
    py_ok = sys.version_info[:2] >= MIN_PYTHON
    lines.append(f"[{'ok' if py_ok else 'missing'}] Python {sys.version.split()[0]} at "
                 f"{sys.executable}" + ("" if py_ok else "; Ledger needs 3.11 or later"))
    try:
        data: Path | None = data_dir()
    except ToolError as exc:
        data = None
        lines.append(f"[missing] data folder: {exc}")
    version = installed_ledger(data) if data else None
    want = spec.get("version")
    if version is None:
        lines.append("[missing] Ledger is not installed. Run ledger_install, or /ledger-setup.")
    elif version != want:
        lines.append(f"[warn] Ledger {version} is installed; this plugin is built for {want}. "
                     "Run ledger_install to replace it.")
    else:
        lines.append(f"[ok] Ledger {version}")
    pdftoppm = shutil.which("pdftoppm")
    lines.append(f"[{'ok' if pdftoppm else 'missing'}] pdftoppm (poppler): "
                 + (pdftoppm or "not found; install poppler (for example apt install "
                    "poppler-utils, or brew install poppler)"))
    cv = claude_version()
    lines.append(f"[{'ok' if cv else 'missing'}] claude CLI: "
                 + (f"Claude Code {cv}" if cv else "not found on PATH"))
    lines.append("Certificates:")
    lines.extend(f"  {line}" for line in certificate_lines())
    if data is not None:
        stats = cache_stats(data)
        lines.append(f"Data folder: {data}")
        lines.append(f"Cache: {'on' if cache_enabled() else 'off'}; {stats['entries']} "
                     f"transcript(s), {stats['bytes']} bytes; entries older than "
                     f"{retention_days():g} days are deleted when the server starts.")
    return "\n".join(lines)


def _download(url: str, dest: Path, sha256: str) -> None:
    if not url.startswith(("https://", "file:")):
        raise ToolError(f"Refusing to download from {url}: only https is allowed.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    tmp = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(url, timeout=120) as resp, open(tmp, "wb") as out:
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != sha256:
        tmp.unlink()
        raise ToolError(f"The downloaded wheel's SHA-256 is {digest.hexdigest()}, not the "
                        f"pinned {sha256}. Nothing was installed.")
    os.replace(tmp, dest)


INSTALL_MARKER = "ledger-install.json"
MARKER_OWNER = "ledger-extract plugin"


def _write_marker(venv: Path, **fields: Any) -> None:
    (venv / INSTALL_MARKER).write_text(
        json.dumps({"installed_by": MARKER_OWNER, **fields}), encoding="utf-8")


def _read_marker(venv: Path) -> dict[str, Any] | None:
    """The marker this plugin wrote into a venv it made, or None. The venv must be a real
    folder and the marker a real file naming this plugin: a link, a folder without the
    marker, or a marker someone else wrote is not ours."""
    marker = venv / INSTALL_MARKER
    if venv.is_symlink() or not venv.is_dir() or marker.is_symlink() or not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("installed_by") != MARKER_OWNER:
        return None
    return data


def _refuse_unless_ours(venv: Path) -> None:
    if not os.path.lexists(venv) or _read_marker(venv) is not None:
        return
    if venv.is_symlink():
        what = "a symbolic link"
    elif venv.is_dir():
        what = f"a folder with no {INSTALL_MARKER} from this plugin"
    else:
        what = "not a folder"
    raise ToolError(f"{venv} already exists and is {what}, so Ledger did not make it and "
                    "will not delete it. Nothing was installed. Move it, or set the plugin's "
                    "data folder somewhere else, then run ledger_install again.")


def tool_install(_args: dict[str, Any]) -> str:
    if sys.version_info[:2] < MIN_PYTHON:
        raise ToolError(f"Ledger needs Python 3.11 or later; this is {sys.version.split()[0]}. "
                        "Install a newer Python and restart Claude Code.")
    spec = install_spec()
    url, sha = spec.get("wheel_url"), spec.get("sha256")
    if not url or not sha:
        raise ToolError("This build of the plugin pins no Ledger release yet, so there is "
                        "nothing to install. Install a released version of the plugin.")
    data = data_dir()
    data.mkdir(parents=True, exist_ok=True)
    venv = data / "venv"
    _refuse_unless_ours(venv)
    done = _read_marker(venv) or {}
    if done.get("state") == "installed" and done.get("sha256") == sha and \
            installed_ledger(data) == spec.get("version"):
        return f"Ledger {spec.get('version')} is already installed in {venv}."
    wheel = data / "downloads" / url.rsplit("/", 1)[-1]
    _download(url, wheel, sha)
    _refuse_unless_ours(venv)  # again: the download took time
    if os.path.lexists(venv):
        shutil.rmtree(venv)
    created = _run([sys.executable, "-m", "venv", str(venv)], timeout=1800)
    if created.returncode != 0:
        shutil.rmtree(venv, ignore_errors=True)
        tail = "\n".join((created.stderr or created.stdout).splitlines()[-15:])
        raise ToolError(f"Could not create {venv}:\n{tail}\nNothing is left half-installed.")
    # Marked before anything goes in, so an install that is killed part-way leaves a venv
    # the next ledger_install recognises as its own and replaces.
    _write_marker(venv, state="installing", version=spec.get("version"), sha256=sha)
    steps = [
        [str(venv_python(data)), "-m", "pip", "install", "--no-input",
         "--disable-pip-version-check", "--require-hashes", "--no-deps", "--only-binary=:all:",
         "-r", str(ROOT / "server" / spec.get("requirements", "requirements.lock"))],
        [str(venv_python(data)), "-m", "pip", "install", "--no-input",
         "--disable-pip-version-check", "--no-deps", str(wheel)],
    ]
    for cmd in steps:
        done_proc = _run(cmd, timeout=1800)
        if done_proc.returncode != 0:
            shutil.rmtree(venv, ignore_errors=True)
            tail = "\n".join((done_proc.stderr or done_proc.stdout).splitlines()[-15:])
            raise ToolError(f"Install failed at: {' '.join(cmd[:4])} ...\n{tail}\n"
                            "Nothing is left half-installed.")
    _write_marker(venv, state="installed", version=spec.get("version"), sha256=sha,
                  installed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return (f"Installed Ledger {spec.get('version')} into {venv} (wheel SHA-256 {sha} "
            "checked; dependencies pinned by hash). Run ledger_check to confirm.")


def _resolve(path: str) -> Path:
    p = Path(path).expanduser()
    return p if p.is_absolute() else (Path.cwd() / p)


def _where(field: dict[str, Any]) -> str:
    prov = field.get("provenance") or {}
    page = prov.get("page_number")
    if page is None:
        return "not found on the page"
    bbox = prov.get("bbox")
    pos = f", box {[round(x, 1) for x in bbox]}" if bbox else ""
    return f"page {page}{pos}"


def summarise(result: dict[str, Any], certificate_line: str, running: str | None) -> str:
    fields = result.get("fields") or []
    accepted = [f for f in fields if f.get("decision") == "auto_accept"]
    review = [f for f in fields if f.get("decision") != "auto_accept"]
    out = [f"{result.get('doc_id')}: schema {result.get('schema_id')}, "
           f"{result.get('n_pages')} page(s)"]
    cert_id = result.get("certificate_id")
    if result.get("calibrated") and cert_id:
        shipped = [c for c in bundled_certificates() if c["certificate_id"] == cert_id]
        stated = describe_certificate(shipped[0]) if shipped else (certificate_line or cert_id)
        out.append(f"Certificate: {stated}")
    else:
        out.append("Certificate: " + NOT_APPLIED)
    models = result.get("models") or {}
    served = []
    for role in ("hunter", "mapper"):
        m = models.get(role)
        if m:
            served.append(f"{role} asked {m.get('requested')}, served "
                          f"{m.get('reported') or 'not reported'}"
                          + (" (cached)" if m.get("cached") else ""))
    if served:
        out.append("Models: " + "; ".join(served))
    hunter = models.get("hunter") or {}
    reported = hunter.get("backend_version") or running
    ran_on = bare_version(reported) or reported
    if ran_on:
        out.append(f"Claude Code: {ran_on}")
    calibrated = calibrated_cli_versions().get(cert_id or "", [])
    if result.get("calibrated") and ran_on and calibrated and ran_on not in calibrated:
        out.append(f"Warning: the certificate was calibrated with Claude Code "
                   f"{', '.join(calibrated)}; this call ran on {ran_on}. The calibration "
                   "procedure does not bind the CLI version, so this is a warning, not a "
                   "refusal.")
    out.append(f"Accepted under the certificate ({len(accepted)}):")
    out.extend(f"  - {f['name']}: {json.dumps(f.get('value'))} ({_where(f)})"
               for f in accepted)
    if not accepted:
        out.append("  none")
    out.append(f"For your review ({len(review)}): not verified; check each against the page.")
    for f in review:
        reasons = "; ".join(f.get("reasons") or []) or f.get("decision", "")
        out.append(f"  - {f['name']}: {json.dumps(f.get('value'))} ({_where(f)}): {reasons}")
    for w in result.get("warnings") or []:
        out.append(f"Warning: {w}")
    return "\n".join(out)


def tool_extract(args: dict[str, Any]) -> dict[str, Any]:
    data = data_dir()
    py = venv_python(data)
    if not py.exists():
        raise ToolError("Ledger is not installed yet. Run /ledger-setup (or ledger_check, "
                        "then ledger_install).")
    path = args.get("path")
    if not isinstance(path, str) or not path:
        raise ToolError("Give the document's path.")
    doc = _resolve(path)
    if not doc.is_file():
        raise ToolError(f"No file at {doc}.")
    known = schemas()
    schema = args.get("schema") or "invoice"
    if schema not in known:
        raise ToolError(f"Unknown schema {schema!r}; this plugin has: {', '.join(known)}.")
    out_path = _resolve(args["out"]) if args.get("out") else None
    if out_path is not None and (out_path.exists() or out_path.is_symlink()):
        raise ToolError(f"{out_path} already exists. Ledger never overwrites a file; give a "
                        "new path.")
    if cache_enabled():
        cache = cache_dir(data)
        cache_args = ["--cache", str(cache)]
    else:
        cache_args = ["--no-cache"]
    cmd = [str(py), "-m", "ledger.cli", "extract", str(doc), "--schema", str(known[schema]),
           "--certificate-dir", str(ROOT / "certs"), "--json", *cache_args]
    if args.get("redact_pii"):
        cmd.append("--redact-pii")
    env = dict(os.environ)
    env["LEDGER_DATA_DIR"] = str(data)
    data.mkdir(parents=True, exist_ok=True)
    try:
        proc = _run(cmd, timeout=EXTRACT_TIMEOUT_S, cwd=data, env=env)
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"Ledger did not finish within {EXTRACT_TIMEOUT_S // 60} minutes.") \
            from exc
    if proc.returncode not in (0, 2):
        tail = "\n".join(proc.stderr.strip().splitlines()[-12:])
        raise ToolError(f"Ledger stopped (exit {proc.returncode}):\n{tail}")
    try:
        result = json.loads(proc.stdout)
    except ValueError as exc:
        raise ToolError("Ledger's output was not the JSON expected.") from exc
    cert_line = ""
    for line in proc.stderr.splitlines():
        if line.startswith("certificate: "):
            cert_line = line[len("certificate: "):]
    text = summarise(result, cert_line, None)
    want, have = install_spec().get("version"), installed_ledger(data)
    if have and want and have != want:
        text += (f"\nWarning: Ledger {have} is installed; this plugin is built for {want}. "
                 "Run /ledger-setup.")
    if out_path is not None:
        try:
            fd = os.open(str(out_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise ToolError(f"{out_path} appeared while Ledger was reading; nothing was "
                            "written. Give a new path.") from exc
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
        text += f"\nSaved the full result to {out_path} (owner-only)."
    return {"text": text, "structured": result}


def tool_purge(args: dict[str, Any]) -> str:
    everything = bool(args.get("all"))
    days = args.get("older_than_days")
    if everything == (days is not None):
        raise ToolError("Give either older_than_days or all: true.")
    if days is not None and (not isinstance(days, (int, float)) or days < 0):
        raise ToolError("older_than_days must be a number of days, 0 or more.")
    report = purge_cache(data_dir(), older_than_days=days, everything=everything)
    text = (f"Deleted {report['deleted']} cached transcript(s) ({report['deleted_bytes']} "
            f"bytes) from {report['folder']}; kept {report['kept']}.")
    if report["refused_links"]:
        text += (f" Left {len(report['refused_links'])} symbolic link(s) alone: "
                 + ", ".join(report["refused_links"]))
    return text


TOOLS: list[dict[str, Any]] = [
    {
        "name": "ledger_check",
        "title": "Check Ledger's setup",
        "description": (
            "Reports what Ledger needs and whether it is there: Python, the installed Ledger "
            "version, pdftoppm (poppler), the claude CLI, the certificates bundled with this "
            "plugin, and the data folder with its cache size and retention. Changes nothing."),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"title": "Check Ledger's setup", "readOnlyHint": True,
                        "destructiveHint": False, "idempotentHint": True,
                        "openWorldHint": False},
    },
    {
        "name": "ledger_install",
        "title": "Install Ledger",
        "description": (
            "Installs the Ledger release this plugin pins into the plugin's own data folder: "
            "a private Python environment, the wheel checked against its SHA-256, and "
            "dependencies pinned by hash. Downloads from GitHub and PyPI. Running it again "
            "does nothing once the pinned version is installed."),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"title": "Install Ledger", "readOnlyHint": False,
                        "destructiveHint": False, "idempotentHint": True,
                        "openWorldHint": True},
    },
    {
        "name": "extract_document",
        "title": "Extract a document with Ledger",
        "description": (
            "Reads one document (PDF or image) with Ledger and returns each field's value, "
            "the page and position it came from, and its decision: accepted under a "
            "certificate, or for the user's review with the reason. Each reading is a call "
            "to Claude through the user's own claude CLI. Present review fields as "
            "unverified. Writes a file only when `out` is given, and never overwrites one."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "The document's path, absolute "
                         "or relative to the working folder."},
                "schema": {"type": "string", "enum": sorted(schemas()),
                           "description": "Which fields to extract. Default: invoice."},
                "out": {"type": "string", "description": "Optional: save the full JSON "
                        "result here. Must not exist yet."},
                "redact_pii": {"type": "boolean", "description": "Hide the values of "
                               "fields the schema marks as personal data."},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        "annotations": {"title": "Extract a document with Ledger", "readOnlyHint": False,
                        "destructiveHint": False, "idempotentHint": False,
                        "openWorldHint": True},
    },
    {
        "name": "ledger_purge",
        "title": "Delete cached transcripts",
        "description": (
            "Deletes Ledger's cached transcripts from the plugin's data folder: those older "
            "than older_than_days, or all of them. Touches nothing else."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "older_than_days": {"type": "number", "minimum": 0},
                "all": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
        "annotations": {"title": "Delete cached transcripts", "readOnlyHint": False,
                        "destructiveHint": True, "idempotentHint": True,
                        "openWorldHint": False},
    },
]

HANDLERS: dict[str, Callable[[dict[str, Any]], Any]] = {
    "ledger_check": tool_check,
    "ledger_install": tool_install,
    "extract_document": tool_extract,
    "ledger_purge": tool_purge,
}


# --- the protocol ---------------------------------------------------------------------------


class Server:
    def __init__(self, out: Any = None) -> None:
        self.out = out or sys.stdout
        self.lock = threading.Lock()

    def send(self, message: dict[str, Any]) -> None:
        line = json.dumps(message, ensure_ascii=False)
        with self.lock:
            self.out.write(line + "\n")
            self.out.flush()

    def reply(self, msg_id: Any, result: Any = None, error: dict[str, Any] | None = None
              ) -> None:
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": msg_id}
        if error is not None:
            body["error"] = error
        else:
            body["result"] = result
        self.send(body)

    def call_tool(self, msg_id: Any, params: dict[str, Any]) -> None:
        name = params.get("name")
        handler = HANDLERS.get(name or "")
        if handler is None:
            self.reply(msg_id, error={"code": -32602, "message": f"unknown tool {name!r}"})
            return
        try:
            value = handler(params.get("arguments") or {})
        except ToolError as exc:
            self.reply(msg_id, {"content": [{"type": "text", "text": str(exc)}],
                                "isError": True})
            return
        except Exception as exc:  # the server must survive any tool failure
            traceback.print_exc(file=sys.stderr)
            self.reply(msg_id, {"content": [{"type": "text",
                                             "text": f"{type(exc).__name__}: {exc}"}],
                                "isError": True})
            return
        if isinstance(value, dict):
            self.reply(msg_id, {"content": [{"type": "text", "text": value["text"]}],
                                "structuredContent": value["structured"], "isError": False})
        else:
            self.reply(msg_id, {"content": [{"type": "text", "text": value}],
                                "isError": False})

    def handle(self, msg: dict[str, Any]) -> threading.Thread | None:
        method, msg_id = msg.get("method"), msg.get("id")
        params = msg.get("params") or {}
        if msg_id is None:  # a notification: nothing to answer
            return None
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            self.reply(msg_id, {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "title": "Ledger",
                               "version": str(_manifest().get("version"))},
                "instructions": (
                    "Ledger extracts fields from documents with the page and position each "
                    "came from. A field is accepted only under a current certificate; every "
                    "other field is for the user's review and must be presented as "
                    "unverified. If a tool says Ledger is not installed, suggest "
                    "/ledger-setup."),
            })
        elif method == "ping":
            self.reply(msg_id, {})
        elif method == "tools/list":
            self.reply(msg_id, {"tools": TOOLS})
        elif method == "tools/call":
            worker = threading.Thread(target=self.call_tool, args=(msg_id, params),
                                      daemon=True)
            worker.start()
            return worker
        else:
            self.reply(msg_id, error={"code": -32601, "message": f"no method {method!r}"})
        return None

    def serve(self, stream: Any = None) -> None:
        workers = []
        for raw in stream or sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                self.reply(None, error={"code": -32700, "message": "parse error"})
                continue
            if not isinstance(msg, dict):
                self.reply(None, error={"code": -32600, "message": "invalid request"})
                continue
            worker = self.handle(msg)
            if worker is not None:
                workers.append(worker)
        for worker in workers:
            worker.join()


def main() -> int:
    # Before serving, so it always runs: a scan of one flat folder, quick even when large.
    apply_retention()
    Server().serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
