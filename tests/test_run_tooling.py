"""What a calibration run does when a call gets no answer, and where its certificates go.

Stage 1 of the P2 plan (docs/preregistration/P2-native-invoices.md) runs on a subscription
with a 5-hour usage limit. Before this, a refused call became a failed reading with no
values, and the benchmark scored it: a limit hit mid-calibration would have entered the
certificate as wrong fields. These tests pin the replacement: a non-answer stops the run,
nothing is reported or published, and the next run resumes from the transcript cache. They
also pin the native certificate set: a document is read under it only when the engine's own
evidence check finds nothing it did not see, and publishing never crosses folders.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import INVOICE_LINES, TRUTH, FakeBackend
from tests.test_bench_report import certificate, report
from tests.test_cli_isolation import MODEL, SCHEMA, STDOUT, SYSTEM
from tests.test_engine import make_certificate

from ledger.api import SchemaRegistry
from ledger.backends import (
    BackendError,
    ClaudeCLIBackend,
    TranscriptCache,
    UsageLimitError,
    text_block,
)
from ledger.bench import BenchRunner, BenchStopped
from ledger.cli import EXIT_STOPPED, _publish_certificates, main
from ledger.confidence import ConfidenceModel
from ledger.corpus import Corpus, Document
from ledger.engine import LedgerEngine, evidence_gap, native_only
from ledger.extract import Strategy, extract
from ledger.ingest import IngestResult, PageEvidence
from ledger.schema import DocumentSchema

REPO = Path(__file__).resolve().parents[1]
# The wording Claude Code 2.1.347 printed when the subscription's limit refused a call
# (2026-12-15): return code 1, `is_error` true, no input tokens.
LIMIT = "You've hit your 5-hour limit · resets 9:20pm (Asia/Karachi)"
NO_TOKENS = {"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 0,
             "cache_read_input_tokens": 0}
LIMIT_EVENT = json.dumps({"type": "result", "subtype": "success", "is_error": True,
                          "result": LIMIT, "usage": NO_TOKENS}) + "\n"
LIMIT_AS_ANSWER = "".join(json.dumps(e) + "\n" for e in [
    {"type": "assistant",
     "message": {"model": MODEL, "content": [{"type": "text", "text": LIMIT}]}},
    {"type": "result", "subtype": "success", "is_error": False, "result": LIMIT,
     "usage": NO_TOKENS},
])
OTHER_ERROR_EVENT = json.dumps({"type": "result", "subtype": "success", "is_error": True,
                                "result": "API Error: overloaded", "usage": NO_TOKENS}) + "\n"
FAILURES = {  # stdout, stderr, return code
    "limit": (LIMIT_EVENT, "", 1),
    "limit_rc0": (LIMIT_EVENT, "", 0),
    "other_error": (OTHER_ERROR_EVENT, "", 1),
    "limit_stderr": ("", LIMIT + "\n", 1),
    "limit_as_answer": (LIMIT_AS_ANSWER, "", 0),
}


def scripted_cli(folder: Path, *, answers: int, then: str = "limit") -> tuple[Path, Path]:
    """A stand-in `claude` that answers its first `answers` calls like the real CLI, then
    fails as `then` names. Each call adds one line to the record. Rewriting it in place
    changes what later calls get; the record carries over."""
    record = folder / "cli-calls.txt"
    script = folder / "bin" / "claude"
    script.parent.mkdir(parents=True, exist_ok=True)
    out, err, rc = FAILURES[then]
    script.write_text(
        f"#!{sys.executable} -I\n"
        "import sys\n"
        "sys.stdin.read()\n"
        f"record = {str(record)!r}\n"
        "try:\n"
        "    with open(record, encoding='utf-8') as f:\n"
        "        n = len(f.read().splitlines())\n"
        "except FileNotFoundError:\n"
        "    n = 0\n"
        "with open(record, 'a', encoding='utf-8') as f:\n"
        "    f.write('call\\n')\n"
        f"if n < {answers}:\n"
        f"    sys.stdout.write({STDOUT!r})\n"
        "    sys.exit(0)\n"
        f"sys.stdout.write({out!r})\n"
        f"sys.stderr.write({err!r})\n"
        f"sys.exit({rc})\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script, record


def n_calls(record: Path) -> int:
    return len(record.read_text(encoding="utf-8").splitlines()) if record.exists() else 0


def cli_backend(tmp_path: Path, script: Path) -> ClaudeCLIBackend:
    return ClaudeCLIBackend(cache=TranscriptCache(tmp_path / "cache"), binary=str(script),
                            context_dir=tmp_path / "ctx")


def call(backend: ClaudeCLIBackend, text: str = "doc") -> Any:
    return backend.extract([text_block(text)], system=SYSTEM, json_schema=SCHEMA, model=MODEL)


@pytest.fixture
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ledger.backends.time.sleep", lambda _s: None)


# --- the CLI backend -------------------------------------------------------------------------


class TestTheUsageLimit:
    def test_a_refusal_is_raised_once_and_never_cached(self, tmp_path: Path) -> None:
        script, record = scripted_cli(tmp_path, answers=0)
        backend = cli_backend(tmp_path, script)
        with pytest.raises(UsageLimitError, match="5-hour limit"):
            call(backend)
        assert n_calls(record) == 1  # not retried
        assert backend.cache.stats()["entries"] == 0

    def test_after_one_refusal_no_further_call_starts_the_cli(self, tmp_path: Path) -> None:
        script, record = scripted_cli(tmp_path, answers=0)
        backend = cli_backend(tmp_path, script)
        with pytest.raises(UsageLimitError):
            call(backend, "first")
        with pytest.raises(UsageLimitError, match="not called"):
            call(backend, "second")
        assert n_calls(record) == 1

    def test_an_answered_call_still_replays_from_the_cache(self, tmp_path: Path) -> None:
        script, record = scripted_cli(tmp_path, answers=1)
        backend = cli_backend(tmp_path, script)
        assert call(backend, "answered").structured == {"total": "1"}
        with pytest.raises(UsageLimitError):
            call(backend, "refused")
        replay = call(backend, "answered")
        assert replay.cached is True and replay.structured == {"total": "1"}
        assert n_calls(record) == 2

    def test_a_refusal_flagged_as_an_error_with_a_zero_exit_is_still_the_limit(
        self, tmp_path: Path
    ) -> None:
        """With the error flag set, the text is the CLI's error, not a reading: the flag and
        the message are enough, whatever the return code. Nothing retries it."""
        script, record = scripted_cli(tmp_path, answers=0, then="limit_rc0")
        backend = cli_backend(tmp_path, script)
        with pytest.raises(UsageLimitError):
            call(backend)
        assert n_calls(record) == 1
        assert backend.limit_reached is not None

    def test_another_error_is_an_ordinary_non_answer(
        self, tmp_path: Path, no_backoff: None
    ) -> None:
        """The match needs the message. Any other error is still a non-answer: retried,
        then raised, and the run stops on it."""
        script, record = scripted_cli(tmp_path, answers=0, then="other_error")
        backend = cli_backend(tmp_path, script)
        with pytest.raises(BackendError) as caught:
            call(backend)
        assert not isinstance(caught.value, UsageLimitError)
        assert n_calls(record) == 3
        assert backend.limit_reached is None

    def test_a_refusal_on_stderr_with_no_events(self, tmp_path: Path) -> None:
        script, record = scripted_cli(tmp_path, answers=0, then="limit_stderr")
        with pytest.raises(UsageLimitError):
            call(cli_backend(tmp_path, script))
        assert n_calls(record) == 1

    def test_a_refusal_returned_as_an_answer_is_not_a_reading(
        self, tmp_path: Path, no_backoff: None
    ) -> None:
        script, _ = scripted_cli(tmp_path, answers=0, then="limit_as_answer")
        backend = cli_backend(tmp_path, script)
        with pytest.raises(BackendError, match="usage-limit message as its answer"):
            call(backend)
        assert backend.cache.stats()["entries"] == 0


# --- extraction --------------------------------------------------------------------------


class _Raising(FakeBackend):
    def __init__(self, exc: Exception, *, after: int = 0) -> None:
        super().__init__([dict(TRUTH)])
        self.exc = exc
        self.after = after
        self.refused = 0

    def extract(self, blocks: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        if len(self.calls) >= self.after:
            self.refused += 1
            raise self.exc
        return super().extract(blocks, **kwargs)


def test_extract_returns_a_failed_reading_unless_told_to_raise(
    invoice_schema: DocumentSchema, invoice_pdf: Path
) -> None:
    from ledger.ingest import Ingestor

    with Ingestor() as ing:
        ingested = ing.ingest(invoice_pdf)
        backend = _Raising(BackendError("claude CLI timed out after 300s"))
        reading = extract(ingested, invoice_schema, backend, strategy=Strategy.HUNTER)
        assert reading.failed and reading.values == {}
        with pytest.raises(BackendError, match="timed out"):
            extract(ingested, invoice_schema, backend, strategy=Strategy.HUNTER,
                    raise_backend_errors=True)


# --- the benchmark -----------------------------------------------------------------------


def invoices(folder: Path, n: int) -> list[Document]:
    """`n` native-text invoices with distinct bytes, so the content-hash split spreads them."""
    from reportlab.pdfgen import canvas

    folder.mkdir(parents=True, exist_ok=True)
    docs = []
    for i in range(n):
        path = folder / f"inv{i:03d}.pdf"
        c = canvas.Canvas(str(path), pagesize=(595, 400), invariant=1)
        c.setFont("Helvetica", 12)
        for j, line in enumerate([*INVOICE_LINES, f"Reference {i:04d}"]):
            c.drawString(40, 360 - j * 40, line)
        c.save()
        docs.append(Document.from_path(path, TRUTH, doc_id=f"d{i:03d}"))
    return docs


def runner(schema: DocumentSchema, backend: Any, corpus: Corpus | None = None,
           **kwargs: Any) -> BenchRunner:
    settings: dict[str, Any] = {"fast_path": False, "progress": False, "concurrency": 1}
    settings.update(kwargs)
    return BenchRunner(corpus, schema, backend, **settings)  # type: ignore[arg-type]


class TestARunStopsOnANonAnswer:
    def test_a_refusal_stops_the_split_and_no_later_document_is_read(
        self, tmp_path: Path, invoice_schema: DocumentSchema
    ) -> None:
        docs = invoices(tmp_path / "docs", 6)
        backend = _Raising(UsageLimitError("the account's usage limit refused the call"),
                           after=3)
        with pytest.raises(BenchStopped) as caught:
            runner(invoice_schema, backend)._run_split(
                docs, certificate=None, confidence_model=None, label="cal-fit")
        assert caught.value.usage_limit
        assert caught.value.doc_id == "d001"  # its second call was the refused one
        assert len(backend.calls) == 3 and backend.refused == 1

    @pytest.mark.parametrize("exc", [
        BackendError("claude CLI timed out after 300s"),
        BackendError("no events from claude CLI (rc=1): Invalid API key"),
        BackendError("claude CLI reported an error: overloaded"),
    ])
    def test_every_backend_non_answer_stops_the_split(
        self, tmp_path: Path, invoice_schema: DocumentSchema, exc: Exception
    ) -> None:
        docs = invoices(tmp_path / "docs", 3)
        with pytest.raises(BenchStopped) as caught:
            runner(invoice_schema, _Raising(exc, after=1))._run_split(
                docs, certificate=None, confidence_model=None, label="cal-fit")
        assert not caught.value.usage_limit
        assert caught.value.cause is exc

    def test_an_unreadable_document_stops_the_split_instead_of_being_dropped(
        self, tmp_path: Path, invoice_schema: DocumentSchema
    ) -> None:
        docs = invoices(tmp_path / "docs", 3)
        docs[1].path.unlink()
        with pytest.raises(BenchStopped) as caught:
            runner(invoice_schema, FakeBackend([dict(TRUTH)]))._run_split(
                docs, certificate=None, confidence_model=None, label="cal-fit")
        assert caught.value.doc_id == "d001"

    def test_concurrent_workers_start_no_document_after_the_stop(
        self, tmp_path: Path, invoice_schema: DocumentSchema
    ) -> None:
        docs = invoices(tmp_path / "docs", 24)
        backend = _Raising(UsageLimitError("limit"), after=2)
        with pytest.raises(BenchStopped):
            runner(invoice_schema, backend, concurrency=4)._run_split(
                docs, certificate=None, confidence_model=None, label="cal-fit")
        # At most the documents already being read when the stop came make further calls.
        assert len(backend.calls) + backend.refused <= 2 + 2 * 4
        assert len(backend.calls) + backend.refused < 2 * len(docs)

    def test_an_answer_that_does_not_parse_is_still_scored(
        self, tmp_path: Path, invoice_schema: DocumentSchema
    ) -> None:
        """An answer arrived, and reading it failed: that is the extractor's own behaviour
        on the document, so it is scored, unlike a call that got no answer at all."""
        docs = invoices(tmp_path / "docs", 3)
        run = runner(invoice_schema, FakeBackend([None]))._run_split(
            docs, certificate=None, confidence_model=None, label="cal-fit")
        assert run.outcomes and not any(o.correct for o in run.outcomes if o.gold_present)

    def test_a_split_counts_cached_and_live_calls(
        self, tmp_path: Path, invoice_schema: DocumentSchema
    ) -> None:
        docs = invoices(tmp_path / "docs", 3)
        run = runner(invoice_schema, FakeBackend([dict(TRUTH)]))._run_split(
            docs, certificate=None, confidence_model=None, label="cal-fit")
        assert (run.cached_calls, run.live_calls) == (0, 6)


class TestCalibrateOnly:
    def test_it_reads_the_calibration_split_and_nothing_else(
        self, tmp_path: Path, invoice_schema: DocumentSchema
    ) -> None:
        corpus = Corpus(name="t", documents=invoices(tmp_path / "docs", 30))
        n_cal = len(corpus.split("cal"))
        assert n_cal >= 2
        backend = FakeBackend([dict(TRUTH)])
        rep = runner(invoice_schema, backend, corpus, use_mapper=False).calibrate(
            out_dir=tmp_path / "reports")
        assert len(backend.calls) == n_cal  # one call per calibration document, no test one
        assert rep.calibration_only and rep.split == "cal" and rep.n_documents == n_cal
        assert rep.kill_criteria == {}
        saved = json.loads((tmp_path / "reports" / f"{rep.run_id}.json").read_text())
        assert saved["calibration_only"] is True
        assert "field_exact_match" not in saved["metrics"]
        assert saved["run_record"]["calls"] == {
            "cal-fit": {"cached": 0, "live": len(corpus.calibration_halves()[0])},
            "cal-thresh": {"cached": 0, "live": len(corpus.calibration_halves()[1])},
        }
        assert saved["run_record"]["calibration_evidence_mix"] == {"native": n_cal}
        md = (tmp_path / "reports" / f"{rep.run_id}.md").read_text()
        assert "Calibration report" in md and "Extraction accuracy" not in md

    def test_it_decides_exactly_as_the_full_run_does(
        self, tmp_path: Path, invoice_schema: DocumentSchema
    ) -> None:
        corpus = Corpus(name="t", documents=invoices(tmp_path / "docs", 30))
        only = runner(invoice_schema, FakeBackend([dict(TRUTH)]), corpus,
                      use_mapper=False).calibrate(out_dir=tmp_path / "a")
        full = runner(invoice_schema, FakeBackend([dict(TRUTH)]), corpus,
                      use_mapper=False).run(out_dir=tmp_path / "b")
        assert (only.certificate is None) == (full.certificate is None)
        assert [(g.gate, g.detail) for g in only.gate_failures] == [
            (g.gate, g.detail) for g in full.gate_failures]
        assert only.calibration_outcomes == full.calibration_outcomes


# --- the command, end to end -------------------------------------------------------------


def snapshot(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def test_a_refusal_mid_calibration_publishes_nothing_and_the_rerun_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stage-1 failure mode, through `ledger bench`: the limit refuses a call partway
    through calibration. Nothing is written, no certificate moves in either folder, the
    answered calls stay cached, and the next run replays them and makes the rest live."""
    corpus = Corpus(name="native-test", documents=invoices(tmp_path / "corpus", 40))
    manifest = tmp_path / "corpus" / "manifest.json"
    corpus.write_manifest(manifest)
    n_cal = len(corpus.split("cal"))
    assert n_cal >= 3

    certs = tmp_path / "certs"
    (certs / "native").mkdir(parents=True)
    (certs / "invoice.v1.json").write_text("the default set's certificate\n")
    (certs / "invoice.v1.model.json").write_text("its model\n")
    (certs / "native" / "invoice.v1.json").write_text("an older native certificate\n")
    before = snapshot(certs)

    script, record = scripted_cli(tmp_path / "fake", answers=3)
    monkeypatch.setenv("PATH", f"{script.parent}{os.pathsep}{os.environ['PATH']}")
    cache, reports = tmp_path / "cache", tmp_path / "reports"
    argv = ["bench", "--corpus", str(manifest), "--schema", str(REPO / "configs/invoice.json"),
            "--allow-tier1", "--concurrency", "1", "--calibrate-only",
            "--publish-certs", str(certs / "native"), "--out", str(reports),
            "--cache", str(cache)]

    assert main(argv) == EXIT_STOPPED
    assert snapshot(certs) == before
    assert not reports.exists() or not any(reports.iterdir())
    assert n_calls(record) == 4  # three answered, one refused, then no call at all
    answered = {k: v for k, v in snapshot(cache).items() if k.endswith(".json")}
    assert len(answered) == 3

    scripted_cli(tmp_path / "fake", answers=10**6)  # the limit has reset
    assert main(argv) == 0
    after = snapshot(certs)
    assert after["invoice.v1.json"] == before["invoice.v1.json"]  # the default set is untouched
    assert after["invoice.v1.model.json"] == before["invoice.v1.model.json"]
    assert {k: v for k, v in snapshot(cache).items() if k in answered} == answered
    (saved,) = [json.loads(p.read_text()) for p in reports.glob("*.json")]
    calls = saved["run_record"]["calls"]
    assert sum(c["cached"] for c in calls.values()) == 3
    assert sum(c["live"] for c in calls.values()) == 2 * n_cal - 3


