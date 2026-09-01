"""Shadow Audit -- the go-to-market wedge, and the one part of the product that needs no
labels and no model calls.

A prospect hands over a batch of historical documents and a dump of what their *current* tool
or ERP posted for each one. The Shadow Audit answers a question they cannot answer themselves:
**of the values you already posted, how many can we prove were wrong -- fabricated, misplaced,
or arithmetically impossible -- against the document's own pixels?**

The reason this is cheap and honest at the same time: the three findings that matter are all
*deterministic against the page*, computed with zero model calls.

* **Invented** -- the posted value appears nowhere on any readable page. This is the failure
  the whole product exists to catch (`Anchor.is_invention_signal`), and it is the number that
  turns into dollars: a fabricated invoice total or PO number posted straight to the ledger.
* **Contradicted** -- the posted value *is* on the page, but sitting under a *different*
  field's label (`Anchor.label_conflict`): a subtotal posted as the total, a due date posted
  as the invoice date. Present, exact, and wrong.
* **Validation failure** -- the posted record fails the schema's own arithmetic
  (`subtotal + tax != total`). Self-evidently wrong without any ground truth.

Everything else is either **anchored** (the value is on the page under its own label -- no
finding) or **unverifiable** (the page had no readable text at all -- we decline to judge it
rather than guess, exactly as the engine does).

What this is NOT: a certified accuracy number. There are no labels here, so the exposure
figures are the engine's own deterministic signals about the incumbent's output, not a bound.
The report says so in its own words. The certified claim is a separate, later step that needs
the customer's labelled calibration set -- see PRODUCT.md and docs/ELEVATION_PLAN.md.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal

from ledger.anchor import anchor_value
from ledger.normalise import ABSENT, FieldType, normalise
from ledger.validate import validate

if TYPE_CHECKING:
    from ledger.ingest import IngestResult
    from ledger.schema import DocumentSchema, FieldSpec

__all__ = [
    "DocumentFindings",
    "ExposureReport",
    "FieldFinding",
    "Verdict",
    "aggregate_exposure",
    "audit_document",
    "audit_incumbent",
    "render_markdown",
]

# Ordered worst-first: an invented value is a fabrication posted to the ledger; a contradicted
# value is a real value in the wrong slot; a validation failure is an arithmetic impossibility.
Verdict = Literal["invented", "contradicted", "validation_failure", "unverifiable", "anchored"]

_EXPOSURE_VERDICTS: frozenset[str] = frozenset({"invented", "contradicted"})


def _field_labels(spec: FieldSpec) -> list[str]:
    """Labels the value might be printed under. Kept in step with the engine's own helper."""
    return [*spec.aliases, spec.name.replace("_", " ")]


def _competing_labels(schema: DocumentSchema, exclude: str) -> list[str]:
    out: list[str] = []
    for other in schema.fields:
        if other.name == exclude:
            continue
        out.extend(_field_labels(other))
    return out


@dataclass(frozen=True)
class FieldFinding:
    """One posted field, judged against the page it came from."""

    doc_id: str
    field_name: str
    posted_value: Any
    verdict: Verdict
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    detail: str = ""
    # Money at risk on this field, when the verdict is a fabrication/misplacement of a
    # money-typed value. Zero for everything else, so summing the column is meaningful.
    dollar_exposure: Decimal = Decimal(0)

    @property
    def is_exposure(self) -> bool:
        return self.verdict in _EXPOSURE_VERDICTS

    def as_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "field": self.field_name,
            "posted_value": self.posted_value,
            "verdict": self.verdict,
            "page": self.page,
            "bbox": list(self.bbox) if self.bbox else None,
            "detail": self.detail,
            "dollar_exposure": str(self.dollar_exposure),
        }


