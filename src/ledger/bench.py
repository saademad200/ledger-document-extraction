"""The benchmark harness -- built before the engine, and it gates every commit.

Two rules make this an instrument rather than a scoreboard:

1. **The calibration threshold never comes from the split being measured.** Score parameters
   are fitted on `cal_fit`, the threshold is chosen on the disjoint `cal_thresh`, and the
   headline is reported on `test`. A threshold derived from the data it grades is a
   description of that sample, not a guarantee about the next one.

2. **Kill criteria are evaluated mechanically**, from the pre-registered table, so a
   disappointing number cannot be quietly reinterpreted after the fact.

Runs are resumable and cached: quota is a real consumable, and a benchmark that cannot
survive an interruption will eventually be run in a hurry on partial data.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ledger.calibrate import CalibrationCertificate, GateFailure, calibrate
from ledger.confidence import ConfidenceModel, Signals
from ledger.corpus import Corpus, Document
from ledger.engine import DocumentResult, LedgerEngine, field_outcomes_from
from ledger.ingest import Ingestor
from ledger.metrics import FieldOutcome, summarise
from ledger.normalise import spec_hash
from ledger.report import BenchReport
from ledger.tables import compare_tables

if TYPE_CHECKING:
    from ledger.backends import Backend
    from ledger.schema import DocumentSchema

__all__ = ["KILL_CRITERIA", "BenchRunner", "evaluate_kill_criteria"]


# Pre-registered before the first measurement (ACCURACY_SPEC §5). Mechanical evaluation is
# the point: a criterion that requires human interpretation is a criterion that gets
# reinterpreted the moment it trips.
KILL_CRITERIA: dict[str, dict[str, Any]] = {
    "K1": {
        "criterion": "field exact match on clean native-text documents < 70%",
        "release_blocker": False,
        "metric": "field_exact_match",
        "op": "<",
        "bound": 0.70,
    },
    "K2": {
        "criterion": "certified coverage at alpha=0.05 < 0.30",
        "release_blocker": False,
        "metric": "coverage",
        "op": "<",
        "bound": 0.30,
    },
    "K3": {
        "criterion": "observed selective risk on test exceeds alpha",
        "release_blocker": True,
        "metric": "selective_risk",
        "op": ">",
        "bound": None,  # filled from alpha at evaluation time
    },
    "K4": {
        "criterion": "false-invention rate on absent fields > 5%",
        "release_blocker": True,
        "metric": "false_invention_rate",
        "op": ">",
        "bound": 0.05,
    },
    "K6": {
        "criterion": "validated-but-wrong rate > 10%",
        "release_blocker": False,
        "metric": "validated_but_wrong.rate",
        "op": ">",
        "bound": 0.10,
    },
    # K5 and K7 compare against EXTERNAL baselines, so a single benchmark run cannot evaluate
    # them. They are declared here anyway, and reported as "not evaluated by this run", so a
    # pre-registered criterion cannot quietly disappear from the table -- which is precisely
    # the failure the pre-registration exists to prevent. K5 is settled by
    # `scripts/head_to_head.py`, K7 by the published cost/1000 figure.
    "K5": {
        "criterion": "fails to beat free OCR + rules on the hard-case corpus",
        "release_blocker": False,
        "metric": "__external__head_to_head",
        "op": ">",
        "bound": None,
        "external": "scripts/head_to_head.py",
    },
    "K7": {
        "criterion": "cost/1000 docs exceeds a paid per-page OCR baseline",
        "release_blocker": False,
        "metric": "__external__cost_baseline",
        "op": ">",
        "bound": None,
        "external": "reported as cost_per_1000_docs; compare against the vendor's rate card",
    },
}


def _dig(metrics: dict[str, Any], path: str) -> Any:
    node: Any = metrics
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def evaluate_kill_criteria(
    metrics: dict[str, Any], *, alpha: float, certified: bool
) -> dict[str, dict[str, Any]]:
    """Mechanically evaluate the pre-registered table against a metric block."""
    out: dict[str, dict[str, Any]] = {}
    for key, spec in KILL_CRITERIA.items():
        if spec.get("external"):
            out[key] = {
                "criterion": spec["criterion"],
                "release_blocker": spec["release_blocker"],
                "observed": None,
                "observed_str": f"external — see {spec['external']}",
                "tripped": False,
            }
            continue
        bound = spec["bound"] if spec["bound"] is not None else alpha
        observed = _dig(metrics, spec["metric"])

        # K2 and K3 are meaningless without a certificate; reporting them as "clear" on an
        # uncertified run would read as a pass that was never actually tested.
        not_applicable = key in {"K2", "K3"} and not certified
        if observed is None or not_applicable:
            out[key] = {
                "criterion": spec["criterion"],
                "release_blocker": spec["release_blocker"],
                "observed": None,
                "observed_str": "not evaluated (uncertified run)" if not_applicable else "n/a",
                "tripped": False,
            }
            continue

        tripped = observed < bound if spec["op"] == "<" else observed > bound
        out[key] = {
            "criterion": spec["criterion"],
            "release_blocker": spec["release_blocker"],
            "observed": observed,
            "observed_str": f"{observed:.4f}",
            "bound": bound,
            "tripped": bool(tripped),
        }
    return out


@dataclass
class SplitRun:
    """Raw outcomes for one split, plus what they cost."""

    outcomes: list[FieldOutcome]
    cost_usd: float
    tokens: int
    cache_hits: int
    n_documents: int
    signals: list[Signals]
    labels: list[bool]
    evidence_mix: dict[str, int] = dataclass_field(default_factory=dict)
    row_stats: dict[str, int] = dataclass_field(default_factory=dict)


class BenchRunner:
    """Runs a schema over a corpus and produces a report that can be published."""

    def __init__(
        self,
        corpus: Corpus,
        schema: DocumentSchema,
        backend: Backend,
        *,
        hunter_model: str = "claude-sonnet-5",
        mapper_model: str = "claude-haiku-4-5",
        alpha: float = 0.05,
        delta: float = 0.05,
        use_mapper: bool = True,
        fast_path: bool = True,
        n_few_shot: int = 0,
        dpi: int = 200,
        ocr: bool = True,
        tier: str = "tier3_rigorous",
        allow_tier1: bool = False,
        concurrency: int = 4,
        progress: bool = True,
    ) -> None:
        self.corpus = corpus
        self.schema = schema
        self.backend = backend
        self.hunter_model = hunter_model
        self.mapper_model = mapper_model
        self.alpha = alpha
        self.delta = delta
        self.use_mapper = use_mapper
        self.fast_path = fast_path
        self.n_few_shot = n_few_shot
        self.dpi = dpi
        self.ocr = ocr
        self.tier = tier
        self.allow_tier1 = allow_tier1
        self.concurrency = max(1, concurrency)
        self.progress = progress

    # --- few-shot -----------------------------------------------------------------------

    def few_shot(self) -> list[Document]:
        """Examples, drawn only from `train`.

        `Corpus.few_shot_pool()` re-asserts the leakage guard, so this cannot silently start
        returning held-out documents if the split logic is ever changed.
        """
        if self.n_few_shot <= 0:
            return []
        return self.corpus.few_shot_pool()[: self.n_few_shot]

    # --- running ------------------------------------------------------------------------

    def _run_split(
        self,
        documents: Sequence[Document],
        *,
        certificate: CalibrationCertificate | None,
        confidence_model: ConfidenceModel | None,
        label: str,
    ) -> SplitRun:
        engine = LedgerEngine(
            self.schema, self.backend,
            certificate=certificate,
            confidence_model=confidence_model,
            hunter_model=self.hunter_model,
            mapper_model=self.mapper_model,
            few_shot=self.few_shot(),
            use_mapper=self.use_mapper,
            fast_path=self.fast_path,
            dpi=self.dpi,
            ocr=self.ocr,
        )

        done = 0
        total = len(documents)

        evidence_mix: dict[str, int] = {}

        def one(doc: Document) -> tuple[Document, DocumentResult] | None:
            nonlocal done
            # A fresh Ingestor per worker: it owns a temp directory for rendered pages, and
            # sharing one across threads would race on that directory.
            try:
                with Ingestor(dpi=self.dpi, ocr=self.ocr) as ing:
                    ingested = ing.ingest(doc.path)
                    for page in ingested.pages:
                        evidence_mix[page.text_layer] = \
                            evidence_mix.get(page.text_layer, 0) + 1
                    result = engine.process_ingested(ingested, doc_id=doc.doc_id)
            except Exception as exc:  # one bad file must not kill an expensive run
                print(f"    ! {doc.doc_id}: {exc}", flush=True)
                return None
            done += 1
            if self.progress:
                print(f"  [{label} {done}/{total}] {doc.doc_id}", flush=True)
            return doc, result

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            completed = list(pool.map(one, documents))

        outcomes: list[FieldOutcome] = []
        signals: list[Signals] = []
        labels: list[bool] = []
        row_stats: dict[str, int] = {}
        cost = 0.0
        tokens = 0
        cache_hits = 0

        # Re-order by the ORIGINAL document order, not completion order. Letting results
        # arrive in a race-dependent order would make the fitted model and the chosen
        # threshold depend on thread scheduling, and a run irreproducible for no reason.
        by_id = {doc.doc_id: result for doc, result in (c for c in completed if c)}
        for doc in documents:
            result = by_id.get(doc.doc_id)
            if result is None:
                continue
            cost += result.cost_usd
            tokens += result.tokens
            if result.cost_usd == 0.0 and result.fields:
                cache_hits += 1

            doc_outcomes = field_outcomes_from(result, doc.gold, self.schema)
            outcomes.extend(doc_outcomes)

            # Row-level honesty. These were computed and thrown away: invented and missed
            # ROWS never reached any report, so the one line-item failure the docstring
            # calls "the form of the failure this product exists to prevent" was invisible
            # in every published artifact.
            for tspec in self.schema.tables:
                pred_rows = (result.tables.get(tspec.name) or {}).get("rows", [])
                comparison = compare_tables(
                    {tspec.name: pred_rows}, doc.gold, self.schema
                )[tspec.name]
                row_stats["gold_rows"] = row_stats.get("gold_rows", 0) + comparison.n_gold_rows
                row_stats["predicted_rows"] = (
                    row_stats.get("predicted_rows", 0) + comparison.n_predicted_rows
                )
                row_stats["matched_rows"] = (
                    row_stats.get("matched_rows", 0) + comparison.n_matched
                )
                row_stats["invented_rows"] = (
                    row_stats.get("invented_rows", 0) + comparison.n_invented_rows
                )
                row_stats["missed_rows"] = (
                    row_stats.get("missed_rows", 0) + comparison.n_missed_rows
                )
                row_stats["documents_with_exact_row_count"] = (
                    row_stats.get("documents_with_exact_row_count", 0)
                    + int(comparison.row_count_exact)
                )

            # Only SCALAR outcomes pair with FieldResults. Table cells have no per-cell
            # signal vector -- their confidence is derived at table level -- so including
            # them here would misalign the zip and, worse, feed the confidence model
            # features that were never computed for them.
            scalar_outcomes = [o for o in doc_outcomes if o.field_class == "scalar"]
            by_name = {o.field_name: o for o in scalar_outcomes}
            for f in result.fields:
                o = by_name.get(f.name)
                if o is None:
                    continue
                signals.append(f.signals)
                labels.append(o.correct)

        return SplitRun(
            outcomes=outcomes,
            cost_usd=cost,
            tokens=tokens,
            cache_hits=cache_hits,
            n_documents=len(documents),
            signals=signals,
            labels=labels,
            evidence_mix=evidence_mix,
            row_stats=row_stats,
        )

    def fit_and_certify(
        self,
    ) -> tuple[ConfidenceModel, CalibrationCertificate | None, list[GateFailure], SplitRun]:
        """Fit the score on `cal_fit`, choose the threshold on the disjoint `cal_thresh`.

        The disjointness is the whole guarantee. Fitting the score and its threshold on the
        same fields transfers the score's optimism into the threshold -- and a small model
        barely overfits, which masks the bug rather than removing it.
        """
        fit_docs, thresh_docs = self.corpus.calibration_halves()

        if self.progress:
            print(f"calibration: fitting score on {len(fit_docs)} docs", flush=True)
        fit_run = self._run_split(
            fit_docs, certificate=None, confidence_model=None, label="cal-fit"
        )

        model = ConfidenceModel()
        if fit_run.signals and len(set(fit_run.labels)) > 1:
            model.fit(fit_run.signals, fit_run.labels)
        elif self.progress:
            print(
                "  ! calibration-fit data has a single class; keeping prior weights "
                "(the certificate will say so)",
                flush=True,
            )

        if self.progress:
            print(f"calibration: choosing threshold on {len(thresh_docs)} disjoint docs",
                  flush=True)
        thresh_run = self._run_split(
            thresh_docs, certificate=None, confidence_model=model, label="cal-thresh"
        )

        # Calibrate on SCALAR outcomes only, for two independent reasons:
        #
        # 1. Line items are outside the certified claim (they invent on a third of absent
        #    cells on CORD), so calibrating a guarantee against a field class the guarantee
        #    does not cover would be measuring the wrong population.
        # 2. Every cell in a table shares one per-document confidence, so a few hundred tied
        #    values dominate the threshold grid and collapse it -- which is exactly what the
        #    tie-mass gate fired on. Excluding them is the fix; loosening the gate would have
        #    been the bug.
        #
        # Line-item accuracy is still measured and reported in full; it is simply not what
        # the threshold is chosen against.
        scalar_thresh = [o for o in thresh_run.outcomes if o.field_class == "scalar"]
        certificate, failures = calibrate(
            scalar_thresh,
            schema_id=self.schema.id,
            schema_version=self.schema.version_hash(),
            corpus_name=self.corpus.name,
            normalisation_spec_hash=spec_hash(),
            split_manifest_hash=self.corpus.split_manifest_hash(),
            model=self.hunter_model,
            backend=getattr(self.backend, "name", "unknown"),
            alpha=self.alpha,
            delta=self.delta,
            prefer_tier=self.tier,  # type: ignore[arg-type]
            allow_tier1_fallback=self.allow_tier1,
        )
        if certificate is not None:
            certificate.evidence_mix = dict(thresh_run.evidence_mix)
        if certificate is not None and not model.fitted:
            certificate.flags.append(
                "confidence model was NOT fitted (single-class calibration data); scores come "
                "from prior weights"
            )
        return model, certificate, failures, thresh_run

    def run(self, *, split: str = "test", out_dir: str | Path = "reports") -> BenchReport:
        """Full benchmark: calibrate on held-out data, then measure the requested split."""
        started = time.monotonic()
        run_id = f"{self.corpus.name}-{split}-{uuid.uuid4().hex[:8]}"

        problems = self.corpus.verify()
        if problems:
            raise ValueError(
                "corpus failed integrity checks; no measurement is valid:\n  "
                + "\n  ".join(problems)
            )

        model, certificate, failures, _ = self.fit_and_certify()

        documents = self.corpus.split(split)  # type: ignore[arg-type]
        if self.progress:
            print(f"measuring {len(documents)} {split} documents", flush=True)
        run = self._run_split(
            documents, certificate=certificate, confidence_model=model, label=split
        )

        metrics = summarise(
            run.outcomes,
            alpha=self.alpha,
            threshold=certificate.threshold if certificate else None,
        )
        # Coverage and selective risk describe what the certificate actually covers, so they
        # are computed over scalar fields alone. Reporting a coverage figure that silently
        # included uncertified line-item cells would overstate the guarantee's reach.
        scalar_only = [o for o in run.outcomes if o.field_class == "scalar"]
        if scalar_only and len(scalar_only) != len(run.outcomes):
            scalar_metrics = summarise(
                scalar_only, alpha=self.alpha,
                threshold=certificate.threshold if certificate else None,
            )
            # Overwrite UNCONDITIONALLY, using None where the scalar-scoped summary has no
            # value. Copying only the keys that happened to be present left the rest holding
            # their all-fields values, so a run could publish `coverage: 0.0` beside
            # `n_accepted: 340` -- arithmetically impossible, and it fires exactly in the
            # case the scalar scoping exists to handle (no threshold found on the scalar set).
            for key in ("coverage", "selective_risk", "document_stp", "n_accepted",
                        "n_errors_accepted", "certified", "threshold"):
                metrics[key] = scalar_metrics.get(key)
            metrics["coverage_scope"] = "scalar_fields_only"
            metrics["n_certified_scope_fields"] = len(scalar_only)
            metrics["line_items_excluded_from_certification"] = True
        if run.row_stats:
            gold_rows = run.row_stats.get("gold_rows", 0)
            pred_rows = run.row_stats.get("predicted_rows", 0)
            matched = run.row_stats.get("matched_rows", 0)
            metrics["line_item_rows"] = dict(run.row_stats) | {
                "row_recall": round(matched / gold_rows, 4) if gold_rows else 0.0,
                "row_precision": round(matched / pred_rows, 4) if pred_rows else 0.0,
            }

        kill = evaluate_kill_criteria(
            metrics, alpha=self.alpha, certified=certificate is not None
        )

        notes: list[str] = []
        if not model.fitted:
            notes.append(
                "Confidence model kept its prior weights: calibration data did not contain "
                "both correct and incorrect fields."
            )
        if certificate is None:
            notes.append(
                "No certificate was issued, so coverage and selective-risk numbers are not "
                "guarantees. Kill criteria K2 and K3 were not evaluated."
            )

        report = BenchReport(
            run_id=run_id,
            corpus_name=self.corpus.name,
            schema_id=self.schema.id,
            schema_version=self.schema.version_hash(),
            split=split,
            metrics=metrics,
            normalisation_spec_hash=spec_hash(),
            split_manifest_hash=self.corpus.split_manifest_hash(),
            model=self.hunter_model,
            backend=getattr(self.backend, "name", "unknown"),
            n_documents=run.n_documents,
            certificate=certificate,
            gate_failures=failures,
            cost_usd=run.cost_usd,
            tokens=run.tokens,
            wall_seconds=time.monotonic() - started,
            cache_hits=run.cache_hits,
            kill_criteria=kill,
            notes=notes,
        )
        report.save(out_dir)
        return report
