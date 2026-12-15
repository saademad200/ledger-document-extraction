"""A certificate is valid only for the exact configuration it names.

Each test here is a way the engine used to apply a certificate to scores it says nothing
about, and each one must now fail CLOSED: every field to review, with the reason on the
output. The control in each class shows the same document auto-accepting under the matching
configuration, so a refusal is the configuration's doing and not a broken fixture.

The measured defect these close (WP1, 2026-12-15): a cached `claude-sonnet-5` transcript
relabelled as `claude-sonnet-5-5`, `claude-opus-5-5` or `no-such-model` auto-accepted 21 of
35 fields under the sonnet-5 certificate, with no refusal.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, ClassVar

import pytest
from tests.conftest import FakeBackend
from tests.test_engine import make_certificate

from ledger import extract as extract_module
from ledger.backends import BackendResult, TranscriptCache, Usage, _reported_model
from ledger.bench import BenchRunner, SplitRun, _served_models_flags
from ledger.binding import binding_differences, extraction_binding
from ledger.corpus import Document
from ledger.engine import Decision, DocumentResult, LedgerEngine
from ledger.schema import DocumentSchema


def _accepted(result: DocumentResult) -> int:
    return sum(f.decision is Decision.AUTO_ACCEPT for f in result.fields)


def _run(
    schema: DocumentSchema, pdf: Path, payload: dict[str, Any], cert: Any, **engine: Any
) -> tuple[LedgerEngine, DocumentResult]:
    reported = engine.pop("reported_model", None)
    backend = FakeBackend([payload], reported_model=reported)
    e = LedgerEngine(schema, backend, certificate=cert, use_mapper=False, **engine)
    return e, e.process(pdf)


# --- requested configuration: refused at admission ----------------------------------------


class TestTheRequestedModelIsBound:
    def test_control_the_matching_model_auto_accepts(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        engine, result = _run(invoice_schema, invoice_pdf, perfect_extraction,
                              make_certificate(0.01, use_mapper=False))
        assert engine.calibrated
        assert _accepted(result) > 0

    @pytest.mark.parametrize(
        "model", ["claude-sonnet-5-5", "claude-opus-5-5", "no-such-model"]
    )
    def test_any_other_hunter_model_auto_accepts_nothing(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict,
        model: str,
    ) -> None:
        """The WP1 relabel, through the front door: the same sonnet-5 certificate, another
        hunter model. It used to auto-accept 21 of 35 fields."""
        engine, result = _run(invoice_schema, invoice_pdf, perfect_extraction,
                              make_certificate(0.01, use_mapper=False), hunter_model=model)
        assert not engine.calibrated
        assert _accepted(result) == 0
        refusal = next(w for w in result.warnings if "CERTIFICATE REFUSED" in w)
        assert f"hunter_model: calibrated 'claude-sonnet-5', running '{model}'" in refusal
        assert "voids it until it is recalibrated" in refusal

    def test_a_different_mapper_model_is_refused(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        cert = make_certificate(0.01)  # calibrated with the haiku-4-5 mapper
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=cert, mapper_model="claude-sonnet-5",
                              fast_path=False)
        result = engine.process(invoice_pdf)
        assert not engine.calibrated
        assert _accepted(result) == 0
        assert any("mapper_model: calibrated 'claude-haiku-4-5', running 'claude-sonnet-5'"
                   in w for w in result.warnings)

    def test_the_mapper_model_is_irrelevant_when_the_mapper_never_runs(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """Settings with no effect bind to None, so they cannot void a certificate."""
        engine, _ = _run(invoice_schema, invoice_pdf, perfect_extraction,
                         make_certificate(0.01, use_mapper=False),
                         mapper_model="anything-at-all", fast_path=False)
        assert engine.calibrated

    def test_another_backend_is_refused(self, invoice_schema: DocumentSchema) -> None:
        cert = make_certificate(0.01, backend="claude_cli")
        engine = LedgerEngine(invoice_schema, FakeBackend([{}]), certificate=cert)
        assert not engine.calibrated
        assert "backend: calibrated 'claude_cli', running 'fake'" in engine.certificate_warnings[0]


class TestPromptsAreBound:
    def test_a_changed_system_prompt_voids_the_certificate(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cert = make_certificate(0.01, use_mapper=False)  # bound to the shipped prompt
        monkeypatch.setattr(extract_module, "HUNTER_SYSTEM",
                            extract_module.HUNTER_SYSTEM + "\nBe generous.")
        engine, result = _run(invoice_schema, invoice_pdf, perfect_extraction, cert)
        assert not engine.calibrated
        assert _accepted(result) == 0
        assert any("prompt_hash: calibrated" in w for w in result.warnings)

    def test_the_hash_covers_what_is_actually_sent(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The patched prompt is the one the backend receives: the hash and the call read
        the same source, so neither can drift from the other."""
        monkeypatch.setattr(extract_module, "HUNTER_SYSTEM", "a different prompt")
        backend = FakeBackend([perfect_extraction])
        LedgerEngine(invoice_schema, backend, use_mapper=False).process(invoice_pdf)
        assert backend.calls[0]["system"] == "a different prompt"

    def test_a_changed_page_cap_voids_the_certificate(
        self, invoice_schema: DocumentSchema, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cert = make_certificate(0.01)
        monkeypatch.setattr(extract_module, "MAX_PAGES_SENT", 5)
        engine = LedgerEngine(invoice_schema, FakeBackend([{}]), certificate=cert)
        assert not engine.calibrated

    def test_worked_examples_are_bound_by_content_not_just_count(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, tmp_path: Path
    ) -> None:
        from dataclasses import replace

        base = Document.from_path(invoice_pdf, doc_id="a")
        a = replace(base, split="train", gold={"invoice_number": "A-1"})
        b = replace(base, doc_id="b", split="train", gold={"invoice_number": "B-2"})
        cert = make_certificate(0.01, few_shot=[a])
        assert LedgerEngine(invoice_schema, FakeBackend([{}]), certificate=cert,
                            few_shot=[a]).calibrated
        other = LedgerEngine(invoice_schema, FakeBackend([{}]), certificate=cert,
                             few_shot=[b])
        assert not other.calibrated
        assert "prompt_hash" in other.certificate_warnings[0]


class TestSwitchesAreBound:
    @pytest.mark.parametrize(
        ("switch", "value"),
        [
            ("use_mapper", False),
            ("fast_path", False),
            ("dpi", 300),
            ("ocr", False),
            ("field_priors", {"invoice_number": 0.9}),
        ],
    )
    def test_each_switch_that_moves_a_score_voids_the_certificate(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict,
        switch: str, value: Any,
    ) -> None:
        cert = make_certificate(0.01)  # the engine defaults
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=cert, **{switch: value})
        result = engine.process(invoice_pdf)
        assert not engine.calibrated
        assert _accepted(result) == 0
        assert any("CERTIFICATE REFUSED" in w for w in result.warnings)

    def test_binding_differences_names_every_differing_key(self) -> None:
        diffs = binding_differences({"a": 1, "b": 2}, {"a": 1, "b": 3, "c": 4})
        assert diffs == ["b: calibrated 2, running 3", "c: calibrated None, running 4"]


