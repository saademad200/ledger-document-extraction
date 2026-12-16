"""Reporting -- the only place a number becomes publishable.

Claim discipline (ACCURACY_SPEC §7): **if it is not in a committed report file, it is not a
number -- it is a hope.** Nothing goes into the README or a client-facing artifact
unless it came from here.

Every report therefore carries the things that make it checkable rather than merely quotable:
the normalisation spec hash, the split manifest hash, model/backend/prompt versions, whether
the threshold came from a disjoint calibration split or was derived in-sample, and the
sampling-control status. A number without those is unfalsifiable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ledger.calibrate import CalibrationCertificate, GateFailure
from ledger.confidence import ConfidenceModel

__all__ = ["BenchReport", "render_markdown"]


@dataclass
class BenchReport:
    """A complete, self-describing measurement."""

    run_id: str
    corpus_name: str
    schema_id: str
    schema_version: str
    split: str
    metrics: dict[str, Any]
    normalisation_spec_hash: str
    split_manifest_hash: str
    model: str
    backend: str
    n_documents: int
    certificate: CalibrationCertificate | None = None
    # A SECOND certificate, for line-item cells. Separate because scalars and table cells are
    # separate populations; one pooled threshold is wrong for both. Either may be None while
    # the other is issued, and that asymmetry is reported rather than smoothed over.
    line_item_certificate: CalibrationCertificate | None = None
    # The fused scores of the calibration THRESHOLD split -- the exact population the scalar
    # certificate was earned on. Published beside the certificate as the drift reference
    # (`ledger.drift`), so a live batch can be checked against what the threshold actually
    # describes rather than against nothing.
    calibration_scores: list[float] = field(default_factory=list)
    # Per-field outcomes of the threshold split (doc_id, field, confidence, correct): the
    # evidence the certificate was tested on, persisted so the p-value, the design effect and
    # the threshold can be recomputed from the committed artifact alone. The validity audit
    # could not recompute the first Tier-3 certificate because these were not kept.
    calibration_outcomes: list[dict[str, Any]] = field(default_factory=list)
    # The fitted scoring model the scalar certificate is bound to. Published beside the
    # certificate as `<schema_id>.model.json`; never serialised into the report itself.
    confidence_model: ConfidenceModel | None = None
    gate_failures: list[GateFailure] = field(default_factory=list)
    cost_usd: float = 0.0
    tokens: int = 0
    wall_seconds: float = 0.0
    cache_hits: int = 0
    kill_criteria: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    sampling_control: str = "none"
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    # True when the run calibrated and stopped: no test split was read, so the report holds
    # the certificate or the refusal and nothing that measures accuracy.
    calibration_only: bool = False
    # What ran, as the calls themselves reported it: start and end (UTC), the backend versions
    # (Claude Code's, on the CLI backend), the models reported as serving, and per split how
    # many calls the transcript cache answered and how many were made live.
    run_record: dict[str, Any] = field(default_factory=dict)

    @property
    def certified(self) -> bool:
        return self.certificate is not None

    @property
    def cost_per_1000_docs(self) -> float:
        """Measured, never projected. Zero documents yields zero, not an extrapolation."""
        if self.n_documents == 0:
            return 0.0
        return (self.cost_usd / self.n_documents) * 1000

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "created_at": self.created_at,
            "corpus": self.corpus_name,
            "split": self.split,
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "n_documents": self.n_documents,
            "model": self.model,
            "backend": self.backend,
            "sampling_control": self.sampling_control,
            "normalisation_spec_hash": self.normalisation_spec_hash,
            "split_manifest_hash": self.split_manifest_hash,
            "certified": self.certified,
            "certificate": self.certificate.as_dict() if self.certificate else None,
            "certificate_id": self.certificate.certificate_id if self.certificate else None,
            "n_calibration_outcomes": len(self.calibration_outcomes),
            "calibration_outcomes": self.calibration_outcomes,
            "confidence_model_hash": (
                self.confidence_model.weights_hash() if self.confidence_model else None
            ),
            "line_item_certificate": (
                self.line_item_certificate.as_dict()
                if self.line_item_certificate else None
            ),
            "line_item_certificate_id": (
                self.line_item_certificate.certificate_id
                if self.line_item_certificate else None
            ),
            "gate_failures": [{"gate": g.gate, "detail": g.detail} for g in self.gate_failures],
            "n_calibration_scores": len(self.calibration_scores),
            "metrics": self.metrics,
            "cost_usd": round(self.cost_usd, 6),
            "cost_per_1000_docs": round(self.cost_per_1000_docs, 4),
            "tokens": self.tokens,
            "wall_seconds": round(self.wall_seconds, 2),
            "cache_hits": self.cache_hits,
            "kill_criteria": self.kill_criteria,
            "notes": self.notes,
            "calibration_only": self.calibration_only,
            "run_record": self.run_record,
        }

    def save(self, directory: str | Path) -> tuple[Path, Path]:
        out = Path(directory)
        out.mkdir(parents=True, exist_ok=True)
        json_path = out / f"{self.run_id}.json"
        md_path = out / f"{self.run_id}.md"
        json_path.write_text(json.dumps(self.as_dict(), indent=2, default=str),
                             encoding="utf-8")
        md_path.write_text(render_markdown(self), encoding="utf-8")
        return json_path, md_path


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _num(value: float | None, places: int = 4) -> str:
    return "n/a" if value is None else f"{value:.{places}f}"


def _render_line_items(report: BenchReport, lines: list[str]) -> None:
    """Line items get their own section with its own certificate, never a merged number.

    A reader shown one coverage figure assumes it covers everything the engine returned.
    Keeping the two scopes physically apart in the report is what stops that, and it is why
    an uncertified line-item block is printed loudly rather than omitted.
    """
    li = report.metrics.get("line_items")
    if not li:
        return

    cert = report.line_item_certificate
    lines.append("")
    lines.append("## Line items — certification")
    lines.append("")
    lines.append(
        f"Scored as a **separate population** from scalar fields "
        f"({li.get('n_rows_scored')} rows / {li.get('n_cells')} cells). Table cells and "
        f"header fields have error rates that differ by roughly an order of magnitude, so "
        f"one pooled threshold would be wrong for both."
    )
    lines.append("")
    lines.append(
        "The certified unit is a **row**, correct only when *every* cell in it is correct. "
        "Every cell in a row shares that row's confidence, so a per-cell bound would claim "
        "an effective sample size larger than the data by a factor of the column count — "
        "the tie-mass gate refuses exactly that, and correctly. All-or-nothing is also the "
        "claim a client can act on: a row with one wrong cell is a wrong row."
    )
    lines.append("")
    if cert is not None:
        lines.append(f"**CERTIFIED** · `{cert.certificate_id}` · tier `{cert.tier}` · "
                     f"α={cert.alpha}, δ={cert.delta}")
        lines.append("")
        lines.append("| Metric | Value | Unit |")
        lines.append("| --- | --- | --- |")
        lines.append(f"| **Rows fully correct** | {_pct(li.get('row_all_cells_correct'))} "
                     f"| rows |")
        lines.append(f"| **Coverage @ risk {cert.alpha}** | {_pct(li.get('row_coverage'))} "
                     f"| rows |")
        lines.append(f"| Observed selective risk | {_num(li.get('row_selective_risk'))} "
                     f"| rows |")
        lines.append(f"| Accept threshold | {_num(li.get('threshold'))} | score |")
        lines.append(f"| Accepted rows | {li.get('n_rows_accepted')} | rows |")
        lines.append(f"| Accepted **and wrong** | "
                     f"{li.get('n_rows_accepted_and_wrong')} | rows |")
        lines.append(f"| Cell exact match (descriptive, *not* bounded) | "
                     f"{_pct(li.get('exact_match'))} | cells |")
    else:
        lines.append("**UNCERTIFIED.** No line-item certificate was issued for this run, so "
                     "no table row can auto-accept and the figures below are descriptive "
                     "only. Scalar certification is unaffected — the two are calibrated "
                     "against separate populations on purpose.")
        lines.append("")
        for g in li.get("gate_failures", []):
            lines.append(f"- **{g.get('gate')}** — {g.get('detail')}")
        lines.append("")
        lines.append(f"Rows fully correct {_pct(li.get('row_all_cells_correct'))} "
                     f"({li.get('n_rows_scored')} rows); cell exact match "
                     f"{_pct(li.get('exact_match'))} ({li.get('n_cells')} cells).")
    lines.append("")
    lines.append(
        "> A column shift is invisible to every signal behind these numbers: shift one "
        "column by one and every value is still present, still findable on the page, and "
        "still arithmetically consistent. Row matching catches it in *scoring*; nothing "
        "catches it at *inference* time."
    )


def _render_run_record(report: BenchReport, lines: list[str]) -> None:
    rec = report.run_record
    if not rec:
        return
    lines.append("## Run record")
    lines.append("")
    lines.append("| Property | Value |")
    lines.append("|---|---|")
    lines.append(f"| Started (UTC) | {rec.get('started_at', 'n/a')} |")
    lines.append(f"| Finished (UTC) | {rec.get('finished_at', 'n/a')} |")
    versions = rec.get("backend_versions") or []
    lines.append(f"| Backend version reported | {', '.join(versions) or 'none reported'} |")
    for role, served in sorted((rec.get("reported_models") or {}).items()):
        lines.append(f"| Models reported serving the {role} | {', '.join(served) or 'none'} |")
    for split, calls in (rec.get("calls") or {}).items():
        lines.append(
            f"| Calls, {split} | {calls.get('cached', 0)} from the cache, "
            f"{calls.get('live', 0)} live |"
        )
    lines.append("")


def _render_calibration_only(report: BenchReport) -> str:
    """A calibration run's report: the certificate or the refusal, and what it rests on.

    No accuracy figure appears, because no test document was read. The test split is
    measured by a separate run, and its numbers belong to that run's report.
    """
    lines: list[str] = [
        f"# Calibration report — {report.corpus_name} (calibration split only)",
        "",
        f"`{report.run_id}` · {report.created_at}",
        "",
        "## Result",
        "",
    ]
    cert = report.certificate
    if cert is not None:
        bound = (
            f"with probability ≥ {1 - cert.delta:.0%}, at most {cert.alpha:.0%} of the "
            f"fields it auto-accepts are wrong (a finite-sample PAC bound)"
            if cert.tier == "tier3_rigorous" else
            f"at most {cert.alpha:.0%} of the fields it auto-accepts are expected to be "
            f"wrong (an expectation bound, not a PAC δ-guarantee; see docs/DECISIONS.md D-29)"
        )
        lines.append(
            f"**Certificate issued** (`{cert.certificate_id}`, {cert.tier}): {bound}. "
            f"Threshold {_num(cert.threshold)}."
        )
    else:
        lines.append("**Refused.** No certificate was issued for scalar fields.")
        if report.gate_failures:
            lines.append("")
            lines.append("Refused because:")
            lines.append("")
            for g in report.gate_failures:
                lines.append(f"- **{g.gate}** — {g.detail}")
    lines.append("")
    li = report.metrics.get("line_items")
    if li:
        line_cert = report.line_item_certificate
        if line_cert is not None:
            lines.append(
                f"Line-item rows: certificate issued (`{line_cert.certificate_id}`, "
                f"{line_cert.tier}), threshold {_num(line_cert.threshold)}."
            )
        else:
            lines.append("Line-item rows: refused.")
            for g in li.get("gate_failures", []):
                lines.append(f"- **{g['gate']}** — {g['detail']}")
        lines.append("")
    lines.append(
        "> This run read the calibration split and nothing else. It makes no accuracy claim; "
        "the test split is measured by a separate run."
    )
    lines.append("")
    if cert is not None:
        lines.append("## Calibration health")
        lines.append("")
        lines.append("| Property | Value |")
        lines.append("|---|---|")
        lines.append(f"| Tier | {cert.tier} |")
        lines.append(f"| α, δ | {cert.alpha}, {cert.delta} |")
        lines.append(f"| Effective sample size | {cert.n_effective:.0f} of "
                     f"{cert.n_calibration_fields} fields |")
        lines.append(f"| Distinct score values | {cert.distinct_score_values} |")
        lines.append(f"| Calibration documents | {cert.n_calibration_documents} |")
        lines.append(f"| Evidence mix (pages) | {cert.evidence_mix} |")
        lines.append("")
        for flag in cert.flags:
            lines.append(f"- ⚠️ {flag}")
        if cert.flags:
            lines.append("")
    _render_run_record(report, lines)
    lines.append("## Provenance")
    lines.append("")
    lines.append("| Property | Value |")
    lines.append("|---|---|")
    lines.append(f"| Corpus | `{report.corpus_name}` |")
    lines.append(f"| Documents read | {report.n_documents} |")
    lines.append(f"| Schema | `{report.schema_id}` @ `{report.schema_version}` |")
    lines.append(f"| Model | `{report.model}` |")
    lines.append(f"| Backend | `{report.backend}` |")
    lines.append(f"| Normalisation spec hash | `{report.normalisation_spec_hash}` |")
    lines.append(f"| Split manifest hash | `{report.split_manifest_hash}` |")
    lines.append(f"| Cost this run | ${report.cost_usd:.4f} |")
    lines.append(f"| Tokens | {report.tokens:,} |")
    lines.append("")
    if report.notes:
        lines.append("## Notes")
        lines.append("")
        for note in report.notes:
            lines.append(f"- {note}")
        lines.append("")
    return "\n".join(lines)


def render_markdown(report: BenchReport) -> str:
    if report.calibration_only:
        return _render_calibration_only(report)
    m = report.metrics
    lines: list[str] = []

    lines.append(f"# Accuracy report — {report.corpus_name} ({report.split})")
    lines.append("")
    lines.append(f"`{report.run_id}` · {report.created_at}")
    lines.append("")

    # --- headline ---------------------------------------------------------------------
    lines.append("## Headline")
    lines.append("")
    if report.certified and report.certificate:
        cert = report.certificate
        doc_stp = m.get("document_stp", {})
        if cert.tier == "tier3_rigorous":
            lines.append(
                f"**Certified at α={cert.alpha}, δ={cert.delta} ({cert.tier}).** "
                f"With probability ≥ {1 - cert.delta:.0%}, at most {cert.alpha:.0%} of the "
                f"auto-accepted fields are wrong — a finite-sample PAC bound."
            )
        else:
            # Tier-1 is an EXPECTATION bound (mean risk <= alpha), NOT a PAC bound. delta is
            # only the budget the two-certificate procedure ran at, not a P(risk>alpha)<=delta
            # guarantee -- say so, so this line can never be read as the PAC claim only Tier 3
            # delivers (D-29, M1).
            lines.append(
                f"**Certified at α={cert.alpha} ({cert.tier}).** "
                f"Of the fields auto-accepted, at most {cert.alpha:.0%} are *expected* to be "
                f"wrong — an expectation bound, not a PAC δ-guarantee (no Tier-3 certificate "
                f"issued; see docs/DECISIONS.md D-29)."
            )
        lines.append("")
        lines.append("| Metric | Value | Unit |")
        lines.append("|---|---|---|")
        lines.append(f"| **Field coverage @ risk** | {_pct(m.get('coverage'))} | fields |")
        lines.append(
            f"| **Document straight-through** | {_pct(doc_stp.get('stp'))} | documents |"
        )
        lines.append(f"| Observed selective risk | {_num(m.get('selective_risk'))} | — |")
        lines.append(f"| Accept threshold | {_num(cert.threshold)} | score |")
        lines.append(
            f"| Score calibration error (ECE) | {_num(m.get('expected_calibration_error'))} "
            f"| — |"
        )
        lines.append(
            f"| Silent failures (accepted but wrong docs) | "
            f"{int(doc_stp.get('n_silent_failures', 0))} | documents |"
        )
        lines.append("")
        lines.append(
            "> **The confidence score is a ranking, not a probability.** Conformal thresholding "
            "needs only that a higher score means a more likely-correct field, and the bound "
            "above holds on that basis. The expected calibration error (ECE) row says how far "
            "the score is from a probability -- and it is far enough that a `0.97` must never "
            "be read as \"97% likely correct\". Do not surface the raw score to end users as a "
            "probability."
        )
        lines.append("")
        lines.append(
            "> Field coverage and document straight-through are **different numbers**. A "
            "document goes straight through only when *every* required field is accepted "
            "**and correct**; reading field coverage as a straight-through rate overstates "
            "what a client will actually see."
        )
        if m.get("coverage_scope") == "scalar_fields_only":
            lines.append("")
            lines.append(
                f"> ⚠️ **The numbers above cover scalar fields only** "
                f"({m.get('n_certified_scope_fields')} of {m.get('n_fields')} scored "
                f"fields). Line-item cells are a separate population with a separate "
                f"certificate; see the section below. Reading this coverage figure as "
                f"covering the whole extraction would overstate the guarantee's reach."
            )
    else:
        lines.append("**UNCERTIFIED.** No calibration certificate was issued for this run.")
        lines.append("")
        if report.gate_failures:
            lines.append("Refused because:")
            lines.append("")
            for g in report.gate_failures:
                lines.append(f"- **{g.gate}** — {g.detail}")
        lines.append("")
        lines.append(
            "> An uncertified run makes no error-rate guarantee. Every extracted value is a "
            "suggestion for human review. This state is reported rather than papered over "
            "with a default threshold."
        )
    lines.append("")

    # --- accuracy ---------------------------------------------------------------------
    lines.append("## Extraction accuracy")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    lines.append(f"| Field exact match (all fields) | {_pct(m.get('field_exact_match'))} |")
    lines.append(f"| Field exact match (scalar) | {_pct(m.get('field_exact_match_scalar'))} |")
    if m.get("field_exact_match_line_item") is not None:
        lines.append(
            f"| Field exact match (line items) | {_pct(m.get('field_exact_match_line_item'))} |"
        )
    lines.append(
        f"| **False-invention rate** (on absent fields) | "
        f"{_pct(m.get('false_invention_rate'))} "
        f"(n={m.get('n_absent_gold_fields', 0)}) |"
    )
    for cls, row in sorted((m.get("false_invention_by_class") or {}).items()):
        if row["n_absent"]:
            lines.append(
                f"| &nbsp;&nbsp;↳ {cls} | {_pct(row['rate'])} "
                f"({int(row['n_invented'])} of {int(row['n_absent'])}) |"
            )
    lines.append(
        f"| Validated-but-wrong rate | "
        f"{_pct(m.get('validated_but_wrong', {}).get('rate'))} "
        f"(n={int(m.get('validated_but_wrong', {}).get('n_validated', 0))}) |"
    )
    lines.append(f"| Expected calibration error | {_num(m.get('expected_calibration_error'))} |")
    lines.append(f"| Fields scored | {m.get('n_fields', 0)} |")
    lines.append(f"| Documents | {report.n_documents} |")
    lines.append("")

    if m.get("field_exact_match_line_item") is not None:
        lines.append(
            "> Scalar fields and line-item cells are reported **separately** and never "
            "averaged. A receipt with 6 scalar fields and 30 table cells is 83% line items "
            "by count, so one number over both would describe the table and be read as "
            "describing the header."
        )
        lines.append("")

    if m.get("n_absent_gold_fields", 0) == 0:
        lines.append(
            "> ⚠️ This corpus contains **no absent fields**, so the false-invention rate is "
            "structurally unmeasurable here. The headline safety number is not supported by "
            "this run."
        )
        lines.append("")

    _render_line_items(report, lines)

    rows = m.get("line_item_rows")
    if rows:
        lines.append("## Line-item rows")
        lines.append("")
        lines.append("| Metric | Value |")
        lines.append("|---|---|")
        lines.append(f"| Gold rows | {rows.get('gold_rows', 0)} |")
        lines.append(f"| Predicted rows | {rows.get('predicted_rows', 0)} |")
        lines.append(f"| Matched | {rows.get('matched_rows', 0)} |")
        lines.append(f"| **Invented rows** | {rows.get('invented_rows', 0)} |")
        lines.append(f"| **Missed rows** | {rows.get('missed_rows', 0)} |")
        lines.append(f"| Row precision | {_pct(rows.get('row_precision'))} |")
        lines.append(f"| Row recall | {_pct(rows.get('row_recall'))} |")
        lines.append(
            f"| Documents with an exact row count | "
            f"{rows.get('documents_with_exact_row_count', 0)} of {report.n_documents} |"
        )
        lines.append("")
        lines.append(
            "> **Missed rows matter as much as invented ones.** Suppressing invented rows is "
            "easy — instruct the model to emit fewer — and it moves the invention rate the "
            "right way while quietly dropping real rows. Both are reported so that trade is "
            "visible rather than sold as a pure improvement."
        )
        lines.append("")

    # --- per field --------------------------------------------------------------------
    per_field = m.get("per_field", {})
    if per_field:
        lines.append("## Per field")
        lines.append("")
        lines.append("| Field | Precision | Recall | F1 | Support |")
        lines.append("|---|---|---|---|---|")
        for name, row in sorted(per_field.items()):
            lines.append(
                f"| `{name}` | {_pct(row['precision'])} | {_pct(row['recall'])} | "
                f"{_pct(row['f1'])} | {int(row['support'])} |"
            )
        lines.append("")

    # --- calibration health -----------------------------------------------------------
    if report.certificate:
        cert = report.certificate
        lines.append("## Calibration health")
        lines.append("")
        lines.append("| Property | Value |")
        lines.append("|---|---|")
        lines.append(f"| Tier | {cert.tier} |")
        lines.append(
            f"| Tier 1 (practical, expected risk) | τ={_num(cert.tier1_threshold)}, "
            f"coverage {_pct(cert.tier1_coverage)} |"
        )
        lines.append(
            f"| Tier 3 (rigorous, PAC) | τ={_num(cert.tier3_threshold)}, "
            f"coverage {_pct(cert.tier3_coverage)} |"
        )
        lines.append(f"| Measured design effect | {cert.design_effect:.2f} |")
        lines.append(f"| Effective sample size | {cert.n_effective:.0f} of "
                     f"{cert.n_calibration_fields} fields |")
        lines.append(f"| Distinct score values | {cert.distinct_score_values} |")
        lines.append(f"| Calibration documents | {cert.n_calibration_documents} |")
        lines.append("")
        lines.append(
            "> The gap between Tier 1 and Tier 3 coverage is the price of a real guarantee. "
            "Both are published; quoting only Tier 1 would overstate what is certified."
        )
        lines.append("")
        if cert.flags:
            for flag in cert.flags:
                lines.append(f"- ⚠️ {flag}")
            lines.append("")

    # --- cost -------------------------------------------------------------------------
    lines.append("## Cost and throughput")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    lines.append(f"| Cost / 1,000 documents | ${report.cost_per_1000_docs:.2f} |")
    lines.append(f"| Total cost this run | ${report.cost_usd:.4f} |")
    lines.append(f"| Tokens (all four usage fields) | {report.tokens:,} |")
    lines.append(f"| Wall time | {report.wall_seconds:.1f}s |")
    lines.append(f"| Cache hits | {report.cache_hits} |")
    lines.append("")
    _render_run_record(report, lines)

    # --- kill criteria ----------------------------------------------------------------
    if report.kill_criteria:
        lines.append("## Pre-registered kill criteria")
        lines.append("")
        lines.append("| # | Criterion | Observed | Status |")
        lines.append("|---|---|---|---|")
        for key, row in sorted(report.kill_criteria.items()):
            status = "🔴 TRIPPED" if row.get("tripped") else "🟢 clear"
            if row.get("observed") is None:
                status = "⚪ not evaluated"
            lines.append(
                f"| {key} | {row.get('criterion', '')} | {row.get('observed_str', 'n/a')} | "
                f"{status} |"
            )
        lines.append("")
        blockers = [
            k for k, v in report.kill_criteria.items()
            if v.get("tripped") and v.get("release_blocker")
        ]
        if blockers:
            lines.append(
                f"> 🔴 **Release blocked** by {', '.join(sorted(blockers))}. "
                f"These were registered before the first measurement."
            )
            lines.append("")

    # --- provenance -------------------------------------------------------------------
    lines.append("## Provenance")
    lines.append("")
    lines.append("| Property | Value |")
    lines.append("|---|---|")
    lines.append(f"| Corpus | `{report.corpus_name}` ({report.split} split) |")
    lines.append(f"| Schema | `{report.schema_id}` @ `{report.schema_version}` |")
    lines.append(f"| Model | `{report.model}` |")
    lines.append(f"| Backend | `{report.backend}` |")
    lines.append(f"| Normalisation spec hash | `{report.normalisation_spec_hash}` |")
    lines.append(f"| Split manifest hash | `{report.split_manifest_hash}` |")
    lines.append(f"| Threshold source | {m.get('threshold_source', 'n/a')} |")
    lines.append(f"| Sampling control | `{report.sampling_control}` |")
    lines.append("")
    lines.append(
        "> `sampling_control: none` is not an oversight. The subscription backend exposes no "
        "temperature or seed, so this run is **not** deterministic. Reproducibility comes "
        "from the content-addressed transcript cache, and saying otherwise would claim "
        "control we do not have."
    )
    lines.append("")

    if report.notes:
        lines.append("## Notes")
        lines.append("")
        for note in report.notes:
            lines.append(f"- {note}")
        lines.append("")

    return "\n".join(lines)
