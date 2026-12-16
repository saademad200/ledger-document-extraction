"""`scripts/eval_heldout.py`, the stage-2 held-out check: what it scores, which certificate
set reads each scenario, the pre-registered transfer check, and the stop on a non-answer."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import TRUTH, FakeBackend
from tests.test_run_tooling import _Raising, invoices, n_calls, scripted_cli, write_set

from ledger.api import SchemaRegistry
from ledger.backends import UsageLimitError
from ledger.bench import BenchStopped
from ledger.corpus import Corpus, Document
from ledger.schema import DocumentSchema

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import eval_heldout as ev  # noqa: E402


@pytest.mark.parametrize(("k", "n", "expected"), [
    (0, 10, 0.0),
    (1, 100, 1 - 0.975 ** (1 / 100)),  # closed form for one event
    (10, 10, 0.025 ** (1 / 10)),       # closed form when every trial is an event
    (5, 10, 0.187086),                 # Beta(0.025; 5, 6)
])
def test_the_clopper_pearson_lower_bound(k: int, n: int, expected: float) -> None:
    assert ev.clopper_pearson_lower(k, n) == pytest.approx(expected, abs=1e-6)


def scenario(tmp_path: Path, schema: DocumentSchema, *, excluded: dict[str, str]) -> Document:
    (doc,) = invoices(tmp_path / "docs", 1)
    return Document.from_path(doc.path, TRUTH, doc_id="zf-1",
                              meta={"source_path": "ZUGFeRDv2/x.pdf",
                                    "excluded_fields": excluded})


def configs(tmp_path: Path, schema: DocumentSchema) -> Path:
    d = tmp_path / "configs"
    d.mkdir(exist_ok=True)
    (d / "invoice.json").write_text(schema.model_dump_json(), encoding="utf-8")
    return d


def read(doc: Document, schema: DocumentSchema, registry: SchemaRegistry,
         backend: Any, causes: dict[str, dict[str, str]] | None = None) -> ev.ScenarioResult:
    return ev.read_scenario(doc, schema, registry, backend, causes or {},
                            hunter_model="claude-sonnet-5", mapper_model="claude-haiku-4-5")


def test_an_excluded_gold_value_is_skipped_not_scored_as_absent(
    tmp_path: Path, invoice_schema: DocumentSchema
) -> None:
    """Dropping the gold key would score a correct reading of it as an invention."""
    doc = scenario(tmp_path, invoice_schema, excluded={"invoice_number": "not on the page"})
    registry = SchemaRegistry(configs(tmp_path, invoice_schema))
    sc = read(doc, invoice_schema, registry, FakeBackend([dict(TRUTH)]),
              {"zf-1": {"invoice_number": "the page drops the XML's suffix"}})
    assert {f["field"] for f in sc.fields} == set(TRUTH) - {"invoice_number"}
    assert all(f["correct"] for f in sc.fields)
    assert sc.excluded == [{"field": "invoice_number", "gold": "INV-2026-0871",
                            "reason": "not on the page",
                            "cause": "the page drops the XML's suffix"}]
    summary = ev.summarise([sc], alpha=None)
    assert summary["n_absent_gold_fields"] == 1  # purchase_order_number only
    assert summary["false_invention_rate"] == 0.0
    assert summary["transfer_check"]["applies"] is False


def test_a_native_scenario_is_read_under_the_native_certificate(
    tmp_path: Path, invoice_schema: DocumentSchema
) -> None:
    write_set(tmp_path / "certs", {"ocr": 30})
    native = write_set(tmp_path / "certs" / "native", {"native": 74}, threshold=0.0)
    registry = SchemaRegistry(configs(tmp_path, invoice_schema), tmp_path / "certs")
    sc = read(scenario(tmp_path, invoice_schema, excluded={}), invoice_schema, registry,
              FakeBackend([dict(TRUTH)]))
    assert sc.certificate_set == "native"
    assert sc.certificate_id == native.certificate_id


def accepted(n_right: int, n_wrong: int, doc_id: str = "s") -> ev.ScenarioResult:
    sc = ev.ScenarioResult(doc_id=doc_id, source_path="p", certificate_set="native",
                           certificate_id="c")
    sc.fields = (
        [{"field": "f", "correct": True, "accepted": True, "gold_present": True,
          "predicted_present": True}] * n_right
        + [{"field": "f", "correct": False, "accepted": True, "gold_present": True,
            "predicted_present": True}] * n_wrong
    )
    return sc


class TestTheTransferCheck:
    def test_it_withdraws_when_the_lower_bound_exceeds_alpha(self) -> None:
        t = ev.summarise([accepted(6, 4, "a"), accepted(10, 0, "b")],
                         alpha=0.05)["transfer_check"]
        assert (t["n_accepted_fields"], t["n_accepted_wrong"]) == (20, 4)
        assert t["clopper_pearson_95_lower"] > 0.05
        assert t["transfers"] is False
        assert (t["scenarios_with_an_accepted_wrong_field"],
                t["scenarios_with_any_accepted_field"]) == (1, 2)

    def test_it_cannot_show_the_bound_holding_only_fail_to_reject(self) -> None:
        t = ev.summarise([accepted(40, 1)], alpha=0.05)["transfer_check"]
        assert t["clopper_pearson_95_lower"] < 0.05
        assert t["transfers"] is True

    def test_default_set_scenarios_do_not_enter_it(self) -> None:
        default = accepted(0, 10)
        default.certificate_set = "default"
        t = ev.summarise([default, accepted(10, 0)], alpha=0.05)["transfer_check"]
        assert t["n_accepted_fields"] == 10 and t["n_accepted_wrong"] == 0


def test_a_non_answer_stops_the_whole_check(
    tmp_path: Path, invoice_schema: DocumentSchema
) -> None:
    docs = invoices(tmp_path / "docs", 4)
    registry = SchemaRegistry(configs(tmp_path, invoice_schema))
    backend = _Raising(UsageLimitError("limit"), after=2)
    with pytest.raises(BenchStopped) as caught:
        ev.read_all(docs, 1, lambda d: read(d, invoice_schema, registry, backend))
    # The engine's fast path reads these clean native invoices in one call each.
    assert caught.value.usage_limit and caught.value.doc_id == "d002"


def test_the_command_writes_nothing_when_stopped_and_reports_when_it_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corpus = Corpus(name="zugferd-test", documents=invoices(tmp_path / "corpus", 12))
    manifest = tmp_path / "corpus" / "manifest.json"
    corpus.write_manifest(manifest)
    script, record = scripted_cli(tmp_path / "fake", answers=1)
    monkeypatch.setenv("PATH", f"{script.parent}{os.pathsep}{os.environ['PATH']}")
    out = tmp_path / "reports"
    argv = ["--corpus", str(manifest), "--schema", str(ROOT / "configs/invoice.json"),
            "--certificates", str(tmp_path / "certs"), "--cache", str(tmp_path / "cache"),
            "--concurrency", "1", "--out", str(out)]

    assert ev.main(argv) == ev.EXIT_STOPPED
    assert not out.exists()
    assert n_calls(record) == 2

    scripted_cli(tmp_path / "fake", answers=10**6)
    assert ev.main(argv) == 0
    (saved,) = [json.loads(p.read_text()) for p in out.glob("*.json")]
    assert saved["summary"]["n_scenarios"] == 12
    assert saved["run_record"]["calls"]["cached"] == 1
    assert saved["summary"]["transfer_check"]["applies"] is False