@dataclass
class DocumentFindings:
    doc_id: str
    findings: list[FieldFinding] = field(default_factory=list)
    had_readable_text: bool = True

    def exposures(self) -> list[FieldFinding]:
        return [f for f in self.findings if f.is_exposure]

    def as_dict(self) -> dict[str, Any]:
        """Serialisable form, so a 10k-document run can checkpoint per document and resume
        without re-ingesting what it already processed."""
        return {
            "doc_id": self.doc_id,
            "had_readable_text": self.had_readable_text,
            "findings": [f.as_dict() for f in self.findings],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DocumentFindings:
        from decimal import Decimal as _D
        findings = [
            FieldFinding(
                doc_id=f["doc_id"], field_name=f["field"], posted_value=f["posted_value"],
                verdict=f["verdict"], page=f.get("page"),
                bbox=tuple(f["bbox"]) if f.get("bbox") else None,
                detail=f.get("detail", ""),
                dollar_exposure=_D(str(f.get("dollar_exposure", "0"))),
            )
            for f in d.get("findings", [])
        ]
        return cls(doc_id=d["doc_id"], findings=findings,
                   had_readable_text=d.get("had_readable_text", True))


def _money_exposure(posted: Any, spec: FieldSpec, schema: DocumentSchema) -> Decimal:
    """The magnitude at stake, for money-typed fields only. A wrong vendor name is a finding
    but not a dollar figure; a wrong total is both."""
    if spec.type is not FieldType.MONEY:
        return Decimal(0)
    val = normalise(posted, FieldType.MONEY, locale=spec.locale or schema.locale)
    return abs(val) if isinstance(val, Decimal) else Decimal(0)


def audit_document(
    ingested: IngestResult,
    posted: Any,  # untrusted: a prospect's dump may map a doc to a list/str/null, not a dict
    schema: DocumentSchema,
    *,
    doc_id: str | None = None,
) -> DocumentFindings:
    """Judge one incumbent record against one ingested document. No model calls.

    Every scalar field the incumbent posted is anchored against the page exactly as the engine
    anchors its own extractions -- same labels, same competing labels -- so a "contradicted"
    verdict here means the same thing it means in production: the value sits under someone
    else's label.
    """
    did = doc_id or getattr(ingested, "doc_id", None) or "doc"
    readable = any(p.has_text for p in ingested.pages)
    # Whether an "invented" verdict can be TRUSTED on this document. On a native text layer,
    # a value that anchors nowhere really is absent -- proven: on native PDFs this audit
    # produces zero false inventions. On an OCR'd scan it is not safe: OCR mangles printed
    # totals, dates and currency, so a value that is genuinely on the page can fail to match
    # the garbled OCR text and look "invented". A wedge that tells a prospect "you fabricated
    # this total" when the scan was just noisy is precisely the confident-wrong failure this
    # product exists to prevent -- so on non-native pages an unmatched value is reported as
    # UNVERIFIABLE, not invented. Contradiction (a positive match under another label) and
    # validation failures (arithmetic) do not depend on this and are trusted regardless.
    invention_trustworthy = ingested.native_text_available
    out = DocumentFindings(doc_id=did, had_readable_text=readable)

    # A prospect's dump is messy: one document may map to a list, a bare string, or an explicit
    # null. A single bad record must not abort the audit of the other 9,999 -- record it as
    # unparseable and move on, rather than raising on `.items()`.
    if not isinstance(posted, dict):
        out.findings.append(FieldFinding(
            doc_id=did, field_name="<record>", posted_value=posted,
            verdict="unverifiable",
            detail=f"incumbent record is not a field map ({type(posted).__name__}); skipped"))
        return out

    known = {f.name for f in schema.fields}
    for name, value in posted.items():
        if name not in known:
            continue  # incumbent posted a field this schema does not model; skip, don't guess
        spec = schema.field(name)
        if isinstance(normalise(value), type(ABSENT)) or value in (None, ""):
            continue  # the incumbent posted nothing here; absence is not exposure

        anchor = anchor_value(
            value, ingested.pages, field_type=spec.type,
            locale=spec.locale or schema.locale,
            date_order=spec.date_order or schema.date_order,
            enum_values=spec.enum_values,
            labels=_field_labels(spec),
            competing_labels=_competing_labels(schema, name),
        )

        if anchor.label_conflict is not None:
            verdict: Verdict = "contradicted"
            detail = f"posted under {name!r} but sits under the {anchor.label_conflict!r} label"
        elif anchor.match_kind == "no_text":
            verdict = "unverifiable"
            detail = "no readable text on the page; declined to judge"
        elif anchor.is_invention_signal:
            if invention_trustworthy:
                verdict = "invented"
                detail = "value appears nowhere on any readable page"
            else:
                verdict = "unverifiable"
                detail = ("not found in the OCR text, but the page is a scan (no native text "
                          "layer) so this may be an OCR misread rather than a fabrication")
        else:
            verdict = "anchored"
            detail = f"found on the page ({anchor.match_kind})"

        exposure = (
            _money_exposure(value, spec, schema) if verdict in _EXPOSURE_VERDICTS
            else Decimal(0)
        )
        out.findings.append(FieldFinding(
            doc_id=did, field_name=name, posted_value=value, verdict=verdict,
            page=anchor.page_number, bbox=anchor.bbox, detail=detail,
            dollar_exposure=exposure,
        ))

    # Arithmetic the posted record fails on its own terms -- no page needed.
    report = validate(posted, schema)
    for outcome in report.outcomes:
        if outcome.status == "fail" and outcome.severity == "error":
            out.findings.append(FieldFinding(
                doc_id=did, field_name=",".join(outcome.fields) or outcome.rule_name,
                posted_value=None, verdict="validation_failure",
                detail=f"rule {outcome.rule_name!r} failed: {outcome.detail}",
            ))
    return out


@dataclass
class ExposureReport:
    """The deliverable. Counts, dollars, and citable examples -- framed as exposure, never as
    a certified accuracy number, because there are no labels behind it."""

    corpus_name: str
    schema_id: str
    normalisation_spec_hash: str
    n_documents: int = 0
    n_fields_examined: int = 0
    verdict_counts: dict[str, int] = field(default_factory=dict)
    # Sum over documents of the LARGEST exposed money value on each -- never a sum of every
    # exposed money field, which would double-count overlapping subtotal/tax/total on one doc.
    dollar_exposure: Decimal = Decimal(0)
    n_docs_with_exposure: int = 0
    n_unreadable_docs: int = 0
    examples: list[dict[str, Any]] = field(default_factory=list)

    @property
    def exposure_rate(self) -> float:
        """Fraction of examined fields that are a provable fabrication or misplacement."""
        n = self.n_fields_examined
        exposed = self.verdict_counts.get("invented", 0) + self.verdict_counts.get(
            "contradicted", 0)
        return exposed / n if n else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "corpus": self.corpus_name,
            "schema_id": self.schema_id,
            "normalisation_spec_hash": self.normalisation_spec_hash,
            "n_documents": self.n_documents,
            "n_fields_examined": self.n_fields_examined,
            "verdict_counts": dict(self.verdict_counts),
            "exposure_rate": round(self.exposure_rate, 4),
            "dollar_exposure": str(self.dollar_exposure),
            "n_docs_with_exposure": self.n_docs_with_exposure,
            "n_unreadable_docs": self.n_unreadable_docs,
            "examples": self.examples,
            "disclaimer": (
                "These are the engine's deterministic signals about the incumbent's posted "
                "values (anchored against the page, zero model calls). They are an EXPOSURE "
                "estimate, not a certified accuracy bound -- certification needs a labelled "
                "calibration set. See docs/ELEVATION_PLAN.md."
            ),
        }


