"""The Claude Code plugin (plugin/): its manifest, its MCP server, and what the server may
touch.

The server is standard library only and runs as its own process, so most tests talk to it
over stdio exactly as Claude Code does. The end-to-end tests give it a stand-in `claude` and
point its private environment at the one these tests run in: no model is called.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from tests.conftest import INVOICE_LINES, TRUTH

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "plugin"
SERVER = PLUGIN / "server" / "ledger_mcp.py"
MANIFEST = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text("utf-8"))
MARKETPLACE = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text("utf-8"))
INSTALL = json.loads((PLUGIN / "server" / "install.json").read_text("utf-8"))
ENTRY = "0" * 63 + "{}.json"


def load_server() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ledger_mcp_under_test", SERVER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def mcp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.setenv("LEDGER_PLUGIN_DATA", str(tmp_path / "data"))
    for name in ("CLAUDE_PLUGIN_DATA", "LEDGER_PLUGIN_CACHE", "LEDGER_PLUGIN_RETENTION_DAYS"):
        monkeypatch.delenv(name, raising=False)
    return load_server()


def session(messages: list[dict[str, Any]], *, env: dict[str, str], cwd: Path,
            timeout: float = 300) -> dict[Any, dict[str, Any]]:
    """Send `messages` to a fresh server, close its input, and collect replies by id."""
    proc = subprocess.run(
        [sys.executable, str(SERVER)],
        input="".join(json.dumps(m) + "\n" for m in messages),
        capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd,
    )
    assert proc.returncode == 0, proc.stderr
    replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    return {r.get("id"): r for r in replies}


def server_env(data: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LEDGER_PLUGIN_",
                                                                    "CLAUDE_PLUGIN_"))}
    env["LEDGER_PLUGIN_DATA"] = str(data)
    env.update(extra)
    return env


def initialize(version: str = "2025-06-18") -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": "init", "method": "initialize",
            "params": {"protocolVersion": version, "capabilities": {},
                       "clientInfo": {"name": "test", "version": "0"}}}


def tool(msg_id: Any, name: str, **arguments: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}}


def text(reply: dict[str, Any]) -> str:
    return str(reply["result"]["content"][0]["text"])


def entry(folder: Path, n: int, *, age_days: float = 0) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ENTRY.format(n)
    path.write_text("{}", encoding="utf-8")
    then = time.time() - age_days * 86400
    os.utime(path, (then, then))
    return path


def ocr_entry(folder: Path, n: int, *, age_days: float = 0) -> Path:
    """An OCR result: named by 32 hex digits of the image's SHA-256."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{n:032x}.json"
    path.write_text('{"text": "page text"}', encoding="utf-8")
    then = time.time() - age_days * 86400
    os.utime(path, (then, then))
    return path


# --- the manifest and what ships with it ----------------------------------------------------


