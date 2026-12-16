"""The engine -- one document in, decided fields with provenance out.

This is where the design's central rule is enforced: **a field is auto-accepted only when a
certificate says its score clears a threshold that was calibrated on held-out data.** Without
a certificate the schema is `UNCALIBRATED` and every field routes to review, and the output
says so. There is no configuration path to a guarantee we have not earned -- that refusal is
the product.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from dataclasses import replace as _replace_anchor
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ledger.anchor import Anchor, anchor_value, match_quality, spatial_coherence
from ledger.backends import ocr_cache_dir
from ledger.binding import binding_differences, extraction_binding
from ledger.confidence import AgreementPattern, ConfidenceModel, Signals, agreement_pattern
from ledger.extract import Extraction, Strategy, extract
from ledger.ingest import Ingestor
from ledger.normalise import ABSENT, Absent, normalise, spec_hash, values_equal
from ledger.validate import validate, validate_row

if TYPE_CHECKING:
    from ledger.backends import Backend
    from ledger.calibrate import CalibrationCertificate
    from ledger.corpus import Document
    from ledger.ingest import IngestResult
    from ledger.schema import DocumentSchema

__all__ = [
    "NATIVE_SET_DIR",
    "Decision",
    "DocumentResult",
    "FieldResult",
    "LedgerEngine",
    "evidence_gap",
    "native_only",
]


class Decision(StrEnum):
    AUTO_ACCEPT = "auto_accept"
    REVIEW = "review"
    FAILED = "failed"


@dataclass
class FieldResult:
    """One field's value, evidence, score and decision."""

    name: str
    value: Any
    decision: Decision
    confidence: float
    signals: Signals
    anchor: Anchor
    agreement: str
    validated: bool | None
    required: bool = False
    reasons: list[str] = field(default_factory=list)

    @property
    def present(self) -> bool:
        return not isinstance(normalise(self.value), Absent)

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value": self.value,
            "decision": str(self.decision),
            "confidence": round(self.confidence, 6),
            "signals": self.signals.as_dict(),
            "provenance": self.anchor.as_dict(),
            "agreement": self.agreement,
            "validated": self.validated,
            "required": self.required,
            "reasons": self.reasons,
        }


@dataclass
class DocumentResult:
    """Everything the engine concluded about one document -- and why.

    Doubles as the audit record: the schema version and normalisation spec hash, the full
    extraction configuration (`configuration`: backend, requested models, prompt hash and
    switches -- what a certificate is bound to), the model each call was requested from and
    the model the backend reported serving it (`models`), the certificate id that produced
    each decision, and per-field provenance. A decision that cannot be reconstructed is a
    decision that cannot be defended.
    """

    doc_id: str
    doc_hash: str
    schema_id: str
    schema_version: str
    fields: list[FieldResult]
    calibrated: bool
    certificate_id: str | None
    threshold: float | None
    model: str
    backend: str
    normalisation_spec_hash: str
    n_pages: int
    cost_usd: float = 0.0
    tokens: int = 0
    duration_ms: int = 0
    fast_path: bool = False
    tables: dict[str, Any] = field(default_factory=dict)
    # Names of required tables that FAILED to clear the line-item certificate -- not simply
    # every required table. The distinction matters: with no table certificate the two are
    # the same list and nothing changes, but once line items certify, a required table whose
    # every row auto-accepted no longer blocks straight-through.
    required_tables: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    sampling_control: str = "none"
    configuration: dict[str, Any] = field(default_factory=dict)
    # {"hunter": {...}, "mapper": {...} | None}, each with requested, reported,
    # backend_version, cached and failed. `mapper` is None when it did not run.
    models: dict[str, Any] = field(default_factory=dict)

    @property
    def straight_through(self) -> bool:
        """Every required field auto-accepted -- the only sense in which a doc 'posts itself'.

        A schema may also mark a TABLE required. `self.fields` never contains a table, so an
        earlier version silently ignored those: `/schemas` advertised `line_items` as
        required while a document with a wholly hallucinated table still reported
        straight-through.

        `required_tables` holds only those required tables that did NOT clear the line-item
        certificate. With no such certificate that is every required table, so the previous
        behaviour -- a required table always blocks -- is preserved exactly. What changed is
        that it is now a consequence of the certificate rule rather than a hard-coded
        assumption that line items can never be trusted.
        """
        if self.required_tables:
            return False
        required = [f for f in self.fields if f.required]
        return bool(required) and all(f.decision is Decision.AUTO_ACCEPT for f in required)

    @property
    def n_review(self) -> int:
        return sum(f.decision is not Decision.AUTO_ACCEPT for f in self.fields)

    def values(self) -> dict[str, Any]:
        return {f.name: f.value for f in self.fields}

    def accepted_values(self) -> dict[str, Any]:
        """Only what we are willing to stand behind. Everything else is None."""
        return {
            f.name: (f.value if f.decision is Decision.AUTO_ACCEPT else None)
            for f in self.fields
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "doc_hash": self.doc_hash,
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "calibrated": self.calibrated,
            "certificate_id": self.certificate_id,
            "threshold": self.threshold,
            "model": self.model,
            "backend": self.backend,
            "models": self.models,
            "configuration": self.configuration,
            "normalisation_spec_hash": self.normalisation_spec_hash,
            "sampling_control": self.sampling_control,
            "n_pages": self.n_pages,
            "straight_through": self.straight_through,
            "required_tables_block_straight_through": self.required_tables,
            "n_review": self.n_review,
            "cost_usd": self.cost_usd,
            "tokens": self.tokens,
            "duration_ms": self.duration_ms,
            "fast_path": self.fast_path,
            "tables": self.tables,
            "warnings": self.warnings,
            "created_at": self.created_at,
            "fields": [f.as_dict() for f in self.fields],
        }

    def save(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.as_dict(), indent=2, default=str), encoding="utf-8")