def audit_incumbent(
    documents: list[tuple[IngestResult, Any]],
    schema: DocumentSchema,
    *,
    corpus_name: str,
    max_examples_per_verdict: int = 8,
) -> ExposureReport:
    """Aggregate `audit_document` across a batch into a single exposure report.

    Takes already-ingested documents paired with the incumbent's posted record for each, so
    the caller controls ingestion (and its cost). Ingestion is the only expensive step, and it
    is local -- OCR/rasterisation, never a model call.
    """
    return aggregate_exposure(
        (audit_document(ingested, posted, schema) for ingested, posted in documents),
        schema, corpus_name=corpus_name, max_examples_per_verdict=max_examples_per_verdict,
    )


def aggregate_exposure(
    doc_findings: Iterable[DocumentFindings],
    schema: DocumentSchema,
    *,
    corpus_name: str,
    max_examples_per_verdict: int = 8,
) -> ExposureReport:
    """Roll per-document findings into one report. Split out from `audit_incumbent` so a
    resumable 10k-document run can checkpoint each `DocumentFindings` to disk and aggregate the
    reloaded ones — identical arithmetic whether the findings were just computed or replayed
    from a checkpoint."""
    from ledger.normalise import spec_hash

    report = ExposureReport(
        corpus_name=corpus_name,
        schema_id=schema.id,
        normalisation_spec_hash=spec_hash(),
    )
    counts: Counter[str] = Counter()
    examples_by_verdict: dict[str, list[dict[str, Any]]] = {}

    for findings in doc_findings:
        report.n_documents += 1
        if not findings.had_readable_text:
            report.n_unreadable_docs += 1
        doc_has_exposure = False
        doc_max_exposure = Decimal(0)  # see below: per-document, NOT a naive field sum
        for f in findings.findings:
            counts[f.verdict] += 1
            if f.verdict != "validation_failure":
                report.n_fields_examined += 1
            if f.is_exposure:
                # Money at risk is aggregated as the LARGEST exposed money field PER DOCUMENT,
                # then summed across documents -- never the sum of every exposed money field.
                # On one invoice subtotal + tax + total + cash + change are overlapping views
                # of the SAME transaction; summing them multiplies a single document's real
                # exposure and produces a headline a prospect falsifies by checking one doc.
                # The largest exposed amount (usually the total) is the honest per-document
                # figure.
                doc_max_exposure = max(doc_max_exposure, f.dollar_exposure)
                doc_has_exposure = True
                bucket = examples_by_verdict.setdefault(f.verdict, [])
                if len(bucket) < max_examples_per_verdict:
                    bucket.append(f.as_dict())
            elif f.verdict == "validation_failure":
                bucket = examples_by_verdict.setdefault(f.verdict, [])
                if len(bucket) < max_examples_per_verdict:
                    bucket.append(f.as_dict())
        if doc_has_exposure:
            report.n_docs_with_exposure += 1
            report.dollar_exposure += doc_max_exposure

    report.verdict_counts = dict(counts)
    report.examples = [e for bucket in examples_by_verdict.values() for e in bucket]
    return report