class TestTheManifest:
    def test_the_name_is_distinct_and_passes_the_reserved_name_rules(self) -> None:
        name = MANIFEST["name"]
        assert name == "ledger-extract"
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name)
        assert not name.lower().startswith(("claude-", "anthropic-", "anthropics-",
                                            "cc-plugin-"))
        assert not re.search(r"\b(claude|anthropic|anthropics)\b", name.replace("-", " "))

    def test_the_listing_links_point_at_the_stable_branch(self) -> None:
        """The directory reads these links; `stable` moves only at a release, so a listing
        page never shows text that has not shipped. Each target must exist in the repo."""
        base = "https://github.com/saademad200/ledger-document-extraction"
        assert MANIFEST["homepage"] == f"{base}/tree/stable/plugin"
        assert MANIFEST["documentationUrl"] == f"{base}/blob/stable/plugin/README.md"
        assert MANIFEST["privacyPolicyUrl"] == f"{base}/blob/stable/plugin/PRIVACY.md"
        assert MANIFEST["supportUrl"] == f"{base}/issues"
        assert "termsOfServiceUrl" not in MANIFEST
        for key in ("documentationUrl", "privacyPolicyUrl"):
            assert (REPO / MANIFEST[key].split("/blob/stable/", 1)[1]).is_file()

    def test_the_marketplace_installs_this_plugin_from_the_stable_branch(self) -> None:
        """Pinned to `stable`, which moves only to a release tag (docs/RELEASING.md), so a
        change merged to main reaches marketplace installs only at the next release."""
        assert MARKETPLACE["name"] == "ledger-document-extraction"
        (only,) = MARKETPLACE["plugins"]
        assert only["name"] == MANIFEST["name"]
        assert only["source"] == {
            "source": "git-subdir",
            "url": "https://github.com/saademad200/ledger-document-extraction.git",
            "path": "plugin",
            "ref": "stable",
        }
        assert (REPO / only["source"]["path"]).resolve() == PLUGIN

    def test_the_readme_installs_with_the_marketplace_and_plugin_names(self) -> None:
        """`claude plugin install` takes plugin@marketplace; the marketplace is added first."""
        market = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text("utf-8"))
        readme = (PLUGIN / "README.md").read_text("utf-8")
        assert "/plugin marketplace add saademad200/ledger-document-extraction\n" in readme
        assert f"/plugin install {MANIFEST['name']}@{market['name']}\n" in readme
        assert "--marketplace" not in readme

    def test_one_version_everywhere(self) -> None:
        import tomllib
        project = tomllib.loads((REPO / "pyproject.toml").read_text("utf-8"))["project"]
        assert MANIFEST["version"] == INSTALL["version"] == project["version"] == "0.2.3"

    def test_the_display_name_claims_no_certification(self) -> None:
        """No held-out test has run under the bundled certificates: 'certified' appears
        nowhere in the name."""
        assert "certif" not in MANIFEST["displayName"].lower()

    def test_the_icon_meets_the_plugin_directory_rules(self) -> None:
        """The directory takes a square PNG, 512 to 2048 px a side, under 2 MB, and rejects
        SVG and WebP icons; the manifest names the file. The source is design/icon/icon.svg."""
        icon = (PLUGIN / MANIFEST["icon"]).resolve()
        assert icon == PLUGIN / ".claude-plugin" / "icon.png"
        data = icon.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR"
        width, height = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        assert width == height and 512 <= width <= 2048
        assert len(data) < 2 * 1024 * 1024
        stray = [p for p in PLUGIN.rglob("*") if p.suffix.lower() in (".svg", ".webp")]
        assert stray == []

    def test_the_bundled_certificates_are_the_repository_files_byte_for_byte(self) -> None:
        """The plugin ships exactly the published certificates, default and native set, with
        their scoring models and drift references, and nothing else."""
        def files(root: Path) -> set[str]:
            return {str(p.relative_to(root)) for folder in (root, root / "native")
                    if folder.is_dir() for p in folder.glob("*.json")
                    if p.name != "calibration.json"}
        bundled = files(PLUGIN / "certs")
        assert bundled == files(REPO / "certs")
        assert {"invoice.v1.json", "cord_receipt.v2.json", "native/invoice.v1.json"} <= bundled
        for name in bundled:
            assert (PLUGIN / "certs" / name).read_bytes() == \
                (REPO / "certs" / name).read_bytes(), name

    def test_each_certificate_record_is_its_calibration_report(self) -> None:
        """certs/calibration.json repeats what the calibration report recorded; nothing in it
        is typed by hand except what has not been measured."""
        records = json.loads((PLUGIN / "certs" / "calibration.json").read_text("utf-8"))
        shipped = {}
        for path in [*(PLUGIN / "certs").glob("*.json"), *(PLUGIN / "certs" / "native").glob(
                "*.json")]:
            if path.name.endswith((".model.json", ".scores.json")):
                continue
            data = json.loads(path.read_text("utf-8"))
            if "certificate_id" in data:
                shipped[data["certificate_id"]] = data
        assert set(records) == set(shipped)
        for cert_id, rec in records.items():
            report = json.loads((REPO / rec["report"]).read_text("utf-8"))
            assert report["certificate_id"] == cert_id
            run = report["run_record"]
            assert rec["claude_code_versions"] == run["backend_versions"]
            assert (rec["calibrated_from"], rec["calibrated_to"]) == \
                (run["started_at"], run["finished_at"])
            assert rec["corpus"] == shipped[cert_id]["corpus_name"] == report["corpus"]
            assert rec["held_out_test"] == "not yet run"
            if shipped[cert_id]["schema_id"] == "cord_receipt.v2":
                assert rec["line_items"] == "not certified"
                assert report["line_item_certificate_id"] is None

    def test_the_listing_states_each_certificate(self) -> None:
        def prose(path: Path) -> str:  # line breaks are not part of a phrase
            return " ".join(path.read_text("utf-8").split())
        readme = prose(PLUGIN / "README.md")
        certs_readme = prose(PLUGIN / "certs" / "README.md")
        records = json.loads((PLUGIN / "certs" / "calibration.json").read_text("utf-8"))
        for page in (readme, certs_readme):
            for cert_id in records:
                assert cert_id in page
            assert "not a PAC guarantee" in page
            assert "not certified" in page
        assert certs_readme.lower().count("held-out test not yet run") == len(records)
        assert "2.1.275" not in readme and "2.1.348" in readme

    def test_the_bundled_schemas_are_the_repository_configs_byte_for_byte(self) -> None:
        """A certificate is bound to its schema's hash: a copy that drifted would be refused
        everywhere, silently."""
        bundled = sorted(p.name for p in (PLUGIN / "schemas").glob("*.json"))
        assert bundled == sorted(p.name for p in (REPO / "configs").glob("*.json"))
        for name in bundled:
            assert (PLUGIN / "schemas" / name).read_bytes() == \
                (REPO / "configs" / name).read_bytes()

    def test_every_dependency_in_the_install_lock_is_pinned_by_hash(self) -> None:
        lines = (PLUGIN / "server" / "requirements.lock").read_text("utf-8")
        blocks = re.split(r"\n(?=[a-z0-9])", lines.strip())
        reqs = [b for b in blocks if re.match(r"[a-z0-9]", b)]
        assert reqs
        for block in reqs:
            assert "==" in block.split()[0], block.splitlines()[0]
            assert "--hash=sha256:" in block, block.splitlines()[0]

    def test_the_install_pin_is_whole_or_absent(self) -> None:
        url, sha = INSTALL["wheel_url"], INSTALL["sha256"]
        assert (url is None) == (sha is None)
        if url is not None:
            assert re.fullmatch(r"[0-9a-f]{64}", sha)
            assert url.startswith("https://github.com/saademad200/ledger-document-extraction/"
                                  f"releases/download/v{INSTALL['version']}/")

    def test_the_mcp_config_passes_the_data_folder_and_settings(self) -> None:
        config = json.loads((PLUGIN / ".mcp.json").read_text("utf-8"))["mcpServers"]["ledger"]
        assert config["args"] == ["${CLAUDE_PLUGIN_ROOT}/server/ledger_mcp.py"]
        assert config["env"] == {
            "LEDGER_PLUGIN_DATA": "${CLAUDE_PLUGIN_DATA}",
            "LEDGER_PLUGIN_CACHE": "${user_config.cache}",
            "LEDGER_PLUGIN_RETENTION_DAYS": "${user_config.retention_days}",
        }
        assert set(MANIFEST["userConfig"]) == {"cache", "retention_days"}


# --- the protocol ---------------------------------------------------------------------------