class LedgerEngine:
    """Runs the pipeline for one schema."""

    def __init__(
        self,
        schema: DocumentSchema,
        backend: Backend,
        *,
        certificate: CalibrationCertificate | None = None,
        table_certificate: CalibrationCertificate | None = None,
        confidence_model: ConfidenceModel | None = None,
        hunter_model: str = "claude-sonnet-5",
        mapper_model: str = "claude-haiku-4-5",
        few_shot: Sequence[Document] | None = None,
        use_mapper: bool = True,
        fast_path: bool = True,
        field_priors: dict[str, float] | None = None,
        dpi: int = 200,
        ocr: bool = True,
        raise_backend_errors: bool = False,
    ) -> None:
        self.schema = schema
        self.backend = backend
        # Not part of the configuration a certificate binds: it changes what happens when
        # the backend gives no answer, never how an answer is read or scored.
        self.raise_backend_errors = raise_backend_errors
        self.model = confidence_model or ConfidenceModel()
        self.hunter_model = hunter_model
        self.mapper_model = mapper_model
        self.few_shot = list(few_shot) if few_shot else None
        self.use_mapper = use_mapper
        self.fast_path = fast_path
        self.field_priors = field_priors or {}
        self.dpi = dpi
        self.ocr = ocr
        # Everything that moves a score, as a certificate records it. Computed before any
        # certificate is admitted, because admission is a comparison against it.
        self.configuration: dict[str, Any] = extraction_binding(
            schema,
            backend=getattr(backend, "name", "unknown"),
            hunter_model=hunter_model,
            mapper_model=mapper_model,
            few_shot=self.few_shot,
            use_mapper=use_mapper,
            fast_path=fast_path,
            dpi=dpi,
            ocr=ocr,
            field_priors=self.field_priors,
            context_isolation=getattr(backend, "context_isolation", 0),
        )
        # A certificate is admitted only when it describes what this engine will actually
        # do: the same schema, the same normalisation spec, the same extraction
        # configuration (models, prompts, switches) and -- for scalars -- the very scoring
        # model whose scores its threshold was chosen against. Anything else is a number
        # with no guarantee attached, and is refused with the reason recorded on every
        # result (`certificate_warnings`) rather than quietly applied.
        self.certificate_warnings: list[str] = []
        self.certificate = self._admit_certificate(certificate, requires_model=True)
        # A SEPARATE certificate for line-item cells, calibrated against a separate
        # population. Scalar and table error rates differ by roughly an order of magnitude,
        # so a single pooled threshold is wrong for both. Absent one, table rows can never
        # auto-accept -- which is the pre-existing behaviour, now stated as a rule rather
        # than hard-coded as an assumption. Row confidences are a fixed formula, not the
        # fitted model, so this one is bound to schema and spec but not to the model hash.
        self.table_certificate = self._admit_certificate(
            table_certificate, requires_model=False
        )

    def _admit_certificate(
        self, cert: CalibrationCertificate | None, *, requires_model: bool
    ) -> CalibrationCertificate | None:
        if cert is None:
            return None
        problems: list[str] = []
        if cert.schema_version != self.schema.version_hash():
            problems.append(
                f"schema version {cert.schema_version} is not this schema's "
                f"{self.schema.version_hash()}"
            )
        if cert.normalisation_spec_hash != spec_hash():
            problems.append(
                f"normalisation spec {cert.normalisation_spec_hash} is not the running "
                f"spec {spec_hash()}"
            )
        if not cert.binding:
            problems.append(
                "the certificate does not name the extraction configuration it was "
                "calibrated under (models, prompts, switches): it predates configuration "
                "binding, so nothing shows it describes this engine. Re-issue needed: "
                "re-run the benchmark with --publish-certs"
            )
        else:
            if "context_isolation" not in cert.binding:
                problems.append(
                    "it was calibrated before Ledger isolated its Claude CLI calls from the "
                    "operator's own Claude Code context, so its calibration calls may have "
                    "carried context this engine keeps out. Recalibrate under this version: "
                    "re-run the benchmark with --publish-certs"
                )
            differences = [
                d for d in binding_differences(cert.binding, self.configuration)
                if "context_isolation" in cert.binding
                or not d.startswith(("binding_version:", "context_isolation:"))
            ]
            if differences:
                problems.append(
                    "it was calibrated under a different extraction configuration ("
                    + "; ".join(differences)
                    + "). A certificate is valid only for the exact configuration it "
                    "names; changing the model, the prompt or a switch voids it until it "
                    "is recalibrated"
                )
        if requires_model:
            if cert.confidence_model_hash is None:
                problems.append(
                    "the certificate does not name the confidence model it was calibrated "
                    "against (it predates model pinning); re-run the benchmark with "
                    "--publish-certs"
                )
            elif cert.confidence_model_hash != self.model.weights_hash():
                problems.append(
                    f"the confidence model in use ({self.model.weights_hash()}) is not the "
                    f"one the certificate was calibrated against "
                    f"({cert.confidence_model_hash}); its threshold means nothing for these "
                    f"scores"
                )
        if not problems:
            return cert
        msg = (
            f"CERTIFICATE REFUSED: {cert.certificate_id} ({cert.scope}) does not describe "
            f"this engine, so nothing in its scope is auto-accepted: " + "; ".join(problems)
        )
        logging.getLogger(__name__).warning(msg)
        self.certificate_warnings.append(msg)
        return None

    # --- public -------------------------------------------------------------------------

    @property
    def calibrated(self) -> bool:
        return self.certificate is not None

    def _evidence_supported(self, ingested: IngestResult) -> tuple[bool, str | None]:
        """Does this document look like what the certificate was calibrated on?

        A threshold is a statement about a population. Calibrate on native-text PDFs and then
        feed photographs, and the score distribution shifts underneath the threshold while
        every number still looks plausible -- the guarantee silently stops holding. So a
        document whose evidence type never appeared in calibration is not covered by the
        certificate, and the engine says so instead of quietly applying it anyway.

        An empty mix means the certificate predates this check; we do not retro-fail it.
        """
        cert = self.certificate
        if cert is None or not cert.evidence_mix:
            return True, None
        unseen = evidence_gap(cert.evidence_mix, ingested)
        if not unseen:
            return True, None
        return False, (
            f"page evidence {sorted(unseen)} did not appear in the calibration corpus "
            f"(calibrated on {dict(cert.evidence_mix)}); the certificate does not cover this "
            f"document, so nothing on it is auto-accepted"
        )

    @staticmethod
    def _served_by_calibrated_model(
        cert: CalibrationCertificate | None,
        readings: Sequence[Extraction | None],
    ) -> tuple[bool, str | None]:
        """Were this document's calls served by the model the certificate was calibrated on?

        The binding check at admission compares REQUESTED ids. This one compares what the
        backend REPORTS served each call, because a request is not evidence: an alias can
        resolve to a newer model, and a cached transcript can be replayed under any label.

        * The certificate recorded reported ids for a role: the call must report one of
          them. A call that reports nothing fails too -- absence of evidence is not
          evidence of the right model.
        * It recorded none (re-issued from transcripts that predate the report): the only
          checkable claim is the requested id it binds, so a call reporting a different
          model fails, and a call reporting nothing passes, as every calibration call did.

        Failed calls are skipped; they auto-accept nothing anyway.
        """
        if cert is None:
            return True, None
        problems: list[str] = []
        for reading in readings:
            if reading is None or reading.failed:
                continue
            role = str(reading.strategy)
            pinned = cert.reported_models.get(role) or []
            reported = reading.reported_model
            if pinned:
                if reported is None:
                    problems.append(
                        f"the backend did not report which model served the {role} call; "
                        f"the certificate was calibrated on {', '.join(pinned)}"
                    )
                elif reported not in pinned:
                    problems.append(
                        f"the {role} call was served by {reported}, but the certificate "
                        f"was calibrated on {', '.join(pinned)}"
                    )
            elif reported is not None and reported != reading.model:
                problems.append(
                    f"the {role} call was served by {reported}, not the requested "
                    f"{reading.model} the certificate is bound to"
                )
        if not problems:
            return True, None
        return False, (
            "; ".join(problems)
            + f"; certificate {cert.certificate_id} does not cover this document, so "
            "nothing in its scope is auto-accepted"
        )

    @property
    def threshold(self) -> float | None:
        return self.certificate.threshold if self.certificate else None

    def process(self, path: str | Path, *, doc_id: str | None = None) -> DocumentResult:
        with Ingestor(dpi=self.dpi, ocr=self.ocr,
                      ocr_cache_dir=ocr_cache_dir(self.backend)) as ing:
            ingested = ing.ingest(path)
            return self.process_ingested(ingested, doc_id=doc_id)

    def process_ingested(
        self, ingested: IngestResult, *, doc_id: str | None = None
    ) -> DocumentResult:
        hunter = extract(
            ingested, self.schema, self.backend,
            strategy=Strategy.HUNTER, model=self.hunter_model, few_shot=self.few_shot,
            raise_backend_errors=self.raise_backend_errors,
        )

        mapper: Extraction | None = None
        took_fast_path = False
        if self.use_mapper:
            if self.fast_path and self._fast_path_clears(hunter, ingested):
                took_fast_path = True
            else:
                mapper = extract(
                    ingested, self.schema, self.backend,
                    strategy=Strategy.MAPPER, model=self.mapper_model,
                    few_shot=self.few_shot,
                    raise_backend_errors=self.raise_backend_errors,
                )

        return self._decide(ingested, hunter, mapper, doc_id=doc_id, fast_path=took_fast_path)

    # --- internals ----------------------------------------------------------------------

    def _fast_path_clears(self, hunter: Extraction, ingested: IngestResult) -> bool:
        """Skip the second reading only when the first is corroborated by hard evidence.

        Every required field must be exactly anchored in a native text layer and every rule
        must pass. If any of that is missing, the cross-check is precisely what we need, so
        the saving is not taken. The fast path exists to save cost on easy documents, never
        to save cost on the documents that are actually hard.
        """
        if hunter.failed or not ingested.native_text_available:
            return False

        report = validate(hunter.values, self.schema)
        if report.n_failed:
            return False

        for spec in self.schema.fields:
            if not spec.required:
                continue
            value = hunter.values.get(spec.name)
            if isinstance(normalise(value), Absent):
                return False  # a missing required field is exactly when to look twice
            a = anchor_value(
                value, ingested.pages, field_type=spec.type,
                locale=self.schema.field_locale(spec.name),
                date_order=self.schema.field_date_order(spec.name),
                enum_values=spec.enum_values,
                labels=_field_labels(spec),
                competing_labels=_competing_labels(self.schema, spec.name),
            )
            if a.match_kind not in {"exact", "normalised"} or a.occurrences > 1:
                return False
            if a.label_conflict is not None:
                # The wrong-field read is exactly the shape that otherwise clears the fast
                # path -- exact, unique, rules passing. Skipping the cross-check here would
                # be dropping the last defence *because of* the error.
                return False
        return True

    def _decide(
        self,
        ingested: IngestResult,
        hunter: Extraction,
        mapper: Extraction | None,
        *,
        doc_id: str | None,
        fast_path: bool,
    ) -> DocumentResult:
        report = validate(hunter.values, self.schema)
        anchors: dict[str, Anchor] = {}
        results: list[FieldResult] = []
        covered, drift_note = self._evidence_supported(ingested)
        readings = (hunter, mapper)
        served_ok, served_note = self._served_by_calibrated_model(self.certificate, readings)
        rows_served_ok, rows_served_note = self._served_by_calibrated_model(
            self.table_certificate, readings
        )
        # Why this document falls outside the scalar certificate, if it does. Each reason
        # reaches every field it sends to review.
        exclusions: list[str] = []
        if not covered:
            exclusions.append(
                "this document's page evidence is outside the calibrated population; the "
                "certificate does not apply"
            )
        if not served_ok:
            exclusions.append(
                "the model that served this document is not the one the certificate was "
                "calibrated on; the certificate does not apply"
            )

        page_quality = Signals.page_quality_from(
            has_text_layer=any(p.has_text for p in ingested.pages),
            is_native_pdf=ingested.kind == "pdf" and ingested.native_text_available,
            dpi=self.dpi if not ingested.native_text_available else None,
            ocr_confidence=_mean_ocr_confidence(ingested),
        )

        for spec in self.schema.fields:
            value = hunter.values.get(spec.name)
            anchors[spec.name] = anchor_value(
                value, ingested.pages, field_type=spec.type,
                locale=self.schema.field_locale(spec.name),
                date_order=self.schema.field_date_order(spec.name),
                enum_values=spec.enum_values,
                labels=_field_labels(spec),
                competing_labels=_competing_labels(self.schema, spec.name),
            )

        # A conflicting label is NOT evidence of a misread when the field it names extracted
        # the very same value. On a receipt with no tax the subtotal and the total are one
        # printed number, so the total legitimately sits under `Subtotal:` -- flagging that
        # sends a correct value to review for doing nothing wrong.
        anchors = {
            name: (
                _replace_anchor(a, label_conflict=None, ambiguous_placement=True)
                if _conflict_is_a_shared_value(a, name, hunter.values, self.schema)
                else a
            )
            for name, a in anchors.items()
        }

        coherence = spatial_coherence(list(anchors.values()))

        for spec in self.schema.fields:
            value = hunter.values.get(spec.name)
            a = anchors[spec.name]

            pattern = agreement_pattern(
                value,
                mapper.values.get(spec.name) if mapper else None,
                mapper_ran=mapper is not None,
                equal=(
                    values_equal(
                        value, mapper.values.get(spec.name), spec.type,
                        locale=self.schema.field_locale(spec.name),
                        date_order=self.schema.field_date_order(spec.name),
                        enum_values=spec.enum_values,
                    )
                    if mapper
                    else None
                ),
            )

            signals = Signals(
                anchor_quality=match_quality(a),
                anchor_uniqueness=Signals.uniqueness_from_occurrences(a.occurrences),
                agreement=AgreementPattern.SCORES.get(pattern, 0.5),
                validation=report.field_signal(spec.name),
                spatial_coherence=coherence,
                page_quality=page_quality,
                field_prior=self.field_priors.get(spec.name, 0.5),
            )

            confidence = self.model.score(signals)
            decision, reasons = self._decide_field(
                spec.name, value, confidence, a, pattern, hunter, exclusions=exclusions
            )

            results.append(
                FieldResult(
                    name=spec.name,
                    value=value,
                    decision=decision,
                    confidence=confidence,
                    signals=signals,
                    anchor=a,
                    agreement=pattern,
                    validated=report.field_status(spec.name),
                    required=spec.required,
                    reasons=reasons,
                )
            )

        tables: dict[str, Any] = {}
        for tspec in self.schema.tables:
            rows = hunter.values.get(tspec.name)
            rows = rows if isinstance(rows, list) else []
            mapper_rows = (mapper.values.get(tspec.name) if mapper else None)
            mapper_rows = mapper_rows if isinstance(mapper_rows, list) else None
            evidence = _row_evidence(rows, tspec, ingested, self.schema, mapper_rows)
            row_conf = [
                _row_confidence(
                    e,
                    row_count_agrees=(
                        None if mapper_rows is None else len(mapper_rows) == len(rows)
                    ),
                )
                for e in evidence
            ]
            # No certificate, no auto-accept -- and the same guards scalars live under: a
            # document outside the calibration population or a failed extraction
            # auto-accepts nothing, whatever the row scores say. Rows used to skip both.
            rows_admissible = covered and rows_served_ok and not hunter.failed
            table_threshold = (
                self.table_certificate.threshold
                if self.table_certificate and rows_admissible else None
            )
            row_decisions = [
                "auto_accept" if table_threshold is not None and c >= table_threshold
                else "review"
                for c in row_conf
            ]
            tables[tspec.name] = {
                "rows": rows,
                "n_rows": len(rows),
                # Row-count agreement between the two readings is the cheapest table-level
                # cross-check there is: the readings disagreeing about how many rows a
                # document has is a strong signal that at least one of them mangled it.
                "row_count_agrees": (
                    None if mapper_rows is None else len(mapper_rows) == len(rows)
                ),
                "anchored_rows": sum(1 for e in evidence if e["key_anchored"]),
                # Every OTHER column, not just the key. A column shift leaves the key column
                # perfectly intact by construction -- it moves the values beside it -- so a
                # key-only check reported confidence 1.0 on a table whose cells were 44%
                # correct. That is precisely the failure `ledger.tables` names as the one
                # arithmetic validation cannot see.
                "anchored_cells": {
                    "located": sum(e["cells_located"] for e in evidence),
                    "total": sum(e["cells_total"] for e in evidence),
                },
                "row_evidence": evidence,
                "row_confidence": row_conf,
                "row_decision": row_decisions,
                "certificate_id": (
                    self.table_certificate.certificate_id
                    if self.table_certificate else None
                ),
            }

        warnings = list(ingested.warnings) + list(self.certificate_warnings)
        blocking_tables: list[str] = []
        for tspec in self.schema.tables:
            if not tspec.required:
                continue
            payload = tables.get(tspec.name) or {}
            decisions = payload.get("row_decision") or []
            if self.table_certificate is None:
                blocking_tables.append(tspec.name)
                warnings.append(
                    f"table {tspec.name!r} is marked required, but line items are not "
                    f"covered by any certificate — this document cannot be straight-through "
                    f"until a human confirms its rows"
                )
            elif not decisions or not all(d == "auto_accept" for d in decisions):
                # An empty required table blocks too. A table that produced no rows at all is
                # not a table that passed; it is a table that was not read, and the schema
                # says this document is supposed to have one.
                blocking_tables.append(tspec.name)
                n_review = sum(1 for d in decisions if d != "auto_accept")
                warnings.append(
                    f"table {tspec.name!r} is required and "
                    + (f"{n_review} of {len(decisions)} rows fall below the line-item "
                       f"certificate threshold" if decisions else "produced no rows")
                    + " — this document cannot be straight-through until a human confirms it"
                )
        for name, payload in tables.items():
            if payload["row_count_agrees"] is False:
                warnings.append(
                    f"table {name!r}: the two readings disagree on the row count "
                    f"({payload['n_rows']} vs the cross-check); rows are not trustworthy"
                )
        if drift_note:
            warnings.append(f"OUT OF CALIBRATION: {drift_note}")
        for note in dict.fromkeys(n for n in (served_note, rows_served_note) if n):
            warnings.append(f"OUT OF CERTIFICATE: {note}")
        if not self.calibrated:
            warnings.append(
                "UNCALIBRATED: this schema has no calibration certificate, so no field can "
                "be auto-accepted and no error-rate guarantee applies. Every value below is "
                "a suggestion for human review."
            )
        if hunter.failed:
            warnings.append(f"extraction failed: {hunter.error}")

        return DocumentResult(
            doc_id=doc_id or ingested.path.stem,
            doc_hash=ingested.doc_hash,
            schema_id=self.schema.id,
            schema_version=self.schema.version_hash(),
            fields=results,
            calibrated=self.calibrated,
            certificate_id=self.certificate.certificate_id if self.certificate else None,
            threshold=self.threshold,
            model=self.hunter_model,
            backend=getattr(self.backend, "name", "unknown"),
            normalisation_spec_hash=spec_hash(),
            n_pages=ingested.n_pages,
            cost_usd=hunter.cost_usd + (mapper.cost_usd if mapper else 0.0),
            tokens=hunter.tokens + (mapper.tokens if mapper else 0),
            duration_ms=hunter.duration_ms + (mapper.duration_ms if mapper else 0),
            fast_path=fast_path,
            tables=tables,
            required_tables=blocking_tables,
            warnings=warnings,
            configuration=dict(self.configuration),
            models={
                "hunter": _served(hunter),
                "mapper": _served(mapper) if mapper is not None else None,
            },
        )

    def _decide_field(
        self,
        name: str,
        value: Any,
        confidence: float,
        anchor: Anchor,
        pattern: str,
        hunter: Extraction,
        *,
        exclusions: Sequence[str] = (),
    ) -> tuple[Decision, list[str]]:
        reasons: list[str] = []

        if hunter.failed:
            return Decision.FAILED, ["extraction call failed"]

        if exclusions:
            return Decision.REVIEW, list(exclusions)

        if not self.calibrated:
            # The whole point. No certificate, no auto-accept, no exceptions.
            return Decision.REVIEW, ["schema is UNCALIBRATED: no certified threshold exists"]

        threshold = self.threshold
        assert threshold is not None  # calibrated implies a certificate implies a threshold

        if anchor.is_invention_signal and not isinstance(normalise(value), Absent):
            # Hard override, ahead of the score: the value is not on a page we could read.
            reasons.append(
                "value could not be located anywhere in the document text (possible "
                "hallucination)"
            )
            return Decision.REVIEW, reasons

        if anchor.is_wrong_field_signal:
            reasons.append(
                f"value is on the page but sits under {anchor.label_conflict!r}, not this "
                f"field's own label (probable wrong-field read)"
            )
            return Decision.REVIEW, reasons

        if anchor.is_unverifiable and not isinstance(normalise(value), Absent):
            # We could not check this value against the page at all. A guarantee cannot rest
            # on evidence that does not exist, so an unverifiable value is never auto-accepted
            # however high its score.
            reasons.append(
                "value could not be checked against any page text (no text layer and no OCR); "
                "nothing verifiable supports it"
            )
            return Decision.REVIEW, reasons

        if signals_weak_enough_to_block(anchor):
            if anchor.ambiguous_placement:
                reasons.append(
                    "the value is on the page, but never under a label this field "
                    "recognises — nothing confirms it belongs to this field rather than a "
                    "neighbouring one. Add the printed wording to the field's aliases if it "
                    "is correct."
                )
            else:
                reasons.append(
                    "the only positive evidence is validation, which passes just as happily "
                    "on values read from the wrong column"
                )
            return Decision.REVIEW, reasons

        if anchor.is_miss_signal:
            # The mirror-image override: nothing was returned, but the field's own label is
            # printed on the page. Silently accepting the null would drop a value the
            # document plainly offers.
            label = anchor.meta.get("label_found", "the field label")
            reasons.append(
                f"no value returned, but {label!r} appears on page {anchor.page_number} "
                f"(possible missed field)"
            )
            return Decision.REVIEW, reasons

        if pattern == AgreementPattern.HUNTER_ONLY:
            reasons.append(
                "only the field-guided reading found this value; the document-guided reading "
                "returned nothing (invention-on-absence pattern)"
            )

        if confidence >= threshold:
            return Decision.AUTO_ACCEPT, reasons or ["score above certified threshold"]

        reasons.append(f"score {confidence:.3f} below certified threshold {threshold:.3f}")
        return Decision.REVIEW, reasons


