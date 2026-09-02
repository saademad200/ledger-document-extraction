"""Score-distribution drift monitor (ledger.drift) -- decides whether a certificate still
applies to a batch. The dangerous failure is a monitor that says "stable" on a shifted batch,
so the tests lean on that direction: obviously-shifted distributions MUST be flagged, and an
under-sized batch MUST be inconclusive (never a pass)."""

from __future__ import annotations

import json
import random

import pytest

from ledger.drift import (
    MIN_SCORES,
    PSI_SHIFTED,
    PSI_WARN,
    ReferenceScores,
    assess_drift,
    ks_statistic,
    psi,
    score_histogram,
)


def _scores(n: int, lo: float, hi: float, seed: int) -> list[float]:
    rng = random.Random(seed)
    return [round(rng.uniform(lo, hi), 4) for _ in range(n)]


class TestPrimitives:
    def test_histogram_sums_to_one_and_has_fixed_bins(self) -> None:
        h = score_histogram(_scores(500, 0.0, 1.0, 1))
        assert len(h) == 20
        assert sum(h) == pytest.approx(1.0)
        assert score_histogram([]) == [0.0] * 20

    def test_boundary_scores_land_in_the_last_bin_not_off_the_end(self) -> None:
        h = score_histogram([1.0, 1.0, 0.999])
        assert h[-1] == pytest.approx(1.0)

    def test_psi_is_zero_for_identical_and_large_for_disjoint(self) -> None:
        a = score_histogram(_scores(1000, 0.8, 1.0, 2))
        assert psi(a, a) == pytest.approx(0.0)
        b = score_histogram(_scores(1000, 0.0, 0.3, 3))
        assert psi(a, b) > PSI_SHIFTED * 5

    def test_psi_rejects_mismatched_bins(self) -> None:
        with pytest.raises(ValueError):
            psi([0.5, 0.5], [1.0])

    def test_ks_bounds_and_direction(self) -> None:
        same = _scores(400, 0.5, 1.0, 4)
        assert ks_statistic(same, same) == pytest.approx(0.0)
        far = _scores(400, 0.0, 0.4, 5)
        assert 0.9 <= ks_statistic(same, far) <= 1.0
        assert ks_statistic([], same) == 0.0


class TestVerdicts:
    def test_same_population_is_stable(self) -> None:
        ref = ReferenceScores("s", "cert1", "h", "m", _scores(600, 0.6, 1.0, 6))
        v = assess_drift(ref, _scores(300, 0.6, 1.0, 7))
        assert v.verdict == "stable"
        assert v.certificate_applies
        assert v.psi < PSI_WARN

    def test_clearly_shifted_batch_is_flagged_and_certificate_does_not_apply(self) -> None:
        """The failure this module exists to catch: scores have moved, threshold hasn't."""
        ref = ReferenceScores("s", "cert1", "h", "m", _scores(600, 0.85, 1.0, 8))
        v = assess_drift(ref, _scores(300, 0.3, 0.7, 9))
        assert v.verdict == "shifted"
        assert not v.certificate_applies
        assert v.psi >= PSI_SHIFTED
        assert "route to review" in v.detail

    def test_undersized_batch_is_inconclusive_never_a_pass(self) -> None:
        ref = ReferenceScores("s", "cert1", "h", "m", _scores(600, 0.6, 1.0, 10))
        v = assess_drift(ref, _scores(MIN_SCORES - 1, 0.6, 1.0, 11))
        assert v.verdict == "inconclusive"
        assert not v.certificate_applies  # inconclusive must NOT read as "applies"

    def test_thresholds_are_pre_registered_defaults(self) -> None:
        v = assess_drift(_scores(200, 0.5, 1.0, 12), _scores(200, 0.5, 1.0, 13))
        assert v.psi_warn == PSI_WARN == 0.10
        assert v.psi_shifted == PSI_SHIFTED == 0.20

    def test_verdict_dict_carries_the_non_guarantee_note(self) -> None:
        v = assess_drift(_scores(200, 0.5, 1.0, 14), _scores(200, 0.5, 1.0, 15))
        d = v.as_dict()
        assert "not a guarantee" in d["note"]
        assert d["certificate_applies"] is True


class TestReferenceArtifact:
    def test_round_trip_and_pairing_with_certificate(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        ref = ReferenceScores("inv.v1", "abcd1234", "spec", "split", [0.9, 0.7, 0.95, 0.8])
        p = ref.save(tmp_path / "inv.v1.scores.json")
        back = ReferenceScores.load(p)
        assert back.schema_id == "inv.v1"
        assert back.certificate_id == "abcd1234"  # pairs the reference to ITS certificate
        assert back.scores == sorted([0.9, 0.7, 0.95, 0.8])
        assert back.n == 4
        assert len(back.histogram) == 20


class TestCli:
    def _run(self, args: list[str]) -> int:
        from ledger.cli import main
        return int(main(args))

    def _results_dir(self, tmp_path, scores_per_doc):  # type: ignore[no-untyped-def]
        d = tmp_path / "results"
        d.mkdir()
        for i, scores in enumerate(scores_per_doc):
            doc = {"doc_id": f"d{i}", "fields": [{"name": f"f{j}", "confidence": s}
                                                  for j, s in enumerate(scores)]}
            (d / f"d{i}.json").write_text(json.dumps(doc))
        return d

    def test_drift_exits_zero_when_stable(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        ref = ReferenceScores("s", "c", "h", "m", _scores(400, 0.6, 1.0, 20))
        rp = ref.save(tmp_path / "s.scores.json")
        batch = [_scores(8, 0.6, 1.0, 21 + i) for i in range(10)]  # 80 scores
        rc = self._run(["drift", "--reference", str(rp),
                        "--results", str(self._results_dir(tmp_path, batch)), "--json"])
        assert rc == 0

    def test_drift_exits_three_when_shifted(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        """A pipeline must not be able to ignore a shifted batch: non-zero exit."""
        ref = ReferenceScores("s", "c", "h", "m", _scores(400, 0.85, 1.0, 30))
        rp = ref.save(tmp_path / "s.scores.json")
        batch = [_scores(8, 0.2, 0.6, 31 + i) for i in range(10)]
        rc = self._run(["drift", "--reference", str(rp),
                        "--results", str(self._results_dir(tmp_path, batch))])
        assert rc == 3