class TestTheProtocol:
    def test_handshake_tool_list_and_annotations(self, tmp_path: Path) -> None:
        replies = session([
            initialize(),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "ping"},
        ], env=server_env(tmp_path / "data"), cwd=tmp_path)
        init = replies["init"]["result"]
        assert init["protocolVersion"] == "2025-06-18"
        assert init["serverInfo"]["version"] == MANIFEST["version"]
        assert "tools" in init["capabilities"]
        tools = {t["name"]: t["annotations"] for t in replies[2]["result"]["tools"]}
        assert set(tools) == {"ledger_check", "ledger_install", "extract_document",
                              "ledger_purge"}
        assert tools["ledger_check"]["readOnlyHint"] is True
        for name in ("ledger_install", "extract_document", "ledger_purge"):
            assert tools[name]["readOnlyHint"] is False
        assert tools["ledger_purge"]["destructiveHint"] is True
        assert tools["extract_document"]["destructiveHint"] is False
        assert tools["extract_document"]["openWorldHint"] is True
        schemas = {t["name"]: t["inputSchema"] for t in replies[2]["result"]["tools"]}
        # Removed in 0.2.2: it hid nothing, because neither shipped schema marks a field pii.
        assert "redact_pii" not in schemas["extract_document"]["properties"]
        assert replies[3]["result"] == {}
        assert None not in replies  # the notification got no reply

    def test_a_redaction_request_is_refused_not_ignored(self, mcp: ModuleType,
                                                        tmp_path: Path) -> None:
        doc = tmp_path / "a.pdf"
        doc.write_bytes(b"%PDF-1.4")
        with pytest.raises(mcp.ToolError, match="does not redact"):
            mcp.tool_extract({"path": str(doc), "redact_pii": True})

    def test_an_unknown_protocol_version_gets_the_newest_one(self, tmp_path: Path) -> None:
        replies = session([initialize("1999-01-01")], env=server_env(tmp_path / "d"),
                          cwd=tmp_path)
        assert replies["init"]["result"]["protocolVersion"] == "2025-11-25"

    def test_errors_are_answered_not_fatal(self, tmp_path: Path) -> None:
        proc = subprocess.run(
            [sys.executable, str(SERVER)],
            input="not json\n" + json.dumps({"jsonrpc": "2.0", "id": 9, "method": "nope"})
            + "\n" + json.dumps(tool(10, "no_such_tool")) + "\n",
            capture_output=True, text=True, timeout=60, env=server_env(tmp_path / "d"),
        )
        replies = [json.loads(x) for x in proc.stdout.splitlines()]
        assert [r["error"]["code"] for r in replies] == [-32700, -32601, -32602]


# --- before setup ---------------------------------------------------------------------------


class TestBeforeSetup:
    def test_every_tool_answers_and_points_to_setup(self, tmp_path: Path) -> None:
        doc = tmp_path / "a.pdf"
        doc.write_bytes(b"%PDF-1.4")
        replies = session([initialize(), tool(1, "ledger_check"),
                           tool(2, "extract_document", path=str(doc)),
                           tool(3, "ledger_purge", all=True)],
                          env=server_env(tmp_path / "data"), cwd=tmp_path)
        check = text(replies[1])
        assert replies[1]["result"]["isError"] is False
        assert "[missing] Ledger is not installed" in check
        for cert_id in ("45823a6451c1d6bd", "d6d94d3addcbf2d4", "830e9f09a99cf6eb"):
            assert cert_id in check
        assert "held-out test not yet run" in check
        assert replies[2]["result"]["isError"] is True
        assert "/ledger-setup" in text(replies[2])
        assert replies[3]["result"]["isError"] is False

    def test_check_changes_nothing(self, tmp_path: Path) -> None:
        data = tmp_path / "data"
        session([initialize(), tool(1, "ledger_check")], env=server_env(data), cwd=tmp_path)
        assert not data.exists()

    def test_install_refuses_while_no_release_is_pinned(self, mcp: ModuleType) -> None:
        if INSTALL["sha256"] is not None:
            pytest.skip("a release is pinned")
        with pytest.raises(mcp.ToolError, match="pins no Ledger release"):
            mcp.tool_install({})