def _conflict_is_a_shared_value(
    anchor: Anchor, field_name: str, values: dict[str, Any], schema: DocumentSchema
) -> bool:
    """Does the conflicting label belong to a field holding the SAME value?

    If so the document prints one number that serves both fields, and the "conflict" is an
    artifact of that rather than a misread. Downgraded to unconfirmed placement instead of
    cleared outright: we still could not positively confirm this field's own label.
    """
    if anchor.label_conflict is None:
        return False

    from ledger.anchor import _owns_label

    spec = schema.field(field_name)
    mine = normalise(
        values.get(field_name), spec.type,
        locale=schema.field_locale(field_name),
        date_order=schema.field_date_order(field_name),
        enum_values=spec.enum_values,
    )
    if isinstance(mine, Absent):
        return False

    for other in schema.fields:
        if other.name == field_name:
            continue
        if not _owns_label(_field_labels(other), anchor.label_conflict):
            continue
        theirs = normalise(
            values.get(other.name), other.type,
            locale=schema.field_locale(other.name),
            date_order=schema.field_date_order(other.name),
            enum_values=other.enum_values,
        )
        if not isinstance(theirs, Absent) and theirs == mine:
            return True
    return False


# The native certificate set lives in this subfolder of a certificate folder.
NATIVE_SET_DIR = "native"


