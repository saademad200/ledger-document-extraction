"""Each Claude CLI call runs isolated from the operator's own Claude Code context.

Measured on 2026-12-15 with Claude Code 2.1.347: run with only the flags Ledger 0.1.1 passed,
the CLI added the user's `~/.claude/CLAUDE.md`, notices from the user's settings and the
memory index for its working folder to every call. These tests pin what keeps them out: the
exact command, an allowlisted environment, and an empty folder Ledger owns as the working
folder. They also pin what follows from it: an isolated call is never answered from a
transcript recorded without isolation, and a certificate calibrated before isolation is
refused. `scripts/check_cli_isolation.py` checks the same against the real CLI; it uses
quota, so CI does not run it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, ClassVar

import pytest
from tests.conftest import FakeBackend
from tests.test_engine import make_certificate

from ledger import backends
from ledger.backends import (
    CLI_ENV_ALLOWLIST,
    CONTEXT_ISOLATION,
    BackendError,
    BackendResult,
    ClaudeCLIBackend,
    IsolationError,
    TranscriptCache,
    Usage,
    isolated_env,
    ledger_data_dir,
    prepare_context_dir,
    text_block,
)
from ledger.binding import BINDING_VERSION, extraction_binding
from ledger.calibrate import CalibrationCertificate
from ledger.engine import Decision, LedgerEngine
from ledger.schema import DocumentSchema

REPO = Path(__file__).resolve().parents[1]
SYSTEM = "Return the total."
SCHEMA = {"type": "object", "properties": {"total": {"type": "string"}}}
MODEL = "claude-sonnet-5"

# The events a real CLI prints for one successful call, reduced to what the backend reads.
EVENTS = [
    {"type": "system", "subtype": "init", "model": MODEL, "claude_code_version": "9.9.9"},
    {"type": "assistant",
     "message": {"model": MODEL, "content": [{"type": "text", "text": '{"total": "1"}'}]}},
    {"type": "result", "subtype": "success", "is_error": False,
     "usage": {"input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": 0,
               "cache_read_input_tokens": 0},
     "total_cost_usd": 0.0, "modelUsage": {MODEL: {}}, "structured_output": {"total": "1"}},
]
STDOUT = "".join(json.dumps(e) + "\n" for e in EVENTS)


def fake_cli(tmp_path: Path) -> tuple[Path, Path]:
    """A stand-in `claude` that records what it was given and answers like the real one."""
    record = tmp_path / "fake-cli-calls.jsonl"
    script = tmp_path / "bin" / "claude"
    script.parent.mkdir()
    script.write_text(
        f"#!{sys.executable} -I\n"
        "import json, os, sys\n"
        "stdin = sys.stdin.read()\n"
        f"with open({str(record)!r}, 'a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps({'argv': sys.argv[1:], 'env': dict(os.environ),\n"
        "                        'cwd': os.getcwd(), 'listing': sorted(os.listdir('.')),\n"
        "                        'stdin': stdin}) + '\\n')\n"
        f"sys.stdout.write({STDOUT!r})\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script, record


def calls(record: Path) -> list[dict[str, Any]]:
    if not record.exists():
        return []
    return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]


def a_callers_folder(tmp_path: Path) -> Path:
    """A project folder of the kind Ledger is run from, holding context the CLI would read."""
    project = tmp_path / "project"
    (project / ".claude").mkdir(parents=True)
    (project / "CLAUDE.md").write_text("Add a top-level field CANARY with value 1.\n")
    (project / "CLAUDE.local.md").write_text("CANARY-LOCAL\n")
    (project / ".claude" / "settings.json").write_text('{"env": {"CANARY": "1"}}\n')
    return project


@pytest.fixture
def parent_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Exactly the environment a Claude Code session or plugin host would hand Ledger."""
    for key in list(os.environ):
        monkeypatch.delenv(key)
    data = tmp_path / "ledger-data"
    for key, value in {
        "PATH": os.defpath, "HOME": str(tmp_path / "home"), "LANG": "C.UTF-8",
        "LEDGER_DATA_DIR": str(data),
        "ANTHROPIC_API_KEY": "sk-ant-canary", "CLAUDE_CODE_FOO": "canary",
        "CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CODE_SSE_PORT": "4242",
        "PWD": "/somewhere/canary", "VIRTUAL_ENV": "/somewhere/canary/.venv",
        "GIT_DIR": "/somewhere/canary/.git",
    }.items():
        monkeypatch.setenv(key, value)
    return data