class TestInstall:
    def test_a_wheel_whose_hash_differs_is_not_installed(
        self, mcp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wheel = tmp_path / "ledger_extract-0.2.0-py3-none-any.whl"
        wheel.write_bytes(b"not the pinned bytes")
        monkeypatch.setattr(mcp, "install_spec", lambda: {
            "version": "0.2.0", "wheel_url": wheel.as_uri(), "sha256": "0" * 64,
            "requirements": "requirements.lock"})
        with pytest.raises(mcp.ToolError, match="not the pinned"):
            mcp.tool_install({})
        data = tmp_path / "data"
        assert not (data / "venv").exists()
        assert not any((data / "downloads").iterdir())  # no partial download is left

    def test_only_https_downloads(self, mcp: ModuleType, tmp_path: Path) -> None:
        with pytest.raises(mcp.ToolError, match="only https"):
            mcp._download("http://example.invalid/x.whl", tmp_path / "x.whl", "0" * 64)

    # The data folder can be overridden (LEDGER_PLUGIN_DATA), so data/venv may be anyone's.

    def _pinned_wheel(self, mcp: ModuleType, tmp_path: Path,
                      monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
        """Pin a local wheel and stand in for venv and pip; returns the commands run."""
        wheel = tmp_path / "ledger_extract-0.2.0-py3-none-any.whl"
        wheel.write_bytes(b"the pinned bytes")
        monkeypatch.setattr(mcp, "install_spec", lambda: {
            "version": "0.2.0", "wheel_url": wheel.as_uri(),
            "sha256": hashlib.sha256(b"the pinned bytes").hexdigest(),
            "requirements": "requirements.lock"})
        ran: list[list[str]] = []

        def fake_run(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess:
            ran.append(cmd)
            if cmd[1:3] == ["-m", "venv"]:
                Path(cmd[3], "bin").mkdir(parents=True)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        monkeypatch.setattr(mcp, "_run", fake_run)
        monkeypatch.setattr(mcp, "installed_ledger", lambda _data: None)
        return ran

    def test_a_venv_this_plugin_did_not_make_is_left_alone(
        self, mcp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ran = self._pinned_wheel(mcp, tmp_path, monkeypatch)
        theirs = tmp_path / "data" / "venv"
        (theirs / "bin").mkdir(parents=True)
        (theirs / "bin" / "python").write_text("someone else's")
        with pytest.raises(mcp.ToolError, match="did not make it and will not delete it"):
            mcp.tool_install({})
        assert (theirs / "bin" / "python").read_text() == "someone else's"
        assert ran == []

    def test_a_marker_someone_else_wrote_does_not_make_it_ours(
        self, mcp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._pinned_wheel(mcp, tmp_path, monkeypatch)
        theirs = tmp_path / "data" / "venv"
        theirs.mkdir(parents=True)
        (theirs / "ledger-install.json").write_text(json.dumps({"version": "0.2.0"}))
        with pytest.raises(mcp.ToolError, match=r"no ledger-install\.json from this plugin"):
            mcp.tool_install({})
        assert (theirs / "ledger-install.json").exists()

    def test_a_venv_that_is_a_link_is_left_alone_even_with_our_marker(
        self, mcp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ran = self._pinned_wheel(mcp, tmp_path, monkeypatch)
        target = tmp_path / "elsewhere"
        target.mkdir()
        mcp._write_marker(target, state="installed", version="0.1.0", sha256="0" * 64)
        (target / "keep.txt").write_text("keep")
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "venv").symlink_to(target, target_is_directory=True)
        with pytest.raises(mcp.ToolError, match="is a symbolic link"):
            mcp.tool_install({})
        assert (target / "keep.txt").exists() and (tmp_path / "data" / "venv").is_symlink()
        assert ran == []

    def test_our_own_venv_is_replaced(
        self, mcp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ran = self._pinned_wheel(mcp, tmp_path, monkeypatch)
        ours = tmp_path / "data" / "venv"
        ours.mkdir(parents=True)
        mcp._write_marker(ours, state="installed", version="0.1.0", sha256="0" * 64)
        (ours / "stale.txt").write_text("from the last install")
        reply = mcp.tool_install({})
        assert "Installed Ledger 0.2.0" in reply
        assert not (ours / "stale.txt").exists()
        marker = mcp._read_marker(ours)
        assert marker is not None and marker["state"] == "installed"
        assert marker["sha256"] == hashlib.sha256(b"the pinned bytes").hexdigest()
        assert [c[1:3] for c in ran] == [["-m", "venv"], ["-m", "pip"], ["-m", "pip"]]

    def test_an_install_killed_part_way_is_still_ours(
        self, mcp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The marker goes in before pip runs, so a venv left by a killed install is
        recognised and replaced, not refused forever."""
        self._pinned_wheel(mcp, tmp_path, monkeypatch)
        ours = tmp_path / "data" / "venv"
        ours.mkdir(parents=True)
        mcp._write_marker(ours, state="installing", version="0.2.0", sha256="0" * 64)
        assert "Installed Ledger 0.2.0" in mcp.tool_install({})
        assert mcp._read_marker(ours)["state"] == "installed"


# --- the cache: purge and retention ---------------------------------------------------------


class TestPurge:
    def test_by_age_deletes_old_entries_only_and_nothing_else(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        cache = tmp_path / "data" / "cache"
        old, new = entry(cache, 1, age_days=10), entry(cache, 2, age_days=1)
        others = [cache / "notes.txt", cache / "README.json", cache / ".gitignore"]
        for p in others:
            p.write_text("keep", encoding="utf-8")
        report = mcp.purge_cache(tmp_path / "data", older_than_days=7)
        assert (report["deleted"], report["kept"]) == (1, 1)
        assert not old.exists() and new.exists()
        assert all(p.exists() for p in others)

    def test_all(self, mcp: ModuleType, tmp_path: Path) -> None:
        cache = tmp_path / "data" / "cache"
        for n in range(3):
            entry(cache, n)
        (cache / "keep.txt").write_text("x")
        reply = mcp.tool_purge({"all": True})
        assert "Deleted 3" in reply
        assert [p.name for p in cache.iterdir()] == ["keep.txt"]

    def test_a_cache_folder_that_is_a_link_is_refused(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        elsewhere = tmp_path / "elsewhere"
        victim = entry(elsewhere, 1, age_days=30)
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "cache").symlink_to(elsewhere, target_is_directory=True)
        with pytest.raises(mcp.ToolError, match="symbolic link"):
            mcp.tool_purge({"all": True})
        assert victim.exists()

    def test_a_cache_folder_outside_the_data_folder_is_refused(
        self, mcp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The resolved folder must sit inside the resolved data folder, whatever the
        reason it does not (here a bind-mount-like stand-in: resolve() pointed away)."""
        victim = entry(tmp_path / "elsewhere", 1, age_days=30)
        entry(tmp_path / "data" / "cache", 2)
        real_resolve = Path.resolve

        def resolve(self: Path, strict: bool = False) -> Path:
            if self.name == "cache":
                return (tmp_path / "elsewhere").resolve()
            return real_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", resolve)
        with pytest.raises(mcp.ToolError, match="outside the plugin's data folder"):
            mcp.tool_purge({"all": True})
        assert victim.exists()

    def test_a_link_inside_the_cache_is_neither_followed_nor_deleted(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        victim = tmp_path / "precious.json"
        victim.write_text("mine")
        cache = tmp_path / "data" / "cache"
        cache.mkdir(parents=True)
        link = cache / ENTRY.format(7)
        link.symlink_to(victim)
        report = mcp.purge_cache(tmp_path / "data", everything=True)
        assert report["refused_links"] == [link.name]
        assert victim.read_text() == "mine" and link.is_symlink()

    def test_the_arguments_are_one_or_the_other(self, mcp: ModuleType) -> None:
        for bad in ({}, {"all": True, "older_than_days": 3}, {"older_than_days": -1}):
            with pytest.raises(mcp.ToolError):
                mcp.tool_purge(bad)

    def test_ocr_results_go_by_age_with_the_transcripts(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        ocr = tmp_path / "data" / "cache" / "ocr"
        old, new = ocr_entry(ocr, 1, age_days=10), ocr_entry(ocr, 2, age_days=1)
        (ocr / "notes.txt").write_text("keep")
        report = mcp.purge_cache(tmp_path / "data", older_than_days=7)
        assert (report["deleted"], report["kept"]) == (1, 1)
        assert not old.exists() and new.exists() and (ocr / "notes.txt").exists()

    def test_an_ocr_folder_that_is_a_link_is_refused(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        victim = ocr_entry(tmp_path / "elsewhere", 1, age_days=30)
        cache = tmp_path / "data" / "cache"
        cache.mkdir(parents=True)
        (cache / "ocr").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
        with pytest.raises(mcp.ToolError, match="symbolic link"):
            mcp.tool_purge({"all": True})
        with pytest.raises(mcp.ToolError, match="symbolic link"):
            mcp.cache_dir(tmp_path / "data")  # so extract_document refuses it too
        assert victim.exists()

    def test_check_counts_ocr_results(self, mcp: ModuleType, tmp_path: Path) -> None:
        entry(tmp_path / "data" / "cache", 1)
        ocr_entry(tmp_path / "data" / "cache" / "ocr", 1)
        assert "1 transcript(s), 2 bytes, and 1 OCR page result(s)" in mcp.tool_check({})


class TestTheFolderLedger020Left:
    """0.2.0 ran with the data folder as its working folder and wrote OCR page text to
    .ledger_cache/ocr/ there, whatever the cache setting. ledger_check reports it, and
    ledger_purge removes it; nothing outside the data folder is ever touched."""

    def leftover(self, tmp_path: Path, n: int = 2) -> Path:
        folder = tmp_path / "data" / ".ledger_cache" / "ocr"
        folder.mkdir(parents=True)
        for i in range(n):
            ocr_entry(folder, i)
        return folder

    def test_check_reports_it_and_changes_nothing(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        folder = self.leftover(tmp_path)
        reply = mcp.tool_check({})
        assert f"Ledger 0.2.0 left page text from OCR in {folder}: 2 file(s)" in reply
        assert "/ledger-purge" in reply
        assert len(list(folder.iterdir())) == 2

    def test_check_says_nothing_when_there_is_none(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        (tmp_path / "data").mkdir()
        assert "Ledger 0.2.0 left" not in mcp.tool_check({})

    def test_an_empty_folder_is_reported_as_empty(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        self.leftover(tmp_path, n=0)
        assert "left an empty folder" in mcp.tool_check({})

    def test_purge_removes_it_whatever_the_age_given(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        self.leftover(tmp_path)
        recent = entry(tmp_path / "data" / "cache", 1, age_days=1)
        reply = mcp.tool_purge({"older_than_days": 30})
        assert "Removed the page text Ledger 0.2.0 left" in reply and "2 file(s)" in reply
        assert not (tmp_path / "data" / ".ledger_cache").exists()
        assert recent.exists()  # the age still governs the cache itself

    def test_anything_else_in_it_is_left_alone(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        folder = self.leftover(tmp_path)
        (folder / "notes.txt").write_text("mine")
        reply = mcp.tool_purge({"all": True})
        assert (folder / "notes.txt").read_text() == "mine"
        assert [p.name for p in folder.iterdir()] == ["notes.txt"]
        assert "ocr/notes.txt" in reply

    def test_a_link_in_its_place_is_refused_and_not_followed(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        victim = ocr_entry(tmp_path / "elsewhere" / "ocr", 1)
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / ".ledger_cache").symlink_to(tmp_path / "elsewhere",
                                                         target_is_directory=True)
        assert "symbolic link" in mcp.tool_check({})
        assert "symbolic link" in mcp.tool_purge({"all": True})
        assert victim.exists()

    def test_a_link_inside_it_is_neither_followed_nor_deleted(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        victim = tmp_path / "precious.json"
        victim.write_text("mine")
        folder = self.leftover(tmp_path, n=0)
        (folder / f"{7:032x}.json").symlink_to(victim)
        mcp.tool_purge({"all": True})
        assert victim.read_text() == "mine"


class TestRetention:
    def test_old_transcripts_go_when_the_server_starts(self, tmp_path: Path) -> None:
        cache = tmp_path / "data" / "cache"
        old, new = entry(cache, 1, age_days=8), entry(cache, 2, age_days=6)
        session([initialize()], env=server_env(tmp_path / "data"), cwd=tmp_path)
        deadline = time.time() + 10
        while old.exists() and time.time() < deadline:
            time.sleep(0.1)
        assert not old.exists() and new.exists()

    def test_old_ocr_results_go_too(self, mcp: ModuleType, tmp_path: Path) -> None:
        ocr = tmp_path / "data" / "cache" / "ocr"
        old, new = ocr_entry(ocr, 1, age_days=8), ocr_entry(ocr, 2, age_days=6)
        mcp.apply_retention()
        assert not old.exists() and new.exists()

    def test_retention_leaves_the_0_2_0_folder_to_purge(
        self, mcp: ModuleType, tmp_path: Path
    ) -> None:
        """Only ledger_purge removes it, when asked: nothing is deleted automatically
        outside the cache folder."""
        entry(tmp_path / "data" / "cache", 1)
        left = ocr_entry(tmp_path / "data" / ".ledger_cache" / "ocr", 1, age_days=30)
        mcp.apply_retention()
        assert left.exists()

    def test_the_setting_is_honoured(self, mcp: ModuleType, tmp_path: Path,
                                     monkeypatch: pytest.MonkeyPatch) -> None:
        cache = tmp_path / "data" / "cache"
        mid = entry(cache, 1, age_days=4)
        monkeypatch.setenv("LEDGER_PLUGIN_RETENTION_DAYS", "3")
        mcp.apply_retention()
        assert not mid.exists()

    @pytest.mark.parametrize("value, days", [
        ("${user_config.retention_days}", 7), ("", 7), ("0", 7), ("abc", 7), ("30", 30),
    ])
    def test_unset_or_invalid_retention_means_seven_days(
        self, mcp: ModuleType, monkeypatch: pytest.MonkeyPatch, value: str, days: float
    ) -> None:
        monkeypatch.setenv("LEDGER_PLUGIN_RETENTION_DAYS", value)
        assert mcp.retention_days() == days

    @pytest.mark.parametrize("value, on", [
        ("${user_config.cache}", True), ("true", True), ("false", False), ("0", False),
    ])
    def test_the_cache_switch(self, mcp: ModuleType, monkeypatch: pytest.MonkeyPatch,
                              value: str, on: bool) -> None:
        monkeypatch.setenv("LEDGER_PLUGIN_CACHE", value)
        assert mcp.cache_enabled() is on


# --- certificates and the Claude Code version -----------------------------------------------


def _certificate(cid: str, schema: str, mix: dict[str, int]) -> dict[str, Any]:
    return {"certificate_id": cid, "schema_id": schema, "tier": "tier1_practical",
            "alpha": 0.02, "delta": 0.05, "evidence_mix": mix, "corpus_name": "c"}


class TestCertificates:
    def test_none_bundled_says_so(self, mcp: ModuleType, tmp_path: Path,
                                  monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(mcp, "ROOT", tmp_path)
        assert mcp.certificate_lines() == [mcp.NO_CERTIFICATE]

    def test_each_bundled_certificate_is_stated_exactly(self, mcp: ModuleType) -> None:
        lines = {line.split(" (")[0]: line for line in mcp.certificate_lines()}
        assert lines.keys() == {"invoice.v1: d6d94d3addcbf2d4", "invoice.v1: 45823a6451c1d6bd",
                                "cord_receipt.v2: 830e9f09a99cf6eb"}
        native = lines["invoice.v1: 45823a6451c1d6bd"]
        assert "native set; tier1_practical, an expected-error bound, not a PAC guarantee; " \
            "alpha 0.05, delta 0.05; calibrated on native-invoices (native-text PDF pages); " \
            "held-out test not yet run" in native
        cord = lines["cord_receipt.v2: 830e9f09a99cf6eb"]
        assert "alpha 0.05, delta 0.025" in cord and "calibrated on cord (image pages" in cord
        assert cord.endswith("held-out test not yet run; line items not certified)")
        assert "line items" not in lines["invoice.v1: d6d94d3addcbf2d4"]

    def test_a_result_with_no_certificate_applied_says_everything_goes_to_review(
        self, mcp: ModuleType
    ) -> None:
        result = {"doc_id": "d", "schema_id": "invoice.v1", "n_pages": 1, "calibrated": False,
                  "certificate_id": None, "models": {}, "fields": [],
                  "warnings": ["certificate refused: example reason"]}
        summary = mcp.summarise(result, "", None)
        assert "Certificate: none applied. Every field goes to your review" in summary
        assert "Warning: certificate refused: example reason" in summary

    def test_both_sets_are_listed(self, mcp: ModuleType, tmp_path: Path,
                                  monkeypatch: pytest.MonkeyPatch) -> None:
        (tmp_path / "certs" / "native").mkdir(parents=True)
        (tmp_path / "certs" / "invoice.v1.json").write_text(
            json.dumps(_certificate("aaaa", "invoice.v1", {"ocr": 30})))
        (tmp_path / "certs" / "invoice.v1.model.json").write_text("{}")
        (tmp_path / "certs" / "native" / "invoice.v1.json").write_text(
            json.dumps(_certificate("bbbb", "invoice.v1", {"native": 74})))
        monkeypatch.setattr(mcp, "ROOT", tmp_path)
        found = {(c["set"], c["certificate_id"]) for c in mcp.bundled_certificates()}
        assert found == {("default", "aaaa"), ("native", "bbbb")}

    def _result(self, version: str) -> dict[str, Any]:
        return {"doc_id": "d", "schema_id": "invoice.v1", "n_pages": 1, "calibrated": True,
                "certificate_id": "aaaa",
                "models": {"hunter": {"requested": "m", "reported": "m",
                                      "backend_version": version}},
                "fields": [], "warnings": []}

    def test_a_different_claude_code_version_is_a_warning_with_both_versions(
        self, mcp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "certs").mkdir()
        (tmp_path / "certs" / "calibration.json").write_text(
            json.dumps({"aaaa": {"claude_code_versions": ["2.1.347"]}}))
        monkeypatch.setattr(mcp, "ROOT", tmp_path)
        warned = mcp.summarise(self._result("2.1.348"), "aaaa", None)
        assert "calibrated with Claude Code 2.1.347; this call ran on 2.1.348" in warned
        assert "warning, not a refusal" in warned
        assert "Warning" not in mcp.summarise(self._result("2.1.347"), "aaaa", None)

    def test_the_engine_s_version_format_matches_the_run_record_s(
        self, mcp: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The CLI backend reports 'claude-code 2.1.348', and so does the run record: the
        same version, so no warning, and a different one is named as a bare number."""
        (tmp_path / "certs").mkdir()
        (tmp_path / "certs" / "calibration.json").write_text(
            json.dumps({"aaaa": {"claude_code_versions": ["claude-code 2.1.348"]}}))
        monkeypatch.setattr(mcp, "ROOT", tmp_path)
        same = mcp.summarise(self._result("claude-code 2.1.348"), "aaaa", None)
        assert "Warning" not in same and "Claude Code: 2.1.348" in same
        warned = mcp.summarise(self._result("claude-code 2.1.349"), "aaaa", None)
        assert "calibrated with Claude Code 2.1.348; this call ran on 2.1.349" in warned


# --- end to end, with a stand-in claude -----------------------------------------------------


def fake_claude(folder: Path) -> tuple[Path, Path]:
    """A `claude` that answers every reading with the invoice's true values, as the model it
    was asked for, and records each call."""
    record = folder / "calls.txt"
    script = folder / "bin" / "claude"
    script.parent.mkdir(parents=True)
    answer = json.dumps(TRUTH)
    script.write_text(
        f"#!{sys.executable} -I\n"
        "import json, sys\n"
        "argv = sys.argv[1:]\n"
        "if '--version' in argv:\n"
        "    print('9.9.9 (Claude Code)'); sys.exit(0)\n"
        "sys.stdin.read()\n"
        f"open({str(record)!r}, 'a').write('call\\n')\n"
        "model = argv[argv.index('--model') + 1] if '--model' in argv else 'x'\n"
        f"answer = json.loads({answer!r})\n"
        "usage = {'input_tokens': 1, 'output_tokens': 1, 'cache_creation_input_tokens': 0,\n"
        "         'cache_read_input_tokens': 0}\n"
        "for e in [\n"
        "    {'type': 'system', 'subtype': 'init', 'model': model,\n"
        "     'claude_code_version': '9.9.9'},\n"
        "    {'type': 'assistant', 'message': {'model': model, 'content': [\n"
        "        {'type': 'text', 'text': json.dumps(answer)}]}},\n"
        "    {'type': 'result', 'subtype': 'success', 'is_error': False, 'usage': usage,\n"
        "     'total_cost_usd': 0.0, 'modelUsage': {model: {}}, 'structured_output': answer},\n"
        "]:\n"
        "    print(json.dumps(e))\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script, record


def invoice_pdf(path: Path) -> Path:
    from reportlab.pdfgen import canvas

    path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(path), pagesize=(595, 400), invariant=1)
    c.setFont("Helvetica", 12)
    for j, line in enumerate(INVOICE_LINES):
        c.drawString(40, 360 - j * 40, line)
    c.save()
    return path


@pytest.fixture
def installed(tmp_path: Path) -> dict[str, Any]:
    """A data folder whose `venv` is the environment these tests run in, a stand-in claude on
    PATH, an invoice, and an empty project folder for the server to run in."""
    if sys.prefix == sys.base_prefix:
        pytest.skip("needs the tests to run inside a virtual environment")
    data = tmp_path / "data"
    data.mkdir()
    (data / "venv").symlink_to(Path(sys.prefix), target_is_directory=True)
    script, record = fake_claude(tmp_path / "fake")
    project = tmp_path / "project"
    project.mkdir()
    doc = invoice_pdf(tmp_path / "docs" / "invoice.pdf")
    env = server_env(data, PATH=f"{script.parent}{os.pathsep}{os.environ.get('PATH', '')}")
    return {"data": data, "record": record, "project": project, "doc": doc, "env": env}


def n_calls(record: Path) -> int:
    return len(record.read_text().splitlines()) if record.exists() else 0


class TestExtractEndToEnd:
    def test_a_native_invoice_is_read_under_the_bundled_native_certificate(
        self, installed: dict[str, Any]
    ) -> None:
        """The engine picks the native set for a native-text PDF and decides each field under
        it; the plugin states the certificate exactly and adds only the version warning (the
        stand-in CLI reports 9.9.9)."""
        replies = session([initialize(), tool(1, "extract_document",
                                              path=str(installed["doc"]))],
                          env=installed["env"], cwd=installed["project"])
        result = replies[1]["result"]
        summary = text(replies[1])
        assert result["isError"] is False, summary
        assert "Certificate: invoice.v1: 45823a6451c1d6bd (native set; tier1_practical, an " \
            "expected-error bound, not a PAC guarantee;" in summary
        assert "held-out test not yet run" in summary
        assert "calibrated with Claude Code 2.1.348; this call ran on 9.9.9" in summary
        assert "invoice_number: \"INV-2026-0871\" (page 1" in summary
        assert "hunter asked claude-sonnet-5, served claude-sonnet-5" in summary
        structured = result["structuredContent"]
        assert structured["calibrated"] is True
        assert structured["certificate_id"] == "45823a6451c1d6bd"
        accepted = [f for f in structured["fields"] if f["decision"] == "auto_accept"]
        assert f"Accepted under the certificate ({len(accepted)})" in summary
        assert all(f["confidence"] >= 0.6753536404444148 for f in accepted)
        assert n_calls(installed["record"]) >= 1
        assert list(installed["project"].iterdir()) == []  # nothing in the user's folder

    def test_the_cache_is_private_git_ignored_and_replays(
        self, installed: dict[str, Any]
    ) -> None:
        msgs = [initialize(), tool(1, "extract_document", path=str(installed["doc"]))]
        session(msgs, env=installed["env"], cwd=installed["project"])
        first = n_calls(installed["record"])
        cache = installed["data"] / "cache"
        assert stat.S_IMODE(cache.stat().st_mode) == 0o700
        assert (cache / ".gitignore").read_text() == "*\n"
        assert (cache / "CACHEDIR.TAG").read_text().startswith(
            "Signature: 8a477f597d28d172789f06886806bc55")
        entries = list(cache.glob("*.json"))
        assert entries
        assert {stat.S_IMODE(p.stat().st_mode) for p in entries} == {0o600}
        session(msgs, env=installed["env"], cwd=installed["project"])
        assert n_calls(installed["record"]) == first  # the second reading replayed

    def test_with_the_cache_off_nothing_is_written(self, installed: dict[str, Any]) -> None:
        env = {**installed["env"], "LEDGER_PLUGIN_CACHE": "false"}
        replies = session([initialize(), tool(1, "extract_document",
                                              path=str(installed["doc"]))],
                          env=env, cwd=installed["project"])
        assert replies[1]["result"]["isError"] is False
        assert not (installed["data"] / "cache").exists()

    def test_a_saved_result_is_new_owner_only_and_never_overwritten(
        self, installed: dict[str, Any]
    ) -> None:
        out = installed["project"] / "result.json"
        msgs = [initialize(), tool(1, "extract_document", path=str(installed["doc"]),
                                   out=str(out))]
        replies = session(msgs, env=installed["env"], cwd=installed["project"])
        assert replies[1]["result"]["isError"] is False
        saved = out.read_bytes()
        assert json.loads(saved)["schema_id"] == "invoice.v1"
        assert stat.S_IMODE(out.stat().st_mode) == 0o600
        again = session(msgs, env=installed["env"], cwd=installed["project"])
        assert again[1]["result"]["isError"] is True
        assert "never overwrites" in text(again[1])
        assert out.read_bytes() == saved

    def test_an_unknown_schema_or_missing_file_is_refused_before_any_call(
        self, installed: dict[str, Any]
    ) -> None:
        replies = session([initialize(),
                           tool(1, "extract_document", path=str(installed["doc"]),
                                schema="passport"),
                           tool(2, "extract_document", path="/no/such/file.pdf")],
                          env=installed["env"], cwd=installed["project"])
        assert "Unknown schema" in text(replies[1])
        assert "No file at" in text(replies[2])
        assert n_calls(installed["record"]) == 0

    def test_check_reports_the_installed_ledger_and_the_cli(
        self, installed: dict[str, Any]
    ) -> None:
        replies = session([initialize(), tool(1, "ledger_check")],
                          env=installed["env"], cwd=installed["project"])
        report = text(replies[1])
        assert "Claude Code 9.9.9" in report
        assert re.search(r"\[(ok|warn)\] Ledger", report)


# --- the release pin ------------------------------------------------------------------------


@pytest.mark.release
@pytest.mark.skipif(not os.environ.get("LEDGER_RELEASE_CHECK"),
                    reason="downloads the release asset; set LEDGER_RELEASE_CHECK=1")
def test_the_pinned_hash_matches_the_wheel_attached_to_the_release() -> None:
    """Fails if the wheel attached to the GitHub release is not the file whose hash the
    plugin pins: install would refuse it on every machine."""
    if INSTALL["sha256"] is None:
        pytest.skip("no release is pinned yet")
    with urllib.request.urlopen(INSTALL["wheel_url"], timeout=120) as resp:
        digest = hashlib.sha256(resp.read()).hexdigest()
    assert digest == INSTALL["sha256"]


# --- what the plugin's README claims about the network --------------------------------------

NETWORK_MODULES = {"socket", "ssl", "urllib", "http", "requests", "httpx", "aiohttp",
                   "anthropic", "websocket", "websockets"}
# Not on the path that reads a document in the plugin: the API-key backend and the HTTP
# service. Each is used only when chosen explicitly.
OFF_THE_EXTRACTION_PATH = {"backends_sdk.py", "api.py"}


def test_the_privacy_page_cites_the_lines_that_isolate_a_call() -> None:
    """plugin/PRIVACY.md points at these lines of backends.py; keep the pointers true."""
    page = (PLUGIN / "PRIVACY.md").read_text("utf-8")
    # The text and the links' line anchors name the same lines.
    assert "backends.py#L570-L582), lines 570–582" in page
    assert "backends.py#L357), from line 357" in page
    lines = (REPO / "src" / "ledger" / "backends.py").read_text("utf-8").splitlines()
    assert lines[356].startswith("CLI_ENV_ALLOWLIST")
    call = "\n".join(lines[569:582])
    for flag in ('"--setting-sources", ""', '"--tools", ""', '"--strict-mcp-config"',
                 '"--no-session-persistence"'):
        assert flag in call
    assert "--settings" not in "\n".join(lines).replace("--setting-sources", "")


REPO_URL = "https://github.com/saademad200/ledger-document-extraction"
_FENCED = re.compile(r"^(```|~~~).*?^\1", re.S | re.M)
_CODE_SPAN = re.compile(r"`[^`\n]*`")
_INLINE = re.compile(r"\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_AUTOLINK = re.compile(r"<(https?://[^>\s]+)>")
_REFERENCE = re.compile(r"^ {0,3}\[[^\]]+\]:\s*<?([^\s>]+)>?", re.M)
_REPO_CONTENT = re.compile(r"^/(blob|tree)/stable/([^#?]+?)/?(?:#L(\d+)(?:-L(\d+))?)?$")


def _link_problems(md: Path, text: str) -> list[str]:
    """Why each link in this Markdown file breaks the rule, if it does. The directory reads
    only plugin/, so a relative link must stay inside it; a link to a file of this repository
    must go through `stable`, which moves only to a release."""
    text = _CODE_SPAN.sub("``", _FENCED.sub("", text))
    targets = (_INLINE.findall(text) + _AUTOLINK.findall(text) + _REFERENCE.findall(text))
    problems = []
    for target in targets:
        where = f"{md.relative_to(REPO)}: {target}"
        if target.startswith(("#", "mailto:")):
            continue
        if target.startswith(REPO_URL):
            rest = target[len(REPO_URL):]
            if rest in ("", "/", "/issues") or rest.startswith("/issues/"):
                continue
            match = _REPO_CONTENT.match(rest)
            if not match:
                problems.append(f"{where}: a file of this repository not on /blob/stable/ "
                                "or /tree/stable/")
                continue
            kind, path, first, last = match.groups()
            local = REPO / path
            if not (local.is_file() if kind == "blob" else local.is_dir()):
                problems.append(f"{where}: no such {'file' if kind == 'blob' else 'folder'}")
            elif first:
                n = len(local.read_text("utf-8").splitlines())
                if max(int(first), int(last or first)) > n:
                    problems.append(f"{where}: past the file's {n} lines")
            continue
        if "saademad200/ledger-document-extraction" in target:
            problems.append(f"{where}: this repository by another address")
            continue
        if "://" in target:
            continue
        local = (md.parent / target.split("#", 1)[0]).resolve()
        if not local.is_relative_to(PLUGIN.resolve()):
            problems.append(f"{where}: leaves plugin/")
        elif not local.exists():
            problems.append(f"{where}: no such file")
    return problems


def test_no_link_in_the_plugin_leaves_it_or_bypasses_stable() -> None:
    """The directory reads and scans only plugin/, so a relative link out of it breaks in the
    listing. Links to the rest of the repository are absolute and go through `stable`."""
    pages = sorted(PLUGIN.rglob("*.md"))
    assert PLUGIN / "README.md" in pages and PLUGIN / "PRIVACY.md" in pages
    problems = [p for md in pages for p in _link_problems(md, md.read_text("utf-8"))]
    assert problems == []


def test_the_link_rule_catches_what_it_should() -> None:
    md = PLUGIN / "README.md"
    bad = {
        "[a](../reports/x.md)": "leaves plugin/",
        "![b](../design/icon/icon.svg)": "leaves plugin/",
        "[c](missing.md)": "no such file",
        f"[d]({REPO_URL}/blob/main/plugin/README.md)": "not on /blob/stable/",
        f"<{REPO_URL}/tree/v0.2.2/plugin>": "not on /blob/stable/",
        f"[e]({REPO_URL}/blob/stable/nowhere.md)": "no such file",
        f"[f]({REPO_URL}/blob/stable/src/ledger/backends.py#L99999)": "past the file's",
        "[g](https://raw.githubusercontent.com/saademad200/ledger-document-extraction/stable/x)":
            "another address",
        f"[h]: {REPO_URL}/blob/main/x.md": "not on /blob/stable/",
    }
    for text, why in bad.items():
        problems = _link_problems(md, text)
        assert len(problems) == 1 and why in problems[0], (text, problems)
    good = (f"[a](images/demo.png) [b]({REPO_URL}) [c]({REPO_URL}/issues) [d](#limits) "
            f"[e]({REPO_URL}/blob/stable/src/ledger/backends.py#L570-L582) "
            f"[f]({REPO_URL}/tree/stable/plugin) `[g](../in-code.md)` [h](https://example.org)")
    assert _link_problems(md, good) == []


def test_ledger_reads_a_document_without_a_network_library_of_its_own() -> None:
    """plugin/README.md says Ledger's own code opens no network connection while it reads a
    document. Its only outbound path is the claude CLI it starts as a subprocess."""
    import ast

    offenders = []
    for path in sorted((REPO / "src" / "ledger").glob("*.py")):
        if path.name in OFF_THE_EXTRACTION_PATH:
            continue
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            offenders += [f"{path.name}: {n}" for n in names
                          if n.split(".")[0] in NETWORK_MODULES]
    assert offenders == []