def native_only(evidence_mix: Mapping[str, int]) -> bool:
    """Was every calibration page a native text layer? Only such a certificate may sit in
    the native set, which reads a document only when all of its pages are native text."""
    return {kind for kind, count in evidence_mix.items() if count > 0} == {"native"}


def evidence_gap(evidence_mix: Mapping[str, int], ingested: IngestResult) -> set[str]:
    """The page kinds of this document that a calibration never saw.

    The one test of whether a certificate's population includes a document. The engine
    refuses a certificate for a document with any unseen kind, and the service picks the
    native-text certificate set for a document only when this is empty against it, so the
    choice of set and the refusal can never disagree.
    """
    kinds = {p.text_layer for p in ingested.pages} or {"unavailable"}
    return {k for k in kinds if evidence_mix.get(k, 0) == 0}


def _served(reading: Extraction) -> dict[str, Any]:
    """One call's model record for the audit trail: asked for, and reported as serving."""
    return {
        "requested": reading.model,
        "reported": reading.reported_model,
        "backend_version": reading.backend_version,
        "cached": reading.cached,
        "failed": reading.failed,
    }


def _mean_ocr_confidence(ingested: IngestResult) -> float | None:
    """Mean OCR confidence across pages that needed it, or None when none did.

    A page whose text came from OCR is weaker ground than a native text layer, and a page
    whose OCR was itself unsure is weaker still. Folding the recogniser's own confidence in
    keeps that difference visible to the score instead of flattening it.
    """
    scores = [
        p.meta["ocr_confidence"] for p in ingested.pages if "ocr_confidence" in p.meta
    ]
    return sum(scores) / len(scores) if scores else None