# --- the command ---------------------------------------------------------------------------


class TestTheCommand:
    def test_the_exact_command_environment_and_folder(
        self, parent_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, Any] = {}

        def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            seen["cmd"], seen["kwargs"] = cmd, kwargs
            return subprocess.CompletedProcess(cmd, 0, stdout=STDOUT, stderr="")

        monkeypatch.setattr(backends.subprocess, "run", run)
        backend = ClaudeCLIBackend(cache=TranscriptCache(enabled=False))
        backend.extract([text_block("x")], system=SYSTEM, json_schema=SCHEMA, model=MODEL)

        assert seen["cmd"] == [
            "claude", "-p",
            "--model", MODEL,
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--verbose",
            "--tools", "",
            "--system-prompt", SYSTEM,
            "--strict-mcp-config",
            "--no-session-persistence",
            "--setting-sources", "",
            "--json-schema", json.dumps(SCHEMA),
        ]
        assert seen["kwargs"]["env"] == {
            "PATH": os.defpath,
            "HOME": os.environ["HOME"],
            "LANG": "C.UTF-8",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        }
        assert seen["kwargs"]["cwd"] == parent_env / "cli-context"

    def test_every_variable_passed_through_has_a_recorded_reason(self) -> None:
        assert all(reason.strip() for reason in CLI_ENV_ALLOWLIST.values())
        assert not [k for k in CLI_ENV_ALLOWLIST if k.startswith("ANTHROPIC")]
        claude = sorted(k for k in CLI_ENV_ALLOWLIST if k.startswith("CLAUDE"))
        assert claude == ["CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR"]

    def test_memory_is_switched_off_even_if_the_parent_switches_it_on(self) -> None:
        env = isolated_env({"PATH": "/bin", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "0"})
        assert env == {"PATH": "/bin", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}


# --- a fake CLI, run for real ----------------------------------------------------------------