# --- publishing --------------------------------------------------------------------------


def published(**overrides: Any) -> Any:
    model = ConfidenceModel()
    cert = certificate()
    cert.confidence_model_hash = model.weights_hash()
    base: dict[str, Any] = {"certificate": cert, "confidence_model": model,
                            "calibration_scores": [0.9] * 40}
    base.update(overrides)
    return report(**base)


NATIVE = {"run_record": {"calibration_evidence_mix": {"native": 74}}}
OCR = {"run_record": {"calibration_evidence_mix": {"ocr": 62}}}


class TestPublishingStaysInItsFolder:
    def test_a_native_calibration_cannot_publish_into_the_default_set(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(SystemExit, match="belong in"):
            _publish_certificates(published(**NATIVE), tmp_path / "certs")
        assert not (tmp_path / "certs").exists()
        assert _publish_certificates(published(**NATIVE), tmp_path / "certs" / "native")

    def test_an_ocr_calibration_cannot_publish_into_the_native_set(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(SystemExit, match="native certificate set"):
            _publish_certificates(published(**OCR), tmp_path / "certs" / "native")
        assert not (tmp_path / "certs" / "native").exists()

    def test_a_mixed_calibration_cannot_publish_into_the_native_set(
        self, tmp_path: Path
    ) -> None:
        mixed = {"run_record": {"calibration_evidence_mix": {"native": 60, "ocr": 2}}}
        with pytest.raises(SystemExit):
            _publish_certificates(published(**mixed), tmp_path / "native")

    @pytest.mark.parametrize(("refused", "folder", "other"), [
        (NATIVE, "certs/native", "certs"),
        (OCR, "certs", "certs/native"),
    ])
    def test_a_refusal_withdraws_from_its_own_folder_only(
        self, tmp_path: Path, refused: dict[str, Any], folder: str, other: str
    ) -> None:
        mine, theirs = tmp_path / folder, tmp_path / other
        _publish_certificates(published(**refused), mine)
        theirs.mkdir(parents=True, exist_ok=True)
        for name in ("s.json", "s.model.json", "s.scores.json", "s.line_items.json"):
            (theirs / name).write_text(f"{other} {name}\n")
        kept = {p.name: p.read_bytes() for p in theirs.iterdir() if p.is_file()}

        _publish_certificates(
            published(certificate=None, confidence_model=None, **refused), mine)
        assert not any(p.name.startswith("s.") for p in mine.iterdir() if p.is_file())
        assert {p.name: p.read_bytes() for p in theirs.iterdir() if p.is_file()} == kept


# --- choosing the certificate set -------------------------------------------------------


@pytest.fixture
def config_dir(tmp_path: Path, invoice_schema: DocumentSchema) -> Path:
    d = tmp_path / "configs"
    d.mkdir()
    (d / "invoice.json").write_text(invoice_schema.model_dump_json(), encoding="utf-8")
    return d


def write_set(folder: Path, mix: dict[str, int], threshold: float = 0.5) -> Any:
    folder.mkdir(parents=True, exist_ok=True)
    model = ConfidenceModel()
    cert = make_certificate(threshold, model=model)
    cert.evidence_mix = dict(mix)
    cert.save(folder / f"{cert.schema_id}.json")
    model.save(folder / f"{cert.schema_id}.model.json")
    return cert


def document(*layers: str) -> IngestResult:
    pages = [PageEvidence(page_number=i + 1, text_layer=layer)  # type: ignore[arg-type]
             for i, layer in enumerate(layers)]
    return IngestResult(doc_hash="h", path=Path("x.pdf"), pages=pages, kind="pdf")


def refuses(schema: DocumentSchema, cert: Any, doc: IngestResult) -> bool:
    """The engine's own evidence check, for this certificate and document."""
    engine = LedgerEngine(schema, FakeBackend([dict(TRUTH)]), certificate=cert,
                          confidence_model=ConfidenceModel())
    assert engine.certificate is not None  # admitted; only the evidence is in question
    return not engine._evidence_supported(doc)[0]


class TestChoosingTheCertificateSet:
    def test_the_native_set_rule(self) -> None:
        assert native_only({"native": 74})
        assert native_only({"native": 74, "ocr": 0})
        assert not native_only({"native": 74, "ocr": 1})
        assert not native_only({"ocr": 30})
        assert not native_only({})

    def test_a_native_document_is_read_under_the_native_set(
        self, tmp_path: Path, config_dir: Path, invoice_schema: DocumentSchema
    ) -> None:
        write_set(tmp_path / "certs", {"ocr": 30})
        native = write_set(tmp_path / "certs" / "native", {"native": 74})
        registry = SchemaRegistry(config_dir, tmp_path / "certs")
        doc = document("native", "native")
        chosen = registry.certificate_set("invoice.v1", doc)
        assert chosen is registry.native
        assert chosen.certificates["invoice.v1"].certificate_id == native.certificate_id
        assert not refuses(invoice_schema, chosen.certificates["invoice.v1"], doc)
        assert registry.describe()[0]["native_certificate"]["id"] == native.certificate_id

    def test_a_mixed_document_falls_to_refusal_under_either_certificate(
        self, tmp_path: Path, config_dir: Path, invoice_schema: DocumentSchema
    ) -> None:
        default = write_set(tmp_path / "certs", {"ocr": 30})
        native = write_set(tmp_path / "certs" / "native", {"native": 74})
        registry = SchemaRegistry(config_dir, tmp_path / "certs")
        doc = document("native", "ocr")
        assert registry.certificate_set("invoice.v1", doc) is registry.default
        assert refuses(invoice_schema, default, doc)
        assert refuses(invoice_schema, native, doc)
        assert evidence_gap(native.evidence_mix, doc) == {"ocr"}

    @pytest.mark.parametrize("native_folder", ["empty", "absent"])
    def test_a_native_document_with_no_native_certificate_is_refused(
        self, tmp_path: Path, config_dir: Path, invoice_schema: DocumentSchema,
        native_folder: str
    ) -> None:
        default = write_set(tmp_path / "certs", {"ocr": 30})
        if native_folder == "empty":
            (tmp_path / "certs" / "native").mkdir()
        registry = SchemaRegistry(config_dir, tmp_path / "certs")
        doc = document("native")
        assert registry.certificate_set("invoice.v1", doc) is registry.default
        assert refuses(invoice_schema, default, doc)

    def test_a_certificate_in_the_native_set_must_have_seen_native_pages_only(
        self, tmp_path: Path, config_dir: Path
    ) -> None:
        write_set(tmp_path / "certs" / "native", {"native": 60, "ocr": 2})
        registry = SchemaRegistry(config_dir, tmp_path / "certs")
        assert registry.native.certificates == {}
        assert registry.certificate_set("invoice.v1", document("native")) is registry.default