def signals_weak_enough_to_block(anchor: Anchor) -> bool:
    """Block acceptance when nothing but the rules is holding the field up.

    Previously this was an AND across a weak anchor *and* weak agreement, which any agreeing
    pair of readings disabled -- including on an unverifiable anchor, precisely the case the
    guard named. Two readings agreeing is documented as weak evidence, so it must not be able
    to switch off the check. The anchor alone decides.
    """
    return match_quality(anchor) < 0.4 and anchor.match_kind not in {
        "null_corroborated", "null_contradicted",
    }


def _row_evidence(
    rows: list[Any],
    tspec: Any,
    ingested: IngestResult,
    schema: DocumentSchema,
    mapper_rows: list[Any] | None,
) -> list[dict[str, Any]]:
    """Evidence about EACH row, gathered separately rather than summed.

    Every table cell used to inherit one confidence for the whole document. That is not
    merely coarse -- it is uncalibratable. A conformal bound is built from the order
    statistics of a score, and a score that takes one value per document has no order
    statistics: 300 cells at 0.71 are 300 copies of the same observation, not 300
    observations. Line items could therefore never be certified no matter how much data
    arrived.

    These four signals were chosen because each varies row by row and each fails
    differently:

    * `key_anchored` -- the row's description is findable on the page. A row that anchors
      nowhere is an invented row.
    * `cells_located` / `cells_total` -- how much of the rest of the row is on the page,
      Laplace-smoothed downstream so a one-cell row cannot score a flat 1.0.
    * `mapper_corroborated` -- the independent document-guided reading found a row with the
      same key. Strictly stronger than the old document-level row-count check, which two
      readings can satisfy while agreeing on nothing: same count, different rows.
    * `rules_ok` -- the table's own `row_rules` (`qty x unit == total`) on this row.

    None of these sees a column shift, which is the one line-item failure that leaves every
    value present, findable and self-consistent. That gap is real and is stated as such.
    """
    if not tspec.columns:
        return []
    key = tspec.columns[0]

    mapper_keys: set[Any] | None = None
    if mapper_rows is not None:
        mapper_keys = set()
        for mrow in mapper_rows:
            if isinstance(mrow, dict):
                mk = normalise(mrow.get(key.name), key.type,
                               locale=key.locale or schema.locale)
                if not isinstance(mk, Absent):
                    mapper_keys.add(mk)

    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            out.append({"key_anchored": False, "key_strength": 0.0, "cells_located": 0,
                        "cells_total": 0, "cells_strength": 0.0,
                        "mapper_corroborated": None, "rules_ok": None})
            continue

        key_anchor = anchor_value(
            row.get(key.name), ingested.pages, field_type=key.type,
            locale=key.locale or schema.locale,
            date_order=key.date_order or schema.date_order,
            enum_values=key.enum_values,
        )

        located = total = 0
        strength_sum = 0.0
        for col in tspec.columns[1:]:
            value = row.get(col.name)
            if isinstance(normalise(value), Absent):
                continue
            total += 1
            cell_anchor = anchor_value(
                value, ingested.pages, field_type=col.type,
                locale=col.locale or schema.locale,
                date_order=col.date_order or schema.date_order,
                enum_values=col.enum_values,
            )
            located += int(cell_anchor.found)
            # Strength, not a yes/no. A fuzzy hit, a value found in twelve places, and a
            # value sitting under another column's label are all `found` and all much weaker
            # evidence than an exact unique match -- `match_quality` already knows the
            # difference and the binary count was throwing it away. It also spreads the score
            # distribution, which is not cosmetic: a score whose mass piles onto a handful of
            # values fails the tie-mass gate and cannot be certified.
            strength_sum += match_quality(cell_anchor)

        corroborated: bool | None = None
        if mapper_keys is not None:
            rk = normalise(row.get(key.name), key.type, locale=key.locale or schema.locale)
            corroborated = (not isinstance(rk, Absent)) and rk in mapper_keys

        # Every non-skipped outcome counts, not only the schema-authored `row_rules`. The
        # intrinsic checks -- a `money` cell that does not parse as money, a `date` cell that
        # does not parse as a date -- are per-row evidence that costs nothing and exists even
        # for a table whose author wrote no rules at all. Skipped outcomes are excluded:
        # a rule that could not run is not a rule that passed.
        report = validate_row(row, tspec, schema)
        statuses = [o.status for o in report.outcomes if o.status != "skipped"]
        rules_ok = all(st == "pass" for st in statuses) if statuses else None

        out.append({
            "key_anchored": key_anchor.found,
            "key_strength": round(match_quality(key_anchor), 6),
            "cells_located": located,
            "cells_total": total,
            "cells_strength": round(strength_sum, 6),
            "mapper_corroborated": corroborated,
            "rules_ok": rules_ok,
        })
    return out


