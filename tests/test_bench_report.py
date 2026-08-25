"""Tests for the benchmark harness and the report.

The report is the only place a number becomes publishable, so these tests are mostly about
what it is *not allowed to hide*: an uncertified run must not read as a passing one, a corpus
that cannot measure invention must say so, and a tripped release blocker must be impossible
to miss.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ledger.bench import KILL_CRITERIA, evaluate_kill_criteria
from ledger.calibrate import CalibrationCertificate
from ledger.metrics import FieldOutcome, summarise
from ledger.report import BenchReport, render_markdown


def outcomes(n_docs: int = 20, correct_rate: float = 0.9) -> list[FieldOutcome]:
    out = []
    for d in range(n_docs):
        for f in range(5):
            idx = d * 5 + f
            correct = (idx % 10) < (correct_rate * 10)
            out.append(FieldOutcome(
                doc_id=f"d{d}", field_name=f"f{f}", predicted="p", gold="g",
                correct=correct, confidence=0.5 + (idx % 50) / 100,
                gold_present=True, predicted_present=True, required=f < 2,
            ))
    return out


def certificate(alpha: float = 0.05) -> CalibrationCertificate:
    return CalibrationCertificate(
        schema_id="s", schema_version="v", corpus_name="c", alpha=alpha, delta=0.05,
        tier="tier3_rigorous", threshold=0.7, coverage=0.6, achieved_risk=0.02,
        n_calibration_documents=40, n_calibration_fields=320, n_accepted=200,
        design_effect=1.8, n_effective=177.8, distinct_score_values=250,
        tier1_threshold=0.6, tier1_coverage=0.75, tier3_threshold=0.7, tier3_coverage=0.6,
        model="claude-sonnet-5", backend="claude_cli",
        normalisation_spec_hash="spec", split_manifest_hash="split",
    )


def report(**overrides: object) -> BenchReport:
    metrics = summarise(outcomes(), alpha=0.05, threshold=0.7)
    base: dict[str, object] = {
        "run_id": "r-1", "corpus_name": "c", "schema_id": "s", "schema_version": "v",
        "split": "test", "metrics": metrics, "normalisation_spec_hash": "spec",
        "split_manifest_hash": "split", "model": "claude-sonnet-5",
        "backend": "claude_cli", "n_documents": 20, "certificate": certificate(),
        "cost_usd": 0.36, "tokens": 100_000,
    }
    base.update(overrides)
    return BenchReport(**base)  # type: ignore[arg-type]


class TestKillCriteria:
    def test_all_are_mechanically_evaluable(self) -> None:
        """A criterion needing human interpretation gets reinterpreted the moment it trips."""
        for key, spec in KILL_CRITERIA.items():
            assert spec["metric"], f"{key} has no metric path"
            assert spec["op"] in {"<", ">"}

    def test_k4_trips_on_invention(self) -> None:
        result = evaluate_kill_criteria(
            {"false_invention_rate": 0.12}, alpha=0.05, certified=True
        )
        assert result["K4"]["tripped"] is True
        assert result["K4"]["release_blocker"] is True

    def test_k4_clear_when_invention_is_low(self) -> None:
        result = evaluate_kill_criteria(
            {"false_invention_rate": 0.01}, alpha=0.05, certified=True
        )
        assert result["K4"]["tripped"] is False

    def test_k3_uses_the_run_alpha_not_a_constant(self) -> None:
        strict = evaluate_kill_criteria({"selective_risk": 0.03}, alpha=0.01, certified=True)
        loose = evaluate_kill_criteria({"selective_risk": 0.03}, alpha=0.10, certified=True)
        assert strict["K3"]["tripped"] is True
        assert loose["K3"]["tripped"] is False

    def test_uncertified_runs_do_not_report_k2_k3_as_clear(self) -> None:
        """"Clear" on a criterion that was never tested reads as a pass. It is not one."""
        result = evaluate_kill_criteria(
            {"coverage": 0.0, "selective_risk": 0.0}, alpha=0.05, certified=False
        )
        assert result["K2"]["observed"] is None
        assert result["K3"]["observed"] is None
        assert "not evaluated" in result["K2"]["observed_str"]

    def test_missing_metric_is_not_a_silent_pass(self) -> None:
        result = evaluate_kill_criteria({}, alpha=0.05, certified=True)
        assert result["K4"]["observed"] is None
        assert result["K4"]["observed_str"] == "n/a"

    def test_nested_metric_paths_resolve(self) -> None:
        result = evaluate_kill_criteria(
            {"validated_but_wrong": {"rate": 0.3}}, alpha=0.05, certified=True
        )
        assert result["K6"]["tripped"] is True


class TestReportContent:
    def test_certified_report_shows_both_headline_numbers(self) -> None:
        """Field coverage and document STP must never appear without each other."""
        md = render_markdown(report())
        assert "Field coverage @ risk" in md
        assert "Document straight-through" in md

    def test_certified_report_warns_about_the_unit_difference(self) -> None:
        md = render_markdown(report())
        assert "different numbers" in md

    def test_uncertified_report_says_so_loudly(self) -> None:
        from ledger.calibrate import GateFailure

        md = render_markdown(report(
            certificate=None,
            gate_failures=[GateFailure("tie_mass", "only 12 distinct score values")],
        ))
        assert "UNCERTIFIED" in md
        assert "no error-rate guarantee" in md
        assert "tie_mass" in md

    def test_report_always_carries_its_provenance(self) -> None:
        md = render_markdown(report())
        for token in ("Normalisation spec hash", "Split manifest hash", "Threshold source",
                      "Sampling control"):
            assert token in md

    def test_report_states_that_it_is_not_deterministic(self) -> None:
        """Claiming reproducibility we do not have would be the easiest lie to tell."""
        md = render_markdown(report())
        assert "not** deterministic" in md or "not deterministic" in md
        assert "transcript cache" in md

    def test_both_certification_tiers_are_published(self) -> None:
        md = render_markdown(report())
        assert "Tier 1 (practical" in md
        assert "Tier 3 (rigorous" in md
        assert "price of a real guarantee" in md

    def test_a_corpus_with_no_absent_fields_is_flagged(self) -> None:
        """Otherwise a 0% invention rate reads as a safety result rather than a blind spot."""
        no_absent = summarise(outcomes(), alpha=0.05, threshold=0.7)
        assert no_absent["n_absent_gold_fields"] == 0
        md = render_markdown(report(metrics=no_absent))
        assert "structurally unmeasurable" in md

    def test_release_blockers_are_impossible_to_miss(self) -> None:
        kill = evaluate_kill_criteria(
            {"false_invention_rate": 0.2}, alpha=0.05, certified=True
        )
        md = render_markdown(report(kill_criteria=kill))
        assert "Release blocked" in md
        assert "K4" in md


class TestCost:
    def test_cost_per_1000_is_measured_not_extrapolated_from_nothing(self) -> None:
        assert report(cost_usd=0.36, n_documents=20).cost_per_1000_docs == pytest.approx(18.0)

    def test_zero_documents_yields_zero_not_a_division_error(self) -> None:
        assert report(n_documents=0).cost_per_1000_docs == 0.0


class TestPersistence:
    def test_writes_both_formats(self, tmp_path: Path) -> None:
        json_path, md_path = report().save(tmp_path)
        assert json_path.exists() and md_path.exists()
        assert "Accuracy report" in md_path.read_text()

    def test_json_is_machine_readable_for_the_regression_gate(self, tmp_path: Path) -> None:
        import json

        json_path, _ = report().save(tmp_path)
        data = json.loads(json_path.read_text())
        assert data["metrics"]["field_exact_match"] >= 0
        assert data["normalisation_spec_hash"] == "spec"
        assert data["certified"] is True


class TestRegressionGateCandidateSelection:
    """The CI gate picked whatever JSON was newest and failed every build.

    `reports/` holds OCR baselines, the calibration-size study, an extracted certificate and
    reports for other corpora. Choosing the newest file grabbed one of those, then correctly
    refused to compare it — so the gate was permanently red for a reason that had nothing to
    do with a regression. A gate that is always red is one nobody reads.
    """

    def _write(self, directory: Path, name: str, payload: dict) -> Path:
        import json as _json

        path = directory / name
        path.write_text(_json.dumps(payload))
        return path

    def test_only_bench_reports_for_the_same_corpus_are_considered(
        self, tmp_path: Path
    ) -> None:
        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        from check_regression import latest_report

        baseline = self._write(tmp_path, "BASELINE.json",
                               {"corpus": "hard-photos", "metrics": {}})
        self._write(tmp_path, "a-hard.json", {"corpus": "hard-photos", "metrics": {}})
        # Written last, and all of these must be ignored.
        self._write(tmp_path, "b-other-corpus.json", {"corpus": "cord", "metrics": {}})
        self._write(tmp_path, "c-ocr-baseline.json", {"baseline": "rapidocr + rules"})
        self._write(tmp_path, "d-study.json", {"rows": []})

        chosen = latest_report(tmp_path, baseline)
        assert chosen is not None
        assert chosen.name == "a-hard.json"

    def test_no_comparable_candidate_returns_none_rather_than_a_wrong_one(
        self, tmp_path: Path
    ) -> None:
        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        from check_regression import latest_report

        baseline = self._write(tmp_path, "BASELINE.json",
                               {"corpus": "hard-photos", "metrics": {}})
        self._write(tmp_path, "other.json", {"corpus": "cord", "metrics": {}})
        assert latest_report(tmp_path, baseline) is None