class TestLegacyCertificates:
    def test_an_unbound_certificate_is_refused_with_re_issue_needed(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        cert = make_certificate(0.01, use_mapper=False)
        cert.binding = {}  # as every certificate issued before 0.1.1
        engine, result = _run(invoice_schema, invoice_pdf, perfect_extraction, cert)
        assert not engine.calibrated
        assert _accepted(result) == 0
        assert any("Re-issue needed" in w for w in result.warnings)
        assert any("UNCALIBRATED" in w for w in result.warnings)

    def test_a_published_pre_binding_file_still_loads_and_is_refused(
        self, invoice_schema: DocumentSchema, tmp_path: Path
    ) -> None:
        """Old files have no `binding` key at all: they must load (so the refusal can say
        why) rather than crash, and must then be refused."""
        from ledger.calibrate import CalibrationCertificate

        cert = make_certificate(0.01)
        data = cert.as_dict()
        del data["binding"], data["reported_models"]
        path = tmp_path / "old.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        loaded = CalibrationCertificate.load(path)
        assert loaded.binding == {}
        engine = LedgerEngine(invoice_schema, FakeBackend([{}]), certificate=loaded)
        assert not engine.calibrated

    def test_a_superseded_published_certificate_keeps_its_printed_id(self) -> None:
        """The refusal must cite the id in the file and in the reports that quote it."""
        from ledger.calibrate import CalibrationCertificate

        root = Path(__file__).resolve().parents[1] / "certs" / "superseded"
        superseded = sorted(root.glob("*[0-9a-f].json"))
        assert len(superseded) >= 2
        for path in superseded:
            printed = json.loads(path.read_text(encoding="utf-8"))["certificate_id"]
            assert CalibrationCertificate.load(path).certificate_id == printed, path.name


# --- served model: checked per document ---------------------------------------------------


class TestTheServedModelIsChecked:
    """Admission compares REQUESTED ids. These compare what the backend REPORTS served the
    call, because a request is not evidence of which model answered."""

    PINNED: ClassVar[dict[str, list[str]]] = {"hunter": ["claude-sonnet-5"]}

    def _cert(self) -> Any:
        return make_certificate(0.01, use_mapper=False, reported_models=self.PINNED)

    def test_control_the_pinned_model_auto_accepts(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        _, result = _run(invoice_schema, invoice_pdf, perfect_extraction, self._cert(),
                         reported_model="claude-sonnet-5")
        assert _accepted(result) > 0
        assert not any("OUT OF CERTIFICATE" in w for w in result.warnings)

    def test_a_relabelled_transcript_auto_accepts_nothing(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """Requested as sonnet-5 -- so admission passes -- but served by another model."""
        engine, result = _run(invoice_schema, invoice_pdf, perfect_extraction, self._cert(),
                              reported_model="claude-opus-5-5")
        assert engine.calibrated  # the request matched; the evidence did not
        assert _accepted(result) == 0
        assert all(
            any("not the one the certificate was calibrated on" in r for r in f.reasons)
            for f in result.fields if f.decision is Decision.REVIEW
        )
        assert any("OUT OF CERTIFICATE" in w and "served by claude-opus-5-5" in w
                   for w in result.warnings)

    def test_an_alias_resolving_to_a_new_snapshot_auto_accepts_nothing(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        _, result = _run(invoice_schema, invoice_pdf, perfect_extraction, self._cert(),
                         reported_model="claude-sonnet-5-20270301")
        assert _accepted(result) == 0

    def test_a_call_that_reports_no_model_auto_accepts_nothing(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """Absence of evidence is not evidence of the right model."""
        _, result = _run(invoice_schema, invoice_pdf, perfect_extraction, self._cert(),
                         reported_model=None)
        assert _accepted(result) == 0
        assert any("did not report which model" in w for w in result.warnings)

    def test_a_mapper_served_by_another_model_auto_accepts_nothing(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        cert = make_certificate(0.01, fast_path=False, reported_models={
            "hunter": ["claude-sonnet-5"], "mapper": ["claude-haiku-4-5"]})

        def served(requested: str) -> str:
            return "claude-sonnet-5" if requested == "claude-sonnet-5" else "claude-haiku-9"

        engine = LedgerEngine(invoice_schema,
                              FakeBackend([perfect_extraction], reported_model=served),
                              certificate=cert, fast_path=False)
        result = engine.process(invoice_pdf)
        assert result.models["mapper"]["reported"] == "claude-haiku-9"
        assert _accepted(result) == 0
        assert any("mapper call was served by claude-haiku-9" in w for w in result.warnings)

    def test_line_item_rows_are_checked_against_their_own_certificate(
        self, invoice_pdf: Path
    ) -> None:
        schema = DocumentSchema.model_validate({
            "id": "t.v1", "name": "T",
            "fields": [{"name": "total_amount", "type": "money", "description": "t",
                        "required": True, "aliases": ["TOTAL DUE"]}],
            "tables": [{"name": "rows", "description": "r", "columns": [
                {"name": "name", "type": "string", "description": "n"},
                {"name": "amount", "type": "money", "description": "a"}]}],
        })
        payload = {"total_amount": "1,368.00", "rows": [{"name": "Widget", "amount": "1.00"}]}

        def rows(reported: str) -> list[str]:
            tcert = make_certificate(0.0, schema=schema, use_mapper=False,
                                     reported_models={"hunter": ["claude-sonnet-5"]})
            tcert.scope = "line_item_rows"
            engine = LedgerEngine(schema, FakeBackend([payload], reported_model=reported),
                                  table_certificate=tcert, use_mapper=False)
            return list(engine.process(invoice_pdf).tables["rows"]["row_decision"])

        assert rows("claude-sonnet-5") == ["auto_accept"]  # control
        assert rows("claude-opus-5-5") == ["review"]


class TestCertificatesReissuedFromOldTranscripts:
    """A certificate re-issued by replaying transcripts cached before 0.1.1 has no reported
    ids to pin (the cache never stored them). The only checkable claim left is the requested
    id it binds."""

    def _cert(self) -> Any:
        return make_certificate(0.01, use_mapper=False, reported_models={})

    def test_an_unreported_call_is_consistent_with_its_calibration(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        _, result = _run(invoice_schema, invoice_pdf, perfect_extraction, self._cert(),
                         reported_model=None)
        assert _accepted(result) > 0

    def test_a_call_reporting_the_requested_model_passes(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        _, result = _run(invoice_schema, invoice_pdf, perfect_extraction, self._cert(),
                         reported_model="claude-sonnet-5")
        assert _accepted(result) > 0

    def test_a_call_reporting_another_model_auto_accepts_nothing(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        _, result = _run(invoice_schema, invoice_pdf, perfect_extraction, self._cert(),
                         reported_model="claude-sonnet-5-20270301")
        assert _accepted(result) == 0
        assert any("not the requested claude-sonnet-5" in w for w in result.warnings)


# --- the audit record ---------------------------------------------------------------------


class TestTheAuditRecord:
    def test_every_result_names_its_configuration_and_both_models_per_call(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        engine = LedgerEngine(
            invoice_schema,
            FakeBackend([perfect_extraction], reported_model=lambda m: m + "-served"),
            fast_path=False,
        )
        record = engine.process(invoice_pdf).as_dict()
        assert record["configuration"] == engine.configuration
        assert record["configuration"]["prompt_hash"]
        assert record["models"]["hunter"]["requested"] == "claude-sonnet-5"
        assert record["models"]["hunter"]["reported"] == "claude-sonnet-5-served"
        assert record["models"]["mapper"]["requested"] == "claude-haiku-4-5"
        assert record["models"]["mapper"]["reported"] == "claude-haiku-4-5-served"

    def test_a_skipped_mapper_is_recorded_as_not_run(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              use_mapper=False)
        assert engine.process(invoice_pdf).models["mapper"] is None


# --- the backend's report, and what the cache keeps ----------------------------------------


class TestTheCLIReport:
    def test_model_usage_is_the_source(self) -> None:
        events = [
            {"type": "system", "subtype": "init", "model": "no-such-model-xyz"},
            {"type": "assistant", "message": {"model": "claude-sonnet-5"}},
        ]
        result = {"modelUsage": {"claude-sonnet-5": {"canonicalModel": "claude-sonnet-5"}}}
        assert _reported_model(events, result) == "claude-sonnet-5"

    def test_several_models_join_and_so_match_no_certificate(self) -> None:
        result = {"modelUsage": {"claude-sonnet-5": {}, "claude-haiku-4-5": {}}}
        assert _reported_model([], result) == "claude-haiku-4-5+claude-sonnet-5"

    def test_the_init_echo_and_synthetic_messages_are_not_evidence(self) -> None:
        """`init.model` read `no-such-model-xyz` on a call no model served."""
        events = [
            {"type": "system", "subtype": "init", "model": "no-such-model-xyz"},
            {"type": "assistant", "message": {"model": "<synthetic>"}},
        ]
        assert _reported_model(events, {"modelUsage": {}}) is None

    def test_assistant_messages_are_the_fallback(self) -> None:
        events = [{"type": "assistant", "message": {"model": "claude-sonnet-5"}}]
        assert _reported_model(events, {}) == "claude-sonnet-5"

    def test_the_cache_keeps_the_report_and_never_invents_one(self, tmp_path: Path) -> None:
        cache = TranscriptCache(tmp_path)
        live = BackendResult(structured={"a": 1}, text="", usage=Usage(1, 1), cost_usd=0.0,
                             model="claude-sonnet-5", backend="claude_cli",
                             reported_model="claude-sonnet-5",
                             backend_version="claude-code 2.1.347")
        cache.put("new", live)
        got = cache.get("new")
        assert got is not None
        assert got.reported_model == "claude-sonnet-5"
        assert got.backend_version == "claude-code 2.1.347"

        legacy = live.as_dict()
        del legacy["reported_model"], legacy["backend_version"]
        (tmp_path / "old.json").write_text(json.dumps(legacy), encoding="utf-8")
        old = cache.get("old")
        assert old is not None
        assert old.reported_model is None  # not back-filled from the requested id


# --- calibration stamps what it ran ---------------------------------------------------------


class TestCalibrationRecordsWhatItRan:
    def _split(self, schema: DocumentSchema, pdf: Path, gold: dict, reported: Any) -> SplitRun:
        docs = [Document.from_path(pdf, gold, doc_id=f"d{i}") for i in range(2)]
        runner = BenchRunner(corpus=None, schema=schema,  # type: ignore[arg-type]
                             backend=FakeBackend([gold], reported_model=reported),
                             fast_path=False, progress=False)
        return runner._run_split(docs, certificate=None, confidence_model=None, label="t")

    def test_a_split_records_the_engine_configuration_and_the_served_models(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        run = self._split(invoice_schema, invoice_pdf, perfect_extraction, lambda m: m)
        expected = extraction_binding(
            invoice_schema, backend="fake", hunter_model="claude-sonnet-5",
            mapper_model="claude-haiku-4-5", few_shot=None, use_mapper=True,
            fast_path=False, dpi=200, ocr=True, field_priors=None, context_isolation=1)
        assert run.configuration == expected
        assert run.reported_models == {"hunter": {"claude-sonnet-5"},
                                       "mapper": {"claude-haiku-4-5"}}
        assert run.successful_calls == {"hunter": 2, "mapper": 2}
        pinned, flags = _served_models_flags([run])
        assert pinned == {"hunter": ["claude-sonnet-5"], "mapper": ["claude-haiku-4-5"]}
        assert flags == []

    def test_replayed_old_transcripts_pin_nothing_and_say_so(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        run = self._split(invoice_schema, invoice_pdf, perfect_extraction, None)
        pinned, flags = _served_models_flags([run])
        assert pinned == {}
        assert any("2 of 2 successful calibration hunter calls did not report" in f
                   and "binds the requested model id only" in f for f in flags)

    def test_more_than_one_served_model_is_flagged(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        a = self._split(invoice_schema, invoice_pdf, perfect_extraction, "claude-sonnet-5")
        b = self._split(invoice_schema, invoice_pdf, perfect_extraction, "claude-sonnet-5-5")
        pinned, flags = _served_models_flags([a, b])
        assert pinned["hunter"] == ["claude-sonnet-5", "claude-sonnet-5-5"]
        assert any("more than one model" in f for f in flags)