def render_markdown(report: ExposureReport) -> str:
    lines: list[str] = []
    c = report.verdict_counts
    lines.append(f"# Shadow Audit — {report.corpus_name}")
    lines.append("")
    lines.append(
        f"Examined **{report.n_fields_examined} posted fields** across "
        f"**{report.n_documents} documents**, judged against each document's own pixels with "
        f"zero model calls."
    )
    lines.append("")
    lines.append("| Verdict | Count | What it means |")
    lines.append("|---|---|---|")
    rows = [
        ("🔴 **Invented**", c.get("invented", 0), "posted value is on no page — a fabrication"),
        ("🟠 **Contradicted**", c.get("contradicted", 0),
         "real value posted under the wrong field"),
        ("🟠 **Validation failure**", c.get("validation_failure", 0),
         "the posted numbers don't reconcile"),
        ("⚪ Unverifiable", c.get("unverifiable", 0),
         "couldn't verify (blank page, or a scan with no native text layer)"),
        ("🟢 Anchored", c.get("anchored", 0), "found on the page under its own label"),
    ]
    for label, n, meaning in rows:
        lines.append(f"| {label} | {n} | {meaning} |")
    lines.append("")
    lines.append(
        f"**Exposure rate: {report.exposure_rate * 100:.1f}%** of examined fields are a "
        f"provable fabrication or misplacement, across **{report.n_docs_with_exposure} of "
        f"{report.n_documents} documents**."
    )
    if report.dollar_exposure > 0:
        lines.append("")
        lines.append(
            f"**Money at risk: {report.dollar_exposure:,}** — the largest exposed money value "
            f"on each affected document, summed. Not a net-loss figure, and deliberately NOT a "
            f"sum of every exposed money field (subtotal, tax and total on one invoice overlap)."
        )
    lines.append("")
    lines.append(
        "> **This is an exposure estimate, not a certified accuracy number.** It is computed "
        "from the engine's own deterministic anchoring signals against the incumbent's posted "
        "values — no labels, no bound. A certified error rate on your ongoing flow is a "
        "separate step that needs a labelled calibration set (~200 documents)."
    )
    if report.examples:
        lines.append("")
        lines.append("## Examples (each citable to a page)")
        lines.append("")
        for e in report.examples[:20]:
            loc = f"p{e['page']}" if e.get("page") else "—"
            lines.append(
                f"- **{e['verdict']}** · `{e['doc_id']}` · {e['field']} = "
                f"`{e['posted_value']}` ({loc}) — {e['detail']}"
            )
    return "\n".join(lines)
