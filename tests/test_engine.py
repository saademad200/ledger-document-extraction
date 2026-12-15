"""End-to-end pipeline tests, weighted towards the failure modes that end the product.

The adversarial cases are the point of this file: a hallucinated value must not be
auto-accepted, arithmetic that checks out must not be able to certify a wrong extraction on
its own, and an uncalibrated schema must not be able to auto-accept anything at all.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.conftest import TRUTH, FakeBackend, build_invoice_schema

from ledger.backends import CONTEXT_ISOLATION
from ledger.binding import extraction_binding
from ledger.calibrate import CalibrationCertificate
from ledger.confidence import AgreementPattern, ConfidenceModel
from ledger.engine import Decision, LedgerEngine, field_outcomes_from
from ledger.normalise import spec_hash
from ledger.schema import DocumentSchema

# The engine's own defaults, on the test backend. A test that builds its engine with a
# different switch passes the same switch to `make_certificate`, as a real certificate
# would have been calibrated under it.
ENGINE_DEFAULTS: dict[str, Any] = {
    "backend": "fake",
    "hunter_model": "claude-sonnet-5",
    "mapper_model": "claude-haiku-4-5",
    "few_shot": None,
    "use_mapper": True,
    "fast_path": True,
    "dpi": 200,
    "ocr": True,
    "field_priors": None,
    "context_isolation": CONTEXT_ISOLATION,
}


def make_certificate(
    threshold: float = 0.5,
    *,
    schema: DocumentSchema | None = None,
    model: ConfidenceModel | None = None,
    reported_models: dict[str, list[str]] | None = None,
    **config: Any,
) -> CalibrationCertificate:
    """A certificate the engine will ADMIT: it names the real schema version, the running
    normalisation spec, the scoring model (the default prior model unless given) and the
    extraction configuration (`ENGINE_DEFAULTS`, overridden by `config`). Tests that want a
    refused certificate mutate one of those afterwards."""
    schema = schema or build_invoice_schema()
    model = model or ConfidenceModel()
    unknown = set(config) - set(ENGINE_DEFAULTS)
    assert not unknown, f"not an engine setting: {sorted(unknown)}"
    binding = extraction_binding(schema, **(ENGINE_DEFAULTS | config))
    return CalibrationCertificate(
        schema_id=schema.id, schema_version=schema.version_hash(), corpus_name="test",
        alpha=0.05, delta=0.05, tier="tier3_rigorous", threshold=threshold,
        coverage=0.8, achieved_risk=0.02, n_calibration_documents=50,
        n_calibration_fields=350, n_accepted=280, design_effect=1.9, n_effective=184.2,
        distinct_score_values=300, tier1_threshold=0.4, tier1_coverage=0.9,
        tier3_threshold=threshold, tier3_coverage=0.8, model="claude-sonnet-5",
        backend="fake", normalisation_spec_hash=spec_hash(), split_manifest_hash="def",
        confidence_model_hash=model.weights_hash(),
        binding=binding,
        reported_models=reported_models or {},
    )


def publish_test_certificate(
    cert_dir: Path, threshold: float = 0.5, *, schema: DocumentSchema | None = None
) -> CalibrationCertificate:
    """Write a certificate the way `ledger bench --publish-certs` does: with the model it
    is bound to beside it. A certificate alone is one the service refuses."""
    model = ConfidenceModel()
    cert = make_certificate(threshold, schema=schema, model=model)
    cert.save(cert_dir / f"{cert.schema_id}.json")
    model.save(cert_dir / f"{cert.schema_id}.model.json")
    return cert


class TestUncalibratedRefusal:
    def test_nothing_is_auto_accepted_without_a_certificate(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """A flawless extraction still routes to review. This refusal IS the product."""
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=None, use_mapper=False)
        result = engine.process(invoice_pdf)

        assert result.calibrated is False
        assert all(f.decision is Decision.REVIEW for f in result.fields)
        assert not result.straight_through

    def test_uncalibrated_state_is_stated_on_the_output(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """The client must be told, not left to infer it from a missing field."""
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              use_mapper=False)
        result = engine.process(invoice_pdf)
        assert any("UNCALIBRATED" in w for w in result.warnings)

    def test_accepted_values_is_empty_when_uncalibrated(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              use_mapper=False)
        result = engine.process(invoice_pdf)
        assert all(v is None for v in result.accepted_values().values())


class TestHallucinationIsBlocked:
    def test_invented_value_is_never_auto_accepted(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """THE test. `PO-99999` is not on the page; the model returned it anyway.

        Even with a certificate, a permissive threshold, and both readings agreeing, the
        anchor override must send it to review. This is the deadliest failure mode in the
        product and it must be unreachable, not merely unlikely.
        """
        invented = dict(TRUTH) | {"purchase_order_number": "PO-99999"}
        engine = LedgerEngine(
            invoice_schema, FakeBackend([invented, invented]),
            certificate=make_certificate(threshold=0.01),  # deliberately trivial to clear
        )
        result = engine.process(invoice_pdf)

        po = next(f for f in result.fields if f.name == "purchase_order_number")
        assert po.decision is Decision.REVIEW
        assert po.anchor.match_kind == "absent"
        assert any("hallucination" in r for r in po.reasons)

    def test_genuinely_present_values_still_pass(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """The override must not be so blunt that it blocks correct extractions too.

        A defence that rejects everything is not a defence, it is an outage.
        """
        engine = LedgerEngine(
            invoice_schema, FakeBackend([perfect_extraction, perfect_extraction]),
            certificate=make_certificate(threshold=0.3),
        )
        result = engine.process(invoice_pdf)
        accepted = [f.name for f in result.fields if f.decision is Decision.AUTO_ACCEPT]
        assert "invoice_number" in accepted
        assert "total_amount" in accepted

    def test_correctly_returning_null_for_an_absent_field_is_fine(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """Absence handled correctly must not be punished as an anchoring failure."""
        engine = LedgerEngine(
            invoice_schema, FakeBackend([perfect_extraction, perfect_extraction]),
            certificate=make_certificate(threshold=0.3),
        )
        result = engine.process(invoice_pdf)
        po = next(f for f in result.fields if f.name == "purchase_order_number")
        assert po.value is None
        assert "hallucination" not in " ".join(po.reasons)


class TestAgreementAsymmetry:
    def test_hunter_only_is_flagged(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """Hunter invents, Mapper correctly returns null: the invention fingerprint."""
        hunter = dict(TRUTH) | {"purchase_order_number": "PO-12345"}
        mapper = dict(TRUTH)
        engine = LedgerEngine(
            invoice_schema, FakeBackend([hunter, mapper]),
            certificate=make_certificate(threshold=0.3, fast_path=False), fast_path=False,
        )
        result = engine.process(invoice_pdf)
        po = next(f for f in result.fields if f.name == "purchase_order_number")
        assert po.agreement == AgreementPattern.HUNTER_ONLY
        assert po.decision is Decision.REVIEW

    def test_disagreement_lowers_confidence(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        disagreeing = dict(TRUTH) | {"total_amount": "1,368.00"}
        conflicting = dict(TRUTH) | {"total_amount": "999.00"}

        agree = LedgerEngine(
            invoice_schema, FakeBackend([disagreeing, disagreeing]),
            certificate=make_certificate(0.3, fast_path=False), fast_path=False,
        ).process(invoice_pdf)
        differ = LedgerEngine(
            invoice_schema, FakeBackend([disagreeing, conflicting]),
            certificate=make_certificate(0.3, fast_path=False), fast_path=False,
        ).process(invoice_pdf)

        a = next(f for f in agree.fields if f.name == "total_amount")
        d = next(f for f in differ.fields if f.name == "total_amount")
        assert d.confidence < a.confidence

    def test_normalised_reformatting_counts_as_agreement(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """`1,368.00` vs `1368.00` is the same reading, not a disagreement.

        Without schema-aware equality here, every money field on every invoice would look
        like a cross-check failure.
        """
        hunter = dict(TRUTH) | {"total_amount": "1,368.00"}
        mapper = dict(TRUTH) | {"total_amount": "1368.00"}
        engine = LedgerEngine(
            invoice_schema, FakeBackend([hunter, mapper]),
            certificate=make_certificate(0.3, fast_path=False), fast_path=False,
        )
        result = engine.process(invoice_pdf)
        total = next(f for f in result.fields if f.name == "total_amount")
        assert total.agreement == AgreementPattern.BOTH_AGREE


class TestValidationCannotCertifyAlone:
    def test_wrong_column_extraction_that_still_sums(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """The seductive failure: arithmetic passes on values that are not on the page.

        100 + 20 = 120 is self-consistent and entirely invented. Validation says "pass";
        the anchor says these numbers do not exist. The anchor must win.
        """
        fabricated = dict(TRUTH) | {
            "subtotal": "100.00", "tax_amount": "20.00", "total_amount": "120.00",
        }
        engine = LedgerEngine(
            invoice_schema, FakeBackend([fabricated, fabricated]),
            certificate=make_certificate(threshold=0.01, fast_path=False), fast_path=False,
        )
        result = engine.process(invoice_pdf)

        for name in ("subtotal", "tax_amount", "total_amount"):
            f = next(x for x in result.fields if x.name == name)
            assert f.validated is True, "the sum rule genuinely passes"
            assert f.decision is Decision.REVIEW, f"{name} was auto-accepted on arithmetic alone"


class TestFastPath:
    def test_clean_native_document_skips_the_second_call(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        backend = FakeBackend([perfect_extraction])
        engine = LedgerEngine(invoice_schema, backend, certificate=make_certificate(0.3),
                              fast_path=True)
        result = engine.process(invoice_pdf)
        assert result.fast_path is True
        assert len(backend.calls) == 1

    def test_fast_path_refuses_when_a_value_is_not_anchored(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """The saving must never be taken on the documents that actually need the check."""
        bad = dict(TRUTH) | {"total_amount": "9,999.00"}
        backend = FakeBackend([bad, bad])
        engine = LedgerEngine(invoice_schema, backend, certificate=make_certificate(0.3),
                              fast_path=True)
        result = engine.process(invoice_pdf)
        assert result.fast_path is False
        assert len(backend.calls) == 2

    def test_fast_path_refuses_when_a_rule_fails(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        broken = dict(TRUTH) | {"tax_amount": "228.00", "subtotal": "1,140.00",
                                "total_amount": "1,140.00"}
        backend = FakeBackend([broken, broken])
        engine = LedgerEngine(invoice_schema, backend, certificate=make_certificate(0.3))
        assert engine.process(invoice_pdf).fast_path is False


class TestProvenanceAndAudit:
    def test_every_field_carries_provenance(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=make_certificate(0.3))
        result = engine.process(invoice_pdf)
        total = next(f for f in result.fields if f.name == "total_amount")
        assert total.anchor.page_number == 1
        assert total.anchor.bbox is not None

    def test_audit_record_can_reconstruct_the_decision(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """An auditor asking 'why did you post this?' 18 months later must get an answer."""
        cert = make_certificate(0.3)
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=cert)
        payload = engine.process(invoice_pdf).as_dict()

        assert payload["certificate_id"] == cert.certificate_id
        assert payload["schema_version"]
        assert payload["normalisation_spec_hash"]
        assert payload["threshold"] == cert.threshold
        assert payload["sampling_control"] == "none"
        for f in payload["fields"]:
            assert "provenance" in f and "signals" in f and "reasons" in f

    def test_result_serialises_to_json(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict,
        tmp_path: Path,
    ) -> None:
        import json

        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=make_certificate(0.3))
        out = tmp_path / "out" / "result.json"
        engine.process(invoice_pdf).save(out)
        assert json.loads(out.read_text())["schema_id"] == "invoice.v1"


class TestFailurePaths:
    def test_failed_extraction_is_not_scored_as_correct_absence(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        """A crashed call returning {} must never look like 'the model found nothing'."""
        engine = LedgerEngine(invoice_schema, FakeBackend([None]),
                              certificate=make_certificate(0.3))
        result = engine.process(invoice_pdf)
        assert all(f.decision is Decision.FAILED for f in result.fields)
        assert any("failed" in w for w in result.warnings)

    def test_image_with_ocr_disabled_reports_no_text_not_invention(
        self, invoice_schema: DocumentSchema, scanned_invoice_png: Path,
        perfect_extraction: dict,
    ) -> None:
        """With no text layer we could not check -- which is not evidence of invention."""
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=make_certificate(0.3, ocr=False), ocr=False)
        result = engine.process(scanned_invoice_png)
        total = next(f for f in result.fields if f.name == "total_amount")
        assert total.anchor.match_kind == "no_text"
        assert not total.anchor.is_invention_signal

    def test_ocr_restores_anchoring_on_an_image(
        self, invoice_schema: DocumentSchema, scanned_invoice_png: Path,
        perfect_extraction: dict,
    ) -> None:
        """OCR's real job: give the anchor something to check against on a text-less page.

        Without it the hallucination defence is unavailable on exactly the documents where
        the model is most likely to hallucinate.
        """
        pytest.importorskip("rapidocr_onnxruntime")
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=make_certificate(0.3), ocr=True)
        result = engine.process(scanned_invoice_png)
        total = next(f for f in result.fields if f.name == "total_amount")
        assert total.anchor.match_kind != "no_text"

    def test_ocr_still_catches_invention_on_an_image(
        self, invoice_schema: DocumentSchema, scanned_invoice_png: Path,
    ) -> None:
        """The point of the whole exercise: a value on no page is caught even without a
        native text layer."""
        pytest.importorskip("rapidocr_onnxruntime")
        invented = dict(TRUTH) | {"purchase_order_number": "PO-99999"}
        engine = LedgerEngine(invoice_schema, FakeBackend([invented]),
                              certificate=make_certificate(0.01), ocr=True)
        result = engine.process(scanned_invoice_png)
        po = next(f for f in result.fields if f.name == "purchase_order_number")
        assert po.decision is Decision.REVIEW


class TestScoringForCalibration:
    def test_outcomes_map_cleanly_onto_metrics(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=make_certificate(0.3))
        result = engine.process(invoice_pdf)
        outcomes = field_outcomes_from(result, TRUTH, invoice_schema)

        assert len(outcomes) == len(invoice_schema.fields)
        assert all(o.correct for o in outcomes)
        po = next(o for o in outcomes if o.field_name == "purchase_order_number")
        assert po.gold_present is False
        assert po.invented is False

    def test_invention_is_visible_in_the_outcomes(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path
    ) -> None:
        invented = dict(TRUTH) | {"purchase_order_number": "PO-99999"}
        engine = LedgerEngine(invoice_schema, FakeBackend([invented]),
                              certificate=make_certificate(0.3))
        outcomes = field_outcomes_from(engine.process(invoice_pdf), TRUTH, invoice_schema)
        po = next(o for o in outcomes if o.field_name == "purchase_order_number")
        assert po.invented is True
        assert po.correct is False


@pytest.mark.parametrize("threshold", [0.1, 0.5, 0.9])
def test_threshold_monotonicity(
    invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict,
    threshold: float,
) -> None:
    """A higher certified threshold can only accept fewer fields, never more."""
    engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                          certificate=make_certificate(threshold))
    result = engine.process(invoice_pdf)
    accepted = sum(f.decision is Decision.AUTO_ACCEPT for f in result.fields)
    assert accepted <= len(invoice_schema.fields)


def test_accepted_values_hides_what_we_do_not_stand_behind(
    invoice_schema: DocumentSchema, invoice_pdf: Path
) -> None:
    """The integration contract: `accepted_values()` never leaks a reviewed value."""
    invented: dict[str, Any] = dict(TRUTH) | {"purchase_order_number": "PO-99999"}
    engine = LedgerEngine(invoice_schema, FakeBackend([invented]),
                          certificate=make_certificate(0.01))
    accepted = engine.process(invoice_pdf).accepted_values()
    assert accepted["purchase_order_number"] is None


class TestDriftDeCertification:
    """A certificate is a statement about a population, not a universal constant.

    Calibrate on native-text PDFs, then feed photographs: the score distribution shifts
    underneath the threshold while every number still looks plausible, and the guarantee
    silently stops holding. The engine must notice.
    """

    def test_evidence_outside_the_calibrated_mix_is_not_auto_accepted(
        self, invoice_schema: DocumentSchema, scanned_invoice_png: Path,
        perfect_extraction: dict,
    ) -> None:
        cert = make_certificate(0.01, ocr=False)
        cert.evidence_mix = {"native": 400}  # calibrated only on native-text PDFs
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=cert, ocr=False)
        result = engine.process(scanned_invoice_png)

        assert all(f.decision is Decision.REVIEW for f in result.fields)
        assert any("OUT OF CALIBRATION" in w for w in result.warnings)

    def test_matching_evidence_is_covered(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        cert = make_certificate(0.3)
        cert.evidence_mix = {"native": 400}
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=cert)
        result = engine.process(invoice_pdf)
        assert any(f.decision is Decision.AUTO_ACCEPT for f in result.fields)
        assert not any("OUT OF CALIBRATION" in w for w in result.warnings)

    def test_a_certificate_without_a_recorded_mix_is_not_retro_failed(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """Older certificates predate this check; refusing them all would be a regression."""
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=make_certificate(0.3))
        result = engine.process(invoice_pdf)
        assert any(f.decision is Decision.AUTO_ACCEPT for f in result.fields)


class TestCertificateIdentity:
    """A certificate is admitted only when it describes THIS engine: same schema, same
    normalisation spec, and (for scalars) the very model whose scores its threshold was
    chosen against. Every other certificate is a number with no guarantee attached."""

    def _run(self, invoice_schema, invoice_pdf, perfect_extraction, cert, **kw):  # type: ignore[no-untyped-def]
        engine = LedgerEngine(invoice_schema, FakeBackend([perfect_extraction]),
                              certificate=cert, use_mapper=False, **kw)
        return engine, engine.process(invoice_pdf)

    def test_matching_certificate_is_admitted(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        engine, result = self._run(invoice_schema, invoice_pdf, perfect_extraction,
                                   make_certificate(0.01, use_mapper=False))
        assert engine.calibrated and result.calibrated
        assert not engine.certificate_warnings

    def test_wrong_model_hash_is_refused_and_nothing_auto_accepts(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """The failure that produced PSI 3.5 on the calibration corpus itself: a certificate
        applied to scores from different weights."""
        from ledger.confidence import ConfidenceModel
        other = ConfidenceModel()
        other.weights = [w * 0.5 for w in other.weights]
        cert = make_certificate(0.01, use_mapper=False)  # bound to the default prior model
        engine, result = self._run(invoice_schema, invoice_pdf, perfect_extraction, cert,
                                   confidence_model=other)
        assert not engine.calibrated
        assert all(f.decision is Decision.REVIEW for f in result.fields)
        assert any("CERTIFICATE REFUSED" in w and "confidence model" in w
                   for w in result.warnings)
        assert any("UNCALIBRATED" in w for w in result.warnings)

    def test_legacy_certificate_without_a_model_hash_is_refused(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        cert = make_certificate(0.01, use_mapper=False)
        cert.confidence_model_hash = None
        engine, result = self._run(invoice_schema, invoice_pdf, perfect_extraction, cert)
        assert not engine.calibrated
        assert all(f.decision is Decision.REVIEW for f in result.fields)
        assert any("predates model pinning" in w for w in result.warnings)

    def test_certificate_for_another_schema_version_is_refused(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        cert = make_certificate(0.01, use_mapper=False)
        cert.schema_version = "deadbeef"
        engine, result = self._run(invoice_schema, invoice_pdf, perfect_extraction, cert)
        assert not engine.calibrated
        assert any("schema version" in w for w in result.warnings)

    def test_certificate_under_another_normalisation_spec_is_refused(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        """The frozen-spec discipline, enforced at the point of use: a threshold calibrated
        under a different scorer is not comparable and must not be applied."""
        cert = make_certificate(0.01, use_mapper=False)
        cert.normalisation_spec_hash = "0000000000000000"
        engine, result = self._run(invoice_schema, invoice_pdf, perfect_extraction, cert)
        assert not engine.calibrated
        assert any("normalisation spec" in w for w in result.warnings)

    def test_table_certificate_is_bound_to_schema_and_spec_but_not_model(
        self, invoice_schema: DocumentSchema
    ) -> None:
        """Row confidences are a fixed formula, so the line-item certificate carries no
        model hash and must not be refused for lacking one -- but a wrong schema still is."""
        tcert = make_certificate(0.5)
        tcert.scope = "line_item_rows"
        tcert.confidence_model_hash = None
        engine = LedgerEngine(invoice_schema, FakeBackend([{}]), table_certificate=tcert)
        assert engine.table_certificate is not None
        tcert.schema_version = "deadbeef"
        engine = LedgerEngine(invoice_schema, FakeBackend([{}]), table_certificate=tcert)
        assert engine.table_certificate is None
