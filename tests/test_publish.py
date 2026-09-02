"""`ledger bench --publish-certs`: what lands in the certificate directory, and what is
withdrawn. A certificate on disk that this run did not re-issue is the stale-threshold
failure, and a scalar certificate without its model beside it is one the engine refuses."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.test_bench_report import certificate, report

from ledger.cli import _publish_certificates
from ledger.confidence import ConfidenceModel


def test_scalar_certificate_is_published_with_its_model_and_scores(tmp_path: Path) -> None:
    model = ConfidenceModel()
    cert = certificate()
    cert.confidence_model_hash = model.weights_hash()
    rep = report(certificate=cert, confidence_model=model,
                 calibration_scores=[0.5, 0.9, 0.95] * 20)
    written = _publish_certificates(rep, tmp_path)
    names = sorted(p.name for p in written)
    assert names == ["s.json", "s.model.json", "s.scores.json"]
    saved = json.loads((tmp_path / "s.json").read_text())
    assert saved["confidence_model_hash"] == model.weights_hash()
    assert ConfidenceModel.load(tmp_path / "s.model.json").weights_hash() == model.weights_hash()


def test_a_certificate_without_its_model_is_not_publishable(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="without the fitted model"):
        _publish_certificates(report(certificate=certificate(), confidence_model=None), tmp_path)


def test_a_refusing_run_withdraws_every_stale_artifact(tmp_path: Path) -> None:
    """Publish once, then publish a run that certified nothing: nothing stale survives."""
    model = ConfidenceModel()
    rep = report(certificate=certificate(), confidence_model=model,
                 line_item_certificate=certificate(), calibration_scores=[0.9] * 40)
    _publish_certificates(rep, tmp_path)
    assert {p.name for p in tmp_path.iterdir()} == {
        "s.json", "s.model.json", "s.scores.json", "s.line_items.json"}

    _publish_certificates(report(certificate=None, line_item_certificate=None), tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_line_items_withdrawn_when_only_scalars_certify(tmp_path: Path) -> None:
    """The review's blocker: a run where scalars certify and line items refuse used to leave
    the OLD line-item certificate on disk, applying a withdrawn guarantee to table rows."""
    model = ConfidenceModel()
    both = report(certificate=certificate(), confidence_model=model,
                  line_item_certificate=certificate(), calibration_scores=[0.9] * 40)
    _publish_certificates(both, tmp_path)
    assert (tmp_path / "s.line_items.json").exists()
    scalars_only = report(certificate=certificate(), confidence_model=model,
                          line_item_certificate=None, calibration_scores=[0.9] * 40)
    _publish_certificates(scalars_only, tmp_path)
    assert not (tmp_path / "s.line_items.json").exists()
    assert (tmp_path / "s.json").exists()