# How far each per-row signal is allowed to pull a row's confidence down. Multiplicative on
# purpose: two independent things going wrong on the same row should compound, and a product
# of continuously-varying factors produces the spread of distinct scores that a conformal
# bound needs and a single per-document constant can never supply.
_ROW_KEY_UNANCHORED = 0.12
_ROW_CORROBORATION = {True: 1.0, False: 0.55, None: 0.85}
_ROW_RULES = {True: 1.0, False: 0.45, None: 0.92}


def _row_confidence(evidence: dict[str, Any], *, row_count_agrees: bool | None) -> float:
    """Confidence for ONE row. See `_row_evidence` for what it can and cannot see."""
    # Interpolated from anchor STRENGTH rather than switched on a boolean, so the endpoints
    # are unchanged -- an exact key still scores 1.0, a key found nowhere still scores
    # _ROW_KEY_UNANCHORED -- while a fuzzy or ambiguously-placed key lands in between
    # instead of being rounded up to "found".
    key_strength = evidence.get("key_strength")
    if key_strength is None:  # evidence from an older run: fall back to the boolean
        key_strength = 1.0 if evidence.get("key_anchored") else 0.0
    key = _ROW_KEY_UNANCHORED + (1.0 - _ROW_KEY_UNANCHORED) * float(key_strength)

    # Smoothing here is ASYMMETRIC, and the asymmetry is the point. Add-half smoothing keeps
    # a 1-of-1 row from tying with a 9-of-9 row, which is what a conformal bound needs. But
    # it must not apply when NOTHING in the row anchored: that is not a small sample needing
    # a prior, it is the signature of a fabricated row -- descriptions copied off the page,
    # amounts invented -- and smoothing it lifted such a row to 0.40 instead of 0. An
    # adversarial regression test caught exactly that. A row with no non-key cells at all
    # scores 0.6: weak, neither confirmed nor refuted.
    total = evidence.get("cells_total", 0) or 0
    located = evidence.get("cells_located", 0) or 0
    strength = evidence.get("cells_strength")
    if strength is None:
        strength = float(located)
    if not total:
        cells = 0.6
    elif located == 0:
        cells = 0.0
    else:
        cells = (float(strength) + 0.5) / (total + 1.0)

    score = key * cells
    score *= _ROW_CORROBORATION[evidence.get("mapper_corroborated")]
    score *= _ROW_RULES[evidence.get("rules_ok")]
    if row_count_agrees is False:
        score *= 0.7
    return float(round(max(0.0, min(1.0, score)), 6))