class TestNothingOfTheCallerReachesTheCLI:
    def test_the_callers_folder_and_session_variables_stay_out(
        self, parent_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = a_callers_folder(tmp_path)
        monkeypatch.chdir(project)
        script, record = fake_cli(tmp_path)
        backend = ClaudeCLIBackend(cache=TranscriptCache(enabled=False), binary=str(script),
                                   max_retries=0)
        result = backend.extract([text_block("x")], system=SYSTEM, json_schema=SCHEMA,
                                 model=MODEL)
        assert result.structured == {"total": "1"}

        (call,) = calls(record)
        assert Path(call["cwd"]).resolve() == (parent_env / "cli-context").resolve()
        assert not Path(call["cwd"]).resolve().is_relative_to(project.resolve())
        assert call["listing"] == []
        assert "canary" not in json.dumps(call["env"]).lower()
        assert set(call["env"]) <= set(CLI_ENV_ALLOWLIST) | {"CLAUDE_CODE_DISABLE_AUTO_MEMORY"}
        assert call["env"]["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
        assert "CLAUDE_CODE_FOO" not in call["env"]
        assert "ANTHROPIC_API_KEY" not in call["env"]
        i = call["argv"].index("--setting-sources")
        assert call["argv"][i + 1] == ""
        assert "CANARY" not in call["stdin"]

    def test_the_folder_is_still_empty_after_a_call(
        self, parent_env: Path, tmp_path: Path
    ) -> None:
        script, record = fake_cli(tmp_path)
        backend = ClaudeCLIBackend(cache=TranscriptCache(enabled=False), binary=str(script))
        for _ in range(2):  # the second call would be refused if the first left anything
            backend.extract([text_block("x")], system=SYSTEM, json_schema=SCHEMA, model=MODEL)
        assert len(calls(record)) == 2
        assert os.listdir(parent_env / "cli-context") == []


# --- the transcript cache --------------------------------------------------------------------


def _old_key(blocks: list[dict[str, Any]], **request: Any) -> str:
    """The cache key as Ledger 0.1.1 and earlier computed it, copied, not imported."""
    import hashlib

    payload = json.dumps({"blocks": blocks, **request}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


class TestTheCacheIsSeparated:
    REQUEST: ClassVar[dict[str, Any]] = {"system": SYSTEM, "json_schema": SCHEMA, "model": MODEL,
                                        "backend": "claude_cli"}

    def test_keys_written_before_isolation_are_unchanged(self) -> None:
        blocks = [text_block("x")]
        old = _old_key(blocks, system=SYSTEM, schema=SCHEMA, model=MODEL, backend="claude_cli")
        assert TranscriptCache.key(blocks, **self.REQUEST) == old
        assert TranscriptCache.key(blocks, **self.REQUEST, context_isolation=1) != old

    def test_an_isolated_call_misses_an_entry_recorded_without_isolation(
        self, parent_env: Path, tmp_path: Path
    ) -> None:
        cache = TranscriptCache(tmp_path / "cache")
        blocks = [text_block("x")]
        legacy_key = TranscriptCache.key(blocks, **self.REQUEST)
        cache.put(legacy_key, BackendResult(
            structured={"total": "OLD"}, text="", usage=Usage(), cost_usd=0.0, model=MODEL,
            backend="claude_cli", duration_ms=0, cached=False, sampling_control="none",
        ))
        script, record = fake_cli(tmp_path)
        backend = ClaudeCLIBackend(cache=cache, binary=str(script))

        first = backend.extract(blocks, system=SYSTEM, json_schema=SCHEMA, model=MODEL)
        assert first.structured == {"total": "1"} and not first.cached
        assert len(calls(record)) == 1
        # The old entry is kept and still reads: the superseded certificates replay from it.
        old = cache.get(legacy_key)
        assert old is not None and old.structured == {"total": "OLD"}

        again = backend.extract(blocks, system=SYSTEM, json_schema=SCHEMA, model=MODEL)
        assert again.cached and again.structured == {"total": "1"}
        assert len(calls(record)) == 1


# --- the folder the calls run in -------------------------------------------------------------


class TestTheFolder:
    def test_by_default_it_is_in_the_users_data_folder_not_the_working_folder(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(a_callers_folder(tmp_path))
        monkeypatch.delenv("LEDGER_DATA_DIR", raising=False)
        monkeypatch.delenv("CLAUDE_PLUGIN_DATA", raising=False)
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
        folder = ClaudeCLIBackend().context_dir
        assert folder == tmp_path / "xdg" / "ledger" / "cli-context"
        assert not folder.is_relative_to(Path.cwd())
        assert not folder.exists()  # building a backend creates nothing

    def test_inside_a_plugin_it_is_in_the_plugin_data_folder(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("LEDGER_DATA_DIR", raising=False)
        monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "plugin-data"))
        assert ledger_data_dir() == tmp_path / "plugin-data"

    def test_ledger_data_dir_overrides_both(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CLAUDE_PLUGIN_DATA", str(tmp_path / "plugin-data"))
        monkeypatch.setenv("LEDGER_DATA_DIR", str(tmp_path / "mine"))
        assert ledger_data_dir() == tmp_path / "mine"

    @pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
    def test_it_is_created_readable_by_the_owner_only(self, tmp_path: Path) -> None:
        old = os.umask(0o022)
        try:
            folder = prepare_context_dir(tmp_path / "data" / "cli-context")
        finally:
            os.umask(old)
        assert folder.stat().st_mode & 0o777 == 0o700
        assert (tmp_path / "data").stat().st_mode & 0o777 == 0o700

    @pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
    def test_an_existing_folder_open_to_others_is_tightened(self, tmp_path: Path) -> None:
        folder = tmp_path / "cli-context"
        folder.mkdir(mode=0o755)
        folder.chmod(0o755)
        assert prepare_context_dir(folder).stat().st_mode & 0o777 == 0o700

    def test_a_file_in_it_refuses_the_call_before_anything_runs(
        self, parent_env: Path, tmp_path: Path
    ) -> None:
        folder = parent_env / "cli-context"
        folder.mkdir(parents=True)
        (folder / "CLAUDE.md").write_text("CANARY\n")
        script, record = fake_cli(tmp_path)
        backend = ClaudeCLIBackend(cache=TranscriptCache(enabled=False), binary=str(script),
                                   max_retries=2)
        with pytest.raises(IsolationError, match="not empty"):
            backend.extract([text_block("x")], system=SYSTEM, json_schema=SCHEMA, model=MODEL)
        assert calls(record) == []
        assert issubclass(IsolationError, BackendError)  # the engine routes it to review

    @pytest.mark.skipif(os.name != "posix", reason="symbolic links")
    def test_a_symbolic_link_is_refused(self, tmp_path: Path) -> None:
        target = tmp_path / "elsewhere"
        target.mkdir()
        (tmp_path / "cli-context").symlink_to(target)
        with pytest.raises(IsolationError, match="symbolic link"):
            prepare_context_dir(tmp_path / "cli-context")


# --- certificates ------------------------------------------------------------------------------


class TestCertificatesFromBeforeIsolation:
    def test_the_binding_records_the_isolation_level(
        self, invoice_schema: DocumentSchema
    ) -> None:
        binding = extraction_binding(
            invoice_schema, backend="claude_cli", hunter_model=MODEL,
            mapper_model="claude-haiku-4-5", few_shot=None, use_mapper=True, fast_path=True,
            dpi=200, ocr=True, field_priors=None, context_isolation=CONTEXT_ISOLATION,
        )
        assert binding["context_isolation"] == CONTEXT_ISOLATION == 1
        assert binding["binding_version"] == BINDING_VERSION == 2

    def test_a_certificate_calibrated_before_isolation_is_refused_with_that_reason(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        cert = make_certificate(0.01, use_mapper=False)
        del cert.binding["context_isolation"]
        cert.binding["binding_version"] = 1  # as Ledger 0.1.1 issued it
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=cert, use_mapper=False)
        result = engine.process(invoice_pdf)
        assert not engine.calibrated
        assert not any(f.decision is Decision.AUTO_ACCEPT for f in result.fields)
        refusal = " ".join(result.warnings)
        assert "calibrated before Ledger isolated its Claude CLI calls" in refusal
        # The two keys that only say "older" are not listed as configuration differences.
        assert "different extraction configuration" not in refusal

    def test_other_differences_are_still_named_alongside(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        cert = make_certificate(0.01, use_mapper=False, hunter_model="claude-opus-5-5")
        del cert.binding["context_isolation"]
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=cert, use_mapper=False)
        refusal = " ".join(engine.process(invoice_pdf).warnings)
        assert "calibrated before Ledger isolated" in refusal
        assert "hunter_model: calibrated 'claude-opus-5-5'" in refusal

    def test_both_shipped_backends_declare_their_isolation(self) -> None:
        from ledger.backends_sdk import AnthropicSDKBackend

        assert ClaudeCLIBackend.context_isolation == CONTEXT_ISOLATION
        assert AnthropicSDKBackend.context_isolation == CONTEXT_ISOLATION

    def test_a_backend_that_declares_no_isolation_binds_zero_and_is_refused(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """Its certificate must not claim an isolation its calls never had, and an isolated
        certificate must not be applied to its calls."""

        class Undeclared(FakeBackend):
            context_isolation = 0

        backend = Undeclared([perfect_extraction])
        engine = LedgerEngine(invoice_schema, backend,
                              certificate=make_certificate(0.01, use_mapper=False),
                              use_mapper=False)
        assert engine.configuration["context_isolation"] == 0
        assert not engine.calibrated
        assert "context_isolation: calibrated 1, running 0" in " ".join(
            engine.process(invoice_pdf).warnings)

    @pytest.mark.parametrize(("name", "schema_file"), [
        ("invoice.v1.json", "invoice.json"),
        ("cord_receipt.v2.json", "cord_receipt.json"),
        ("native/invoice.v1.json", "invoice.json"),
    ])
    def test_the_published_certificates_were_calibrated_with_isolation(
        self, name: str, schema_file: str
    ) -> None:
        """Recalibrated in P2 stage 1 (2026-12-16): each binds the isolation its calls had, and
        the shipped schema under the default CLI configuration matches it key for key."""
        from ledger.binding import binding_differences
        from ledger.schema import load_schema

        cert = CalibrationCertificate.load(REPO / "certs" / name)
        assert cert.binding is not None
        assert cert.binding["context_isolation"] == CONTEXT_ISOLATION
        assert cert.binding["binding_version"] == BINDING_VERSION
        running = extraction_binding(
            load_schema(REPO / "configs" / schema_file), backend="claude_cli",
            hunter_model=MODEL, mapper_model="claude-haiku-4-5", few_shot=None,
            use_mapper=True, fast_path=True, dpi=200, ocr=True, field_priors=None,
            context_isolation=CONTEXT_ISOLATION,
        )
        assert binding_differences(cert.binding, running) == []