def _competing_labels(schema: DocumentSchema, exclude: str) -> list[str]:
    """Every OTHER field's labels, so the anchor can tell whose value it just found."""
    out: list[str] = []
    for other in schema.fields:
        if other.name == exclude:
            continue
        out.extend(_field_labels(other))
    return out


def _table_confidence(result: DocumentResult, table_name: str) -> float:
    """A single confidence for a table's cells, from row-level evidence only.

    Deliberately coarse and deliberately pessimistic: the fraction of rows whose key column
    could be located, halved when the two readings disagree about the row count. It is not a
    calibrated per-cell score and is not presented as one.
    """
    payload = result.tables.get(table_name) or {}
    n_rows = payload.get("n_rows", 0) or 0
    if n_rows == 0:
        return 0.0

    # A table is exactly as trustworthy as its worst row, not as its average one: averaging
    # lets nine clean rows carry one fabricated row over the accept threshold, and it is the
    # fabricated row that the whole product exists to stop. The mean is reported alongside
    # for diagnosis, but the table-level number is the minimum.
    per_row = payload.get("row_confidence") or []
    if per_row:
        return float(round(min(per_row), 6))

    score = (payload.get("anchored_rows", 0) or 0) / n_rows

    # Fold in the non-key columns. Keys alone gave a 44%-correct table confidence 1.0,
    # because the one thing a column shift never disturbs is the key column.
    cells = payload.get("anchored_cells") or {}
    if cells.get("total"):
        score = min(score, cells["located"] / cells["total"])

    if payload.get("row_count_agrees") is False:
        score *= 0.5
    return round(max(0.0, min(1.0, score)), 6)


def _field_labels(spec: Any) -> list[str]:
    """Labels a field might be printed under: its aliases, plus a humanised name.

    Used only to corroborate an absence; never to score a value.
    """
    return [*spec.aliases, spec.name.replace("_", " ")]


def row_outcomes_from(
    result: DocumentResult, gold: dict[str, Any], schema: DocumentSchema
) -> list[Any]:
    """One outcome per table ROW -- the granularity line items are calibrated at.

    Kept out of `field_outcomes_from` deliberately. Rows describe the same predictions the
    cell outcomes already describe, so pooling the two lists would double-count every table
    in every accuracy figure the benchmark publishes.
    """
    from ledger.tables import compare_tables, table_row_outcomes

    outcomes: list[Any] = []
    for tspec in schema.tables:
        comparison = compare_tables(
            {tspec.name: (result.tables.get(tspec.name, {}) or {}).get("rows", [])},
            gold, schema,
        )[tspec.name]
        payload = result.tables.get(tspec.name) or {}
        per_row = payload.get("row_confidence") or []
        outcomes.extend(
            table_row_outcomes(
                result.doc_id, comparison, tspec, schema,
                confidence=_table_confidence(result, tspec.name),
                row_confidences={i: c for i, c in enumerate(per_row)},
            )
        )
    return outcomes


def field_outcomes_from(
    result: DocumentResult, gold: dict[str, Any], schema: DocumentSchema
) -> list[Any]:
    """Score a `DocumentResult` against ground truth, for calibration and benchmarking.

    Imported lazily by callers that need metrics; kept here because it is the one place that
    knows how a `FieldResult` maps onto a `FieldOutcome`.
    """
    from ledger.metrics import FieldOutcome
    from ledger.tables import compare_tables, table_field_outcomes

    outcomes = []
    for tspec in schema.tables:
        comparison = compare_tables(
            {tspec.name: (result.tables.get(tspec.name, {}) or {}).get("rows", [])},
            gold, schema,
        )[tspec.name]
        payload = result.tables.get(tspec.name) or {}
        per_row = payload.get("row_confidence") or []
        outcomes.extend(
            table_field_outcomes(
                result.doc_id, comparison, tspec, schema,
                confidence=_table_confidence(result, tspec.name),
                row_confidences={i: c for i, c in enumerate(per_row)},
            )
        )

    for f in result.fields:
        spec = schema.field(f.name)
        gold_value = gold.get(f.name)
        outcomes.append(
            FieldOutcome(
                doc_id=result.doc_id,
                field_name=f.name,
                predicted=f.value,
                gold=gold_value,
                correct=values_equal(
                    f.value, gold_value, spec.type,
                    locale=schema.field_locale(f.name),
                    date_order=schema.field_date_order(f.name),
                    enum_values=spec.enum_values,
                ),
                confidence=f.confidence,
                gold_present=normalise(gold_value) is not ABSENT,
                predicted_present=normalise(f.value) is not ABSENT,
                required=spec.required,
                validated=f.validated,
            )
        )
    return outcomes
