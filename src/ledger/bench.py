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

import threading
import time
import uuid
from collections.abc import Sequence
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ledger.backends import UsageLimitError, ocr_cache_dir
from ledger.calibrate import CalibrationCertificate, GateFailure, calibrate
from ledger.confidence import ConfidenceModel, Signals
from ledger.corpus import Corpus, Document
from ledger.engine import (
    DocumentResult,
    LedgerEngine,
    field_outcomes_from,
    row_outcomes_from,
)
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
    # K8 is STRICTER than K4, not a narrowing of it. K4 stays exactly as pre-registered --
    # a criterion rewritten the moment it trips is not a criterion -- but the aggregate it
    # reads has a real hole: pooling a passing population with a failing one produces a
    # passing number. On CORD, scalar invention is 1.4% and line-item invention is 5.5%; the
    # pooled 3.4% clears a 5% bound that one of its two halves plainly fails. Adding scalar
    # fields to a schema could extinguish a line-item invention problem arithmetically.
    #
    # So K8 asks the same question per field class and trips on the worst. It can only ever
    # make release harder, which is what stops it being goalpost-moving.
    "K8": {
        "criterion": "false-invention rate > 5% in ANY field class (K4 per class)",
        "release_blocker": True,
        "metric": "__per_class__false_invention_by_class",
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

        metric_path = str(spec["metric"])
        if metric_path.startswith("__per_class__"):
            by_class = _dig(metrics, metric_path.removeprefix("__per_class__")) or {}
            # Only classes that actually have absent fields to measure. A class with zero
            # absent cells cannot exhibit the failure and must not be reported as clearing it.
            measurable = {
                name: block for name, block in by_class.items()
                if isinstance(block, dict) and (block.get("n_absent") or 0) > 0
            }
            if not measurable:
                out[key] = {
                    "criterion": spec["criterion"],
                    "release_blocker": spec["release_blocker"],
                    "observed": None,
                    "observed_str": "n/a — no absent fields in any class",
                    "tripped": False,
                }
                continue
            worst_name = max(measurable, key=lambda n: measurable[n].get("rate", 0.0))
            worst = measurable[worst_name]
            observed = worst.get("rate", 0.0)
            out[key] = {
                "criterion": spec["criterion"],
                "release_blocker": spec["release_blocker"],
                "observed": observed,
                "observed_str": (
                    f"{observed:.4f} ({worst_name}: "
                    f"{int(worst.get('n_invented', 0))} of {int(worst.get('n_absent', 0))})"
                ),
                "bound": bound,
                "worst_class": worst_name,
                "per_class": {
                    n: round(b.get("rate", 0.0), 4) for n, b in sorted(measurable.items())
                },
                "tripped": bool(observed > bound),
            }
            continue

        observed = _dig(metrics, metric_path)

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


class BenchStopped(RuntimeError):
    """A run stopped before every document was read: nothing from it may be published.

    Raised when a document could not be processed, or when the backend gave no answer to a
    call (a timeout, an error the CLI or the API reported, a usage-limit refusal). Scoring
    such a document as a wrong reading would put an outage into the certificate; dropping it
    would calibrate on whichever documents happened to succeed. The run stops instead, with
    no report and no certificate, and a later run replays every answered call from the
    transcript cache.
    """

    def __init__(self, doc_id: str, cause: BaseException) -> None:
        self.doc_id = doc_id
        self.cause = cause
        super().__init__(f"{doc_id}: {cause}")

    @property
    def usage_limit(self) -> bool:
        return isinstance(self.cause, UsageLimitError)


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
    # (doc_id, field_name) for each entry of `signals`, so a re-scoring step can pair a signal
    # with its outcome by KEY rather than by list position.
    signal_keys: list[tuple[str, str]] = dataclass_field(default_factory=list)
    evidence_mix: dict[str, int] = dataclass_field(default_factory=dict)
    row_stats: dict[str, int] = dataclass_field(default_factory=dict)
    # Row-granularity outcomes, kept OUT of `outcomes` because they describe the same
    # predictions the cell outcomes do -- pooling them would double-count every table in
    # every accuracy figure the benchmark publishes.
    row_outcomes: list[FieldOutcome] = dataclass_field(default_factory=list)
    # The engine's extraction configuration (what a certificate issued from this run binds).
    configuration: dict[str, Any] = dataclass_field(default_factory=dict)
    # Per role: the model ids the backend reported serving successful calls, and how many
    # successful calls reported none (transcripts cached before the report was recorded).
    reported_models: dict[str, set[str]] = dataclass_field(default_factory=dict)
    unreported_calls: dict[str, int] = dataclass_field(default_factory=dict)
    successful_calls: dict[str, int] = dataclass_field(default_factory=dict)
    # Every model call the split made, answered from the transcript cache or made live, and
    # the backend versions the calls reported (Claude Code's, on the CLI backend).
    cached_calls: int = 0
    live_calls: int = 0
    backend_versions: set[str] = dataclass_field(default_factory=set)


def _served_models_flags(runs: Sequence[SplitRun]) -> tuple[dict[str, list[str]], list[str]]:
    """What the calibration calls say about the models that served them, and the caveats.

    Pooled over every split the certificate was built from (the scoring model is fitted on
    one, the threshold chosen on the other): any model that contributed to it is one the
    certificate describes. A role whose calls reported nothing at all gets no pinned ids,
    and a flag saying the certificate binds only the requested id.
    """
    roles = sorted({r for run in runs for r in run.successful_calls})
    pinned: dict[str, list[str]] = {}
    flags: list[str] = []
    for role in roles:
        seen = sorted({m for run in runs for m in run.reported_models.get(role, set())})
        unreported = sum(run.unreported_calls.get(role, 0) for run in runs)
        total = sum(run.successful_calls.get(role, 0) for run in runs)
        if seen:
            pinned[role] = seen
        if len(seen) > 1:
            flags.append(
                f"calibration {role} calls were served by more than one model "
                f"({', '.join(seen)}); the threshold describes their mixture"
            )
        if unreported:
            flags.append(
                f"{unreported} of {total} successful calibration {role} calls did not report "
                f"which model served them (transcripts cached before Ledger 0.1.1 recorded "
                f"only the requested id)"
                + (
                    "; this certificate therefore binds the requested model id only and "
                    "cannot pin the served model"
                    if not seen else ""
                )
            )
    return pinned, flags


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _run_record(started_at: str, runs: Sequence[tuple[str, SplitRun]]) -> dict[str, Any]:
    """What ran, from the calls' own reports: dates, backend versions, served models, and
    per split the calls the cache answered against the calls made live."""
    versions: set[str] = set()
    reported: dict[str, set[str]] = {}
    for _, split_run in runs:
        versions |= split_run.backend_versions
        for role, ids in split_run.reported_models.items():
            reported.setdefault(role, set()).update(ids)
    calibration_mix: dict[str, int] = {}
    for label, split_run in runs:
        if label.startswith("cal-"):
            for kind, count in split_run.evidence_mix.items():
                calibration_mix[kind] = calibration_mix.get(kind, 0) + count
    return {
        "started_at": started_at,
        "finished_at": _now(),
        # Pages by text layer across both calibration splits. Publishing reads it to keep a
        # native-text calibration out of the default certificate folder, and the reverse.
        "calibration_evidence_mix": dict(sorted(calibration_mix.items())),
        "backend_versions": sorted(versions),
        "reported_models": {role: sorted(ids) for role, ids in sorted(reported.items())},
        "calls": {
            label: {"cached": split_run.cached_calls, "live": split_run.live_calls}
            for label, split_run in runs
        },
    }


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
        # The two calibration splits of the last `fit_and_certify`, for the run record.
        self.calibration_runs: list[tuple[str, SplitRun]] = []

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
        table_certificate: CalibrationCertificate | None = None,
    ) -> SplitRun:
        engine = LedgerEngine(
            self.schema, self.backend,
            certificate=certificate,
            table_certificate=table_certificate,
            confidence_model=confidence_model,
            hunter_model=self.hunter_model,
            mapper_model=self.mapper_model,
            few_shot=self.few_shot(),
            use_mapper=self.use_mapper,
            fast_path=self.fast_path,
            dpi=self.dpi,
            ocr=self.ocr,
            raise_backend_errors=True,
        )

        done = 0
        total = len(documents)
        stop = threading.Event()

        evidence_mix: dict[str, int] = {}
        reported_models: dict[str, set[str]] = {}
        unreported_calls: dict[str, int] = {}
        successful_calls: dict[str, int] = {}

        def one(doc: Document) -> tuple[Document, DocumentResult] | None:
            nonlocal done
            if stop.is_set():
                return None  # another document already stopped the run
            # A fresh Ingestor per worker: it owns a temp directory for rendered pages, and
            # sharing one across threads would race on that directory.
            try:
                with Ingestor(dpi=self.dpi, ocr=self.ocr,
                              ocr_cache_dir=ocr_cache_dir(engine.backend)) as ing:
                    ingested = ing.ingest(doc.path)
                    result = engine.process_ingested(ingested, doc_id=doc.doc_id)
            except Exception as exc:
                stop.set()
                raise BenchStopped(doc.doc_id, exc) from exc
            for page in ingested.pages:
                evidence_mix[page.text_layer] = evidence_mix.get(page.text_layer, 0) + 1
            done += 1
            if self.progress:
                print(f"  [{label} {done}/{total}] {doc.doc_id}", flush=True)
            return doc, result

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            futures = [pool.submit(one, doc) for doc in documents]
            wait(futures, return_when=FIRST_EXCEPTION)
            if stop.is_set():
                for future in futures:
                    future.cancel()
        # Leaving the pool waited for the documents already being read. The first stop in
        # document order is the one reported; a usage-limit refusal is preferred, because
        # it tells the operator when the run can resume.
        stops = [
            exc for f in futures
            if not f.cancelled() and isinstance(exc := f.exception(), BenchStopped)
        ]
        if stops:
            raise next((e for e in stops if e.usage_limit), stops[0])
        completed = [f.result() for f in futures]

        outcomes: list[FieldOutcome] = []
        signals: list[Signals] = []
        labels: list[bool] = []
        signal_keys: list[tuple[str, str]] = []
        row_stats: dict[str, int] = {}
        row_outcomes: list[FieldOutcome] = []
        cost = 0.0
        tokens = 0
        cache_hits = 0
        cached_calls = 0
        live_calls = 0
        backend_versions: set[str] = set()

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
            for role, served in result.models.items():
                if not served:
                    continue
                if served.get("cached"):
                    cached_calls += 1
                else:
                    live_calls += 1
                if served.get("backend_version"):
                    backend_versions.add(str(served["backend_version"]))
                if served.get("failed"):
                    continue
                successful_calls[role] = successful_calls.get(role, 0) + 1
                if served.get("reported"):
                    reported_models.setdefault(role, set()).add(served["reported"])
                else:
                    unreported_calls[role] = unreported_calls.get(role, 0) + 1

            doc_outcomes = field_outcomes_from(result, doc.gold, self.schema)
            outcomes.extend(doc_outcomes)
            row_outcomes.extend(row_outcomes_from(result, doc.gold, self.schema))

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
                signal_keys.append((result.doc_id, f.name))

        return SplitRun(
            outcomes=outcomes,
            cost_usd=cost,
            tokens=tokens,
            cache_hits=cache_hits,
            n_documents=len(documents),
            signals=signals,
            labels=labels,
            signal_keys=signal_keys,
            evidence_mix=evidence_mix,
            row_stats=row_stats,
            row_outcomes=row_outcomes,
            configuration=dict(engine.configuration),
            reported_models=reported_models,
            unreported_calls=unreported_calls,
            successful_calls=successful_calls,
            cached_calls=cached_calls,
            live_calls=live_calls,
            backend_versions=backend_versions,
        )

    def fit_and_certify(
        self,
    ) -> tuple[
        ConfidenceModel,
        CalibrationCertificate | None,
        list[GateFailure],
        SplitRun,
        CalibrationCertificate | None,
        list[GateFailure],
    ]:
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

        # Re-score the FIT split with the fitted model. Learn-then-Test (D-29) pre-selects
        # the Tier-3 threshold on this split and tests it once on the disjoint thresh split, so
        # both must be on the SAME score. `fit_run` was scored with prior weights (the model did
        # not exist yet); recomputing with `model.score` puts it on the fitted scale. This is
        # in-sample for the model, which can only cost power (an over-optimistic fit split
        # picks a threshold the thresh split then fails to certify) -- it cannot make an issued
        # bound invalid, because the test itself never touches fit-split labels.
        from dataclasses import replace as _replace

        # Pair each signal with its outcome by (doc_id, field_name) KEY, never by list position:
        # positional zip silently mis-scores every field after any skipped one.
        sig_by_key = dict(zip(fit_run.signal_keys, fit_run.signals, strict=True))
        fit_rescored = [
            _replace(o, confidence=model.score(sig_by_key[(o.doc_id, o.field_name)]))
            for o in fit_run.outcomes
            if o.field_class == "scalar" and (o.doc_id, o.field_name) in sig_by_key
        ]

        if self.progress:
            print(f"calibration: choosing threshold on {len(thresh_docs)} disjoint docs",
                  flush=True)
        thresh_run = self._run_split(
            thresh_docs, certificate=None, confidence_model=model, label="cal-thresh"
        )
        self.calibration_runs = [("cal-fit", fit_run), ("cal-thresh", thresh_run)]

        # TWO certificates, never one pooled over both field classes.
        #
        # Scalars and line-item cells are different populations with error rates that differ
        # by roughly an order of magnitude on CORD. Pooling them produces a single threshold
        # that is too lax for one and too strict for the other, and -- worse -- a headline
        # coverage number that means nothing for either. So the threshold is chosen twice,
        # against each population separately, and each certificate states its own scope.
        #
        # Line items were previously excluded from certification entirely. That was correct
        # at the time for a reason that no longer holds: every cell in a table shared one
        # per-document confidence, so a few hundred tied values dominated the threshold grid
        # and collapsed it, which is what the tie-mass gate fired on. Per-row confidence
        # (D-23) gives table cells a score that actually varies, so the population is now
        # calibratable. If it still fails a gate, it fails honestly and reports UNCERTIFIED
        # for line items while scalars certify -- which is the correct outcome, not a bug.
        # MULTIPLICITY. Two certifications are attempted against the same threshold split.
        # Each is individually valid at delta for its own population -- the two sets of
        # outcomes are disjoint -- but `straight_through` requires BOTH to hold, and by the
        # union bound that joint claim is only valid at 2*delta. Since the headline product
        # claim is the joint one, each certificate is calibrated at delta/2 so the joint
        # guarantee holds at the delta the user asked for.
        #
        # The split is decided by whether line items are ATTEMPTED, never by whether they
        # succeeded. Choosing the correction after seeing which certification passed is
        # selective inference, and it invalidates exactly the bound it appears to protect.
        # The price is real -- a slightly stricter threshold for scalars than a single-
        # certificate run would use -- and it is paid rather than argued away.
        line_thresh_probe = list(thresh_run.row_outcomes)
        n_attempted = 2 if line_thresh_probe else 1
        per_cert_delta = self.delta / n_attempted

        # Both splits ran one engine configuration -- the score was fitted under the same
        # one the threshold is chosen under -- or the certificate would describe neither.
        if fit_run.configuration != thresh_run.configuration:
            raise RuntimeError(
                "calibration splits ran under different extraction configurations; no "
                "certificate can describe both"
            )
        served_models, served_flags = _served_models_flags([fit_run, thresh_run])

        def _certify(
            outcomes: list[FieldOutcome], scope: str,
            fit_outcomes: list[FieldOutcome] | None = None,
        ) -> tuple[CalibrationCertificate | None, list[GateFailure]]:
            cert, fails = calibrate(
                outcomes,
                fit_outcomes=fit_outcomes,
                schema_id=self.schema.id,
                schema_version=self.schema.version_hash(),
                corpus_name=self.corpus.name,
                normalisation_spec_hash=spec_hash(),
                split_manifest_hash=self.corpus.split_manifest_hash(),
                model=self.hunter_model,
                backend=getattr(self.backend, "name", "unknown"),
                alpha=self.alpha,
                delta=per_cert_delta,
                prefer_tier=self.tier,  # type: ignore[arg-type]
                allow_tier1_fallback=self.allow_tier1,
            )
            if cert is not None:
                cert.evidence_mix = dict(thresh_run.evidence_mix)
                cert.scope = scope
                cert.binding = dict(thresh_run.configuration)
                cert.reported_models = {k: list(v) for k, v in served_models.items()}
                if scope == "scalar_fields":
                    # Row confidences are a fixed formula; scalar confidences come from the
                    # fitted model, so only the scalar certificate is bound to its weights.
                    cert.confidence_model_hash = model.weights_hash()
                if n_attempted > 1:
                    cert.flags.append(
                        f"delta split {n_attempted} ways (Bonferroni) because {n_attempted} "
                        f"certifications were attempted on the same calibration split; this "
                        f"certificate holds at delta={per_cert_delta}, and the joint claim "
                        f"across both holds at delta={self.delta}"
                    )
                if not model.fitted:
                    cert.flags.append(
                        "confidence model was NOT fitted (single-class calibration data); "
                        "scores come from prior weights"
                    )
                # Last, so a re-issued certificate keeps its earlier flags in their order.
                cert.flags.extend(served_flags)
            return cert, fails

        scalar_thresh = [o for o in thresh_run.outcomes if o.field_class == "scalar"]
        certificate, failures = _certify(scalar_thresh, "scalar_fields",
                                         fit_outcomes=fit_rescored)

        line_thresh = line_thresh_probe
        line_certificate: CalibrationCertificate | None = None
        line_failures: list[GateFailure] = []
        if line_thresh:
            # Row confidences come from per-row evidence, not the fitted model, so the fit
            # split's row outcomes are already on the same scale -- no re-scoring needed.
            line_certificate, line_failures = _certify(
                line_thresh, "line_item_rows", fit_outcomes=list(fit_run.row_outcomes))

        return model, certificate, failures, thresh_run, line_certificate, line_failures

    def _verify_corpus(self) -> None:
        problems = self.corpus.verify()
        if problems:
            raise ValueError(
                "corpus failed integrity checks; no measurement is valid:\n  "
                + "\n  ".join(problems)
            )

    @staticmethod
    def _calibration_evidence(
        thresh_run: SplitRun,
    ) -> tuple[list[float], list[dict[str, Any]]]:
        # The drift reference: scalar fused scores of the calibration threshold split. This is
        # the population the scalar certificate describes, so it is what a live batch must be
        # compared to (ledger.drift). Sorted so the artifact is deterministic.
        scores = sorted(
            o.confidence for o in thresh_run.outcomes if o.field_class == "scalar"
        )
        outcomes = [
            {"doc_id": o.doc_id, "field": o.field_name, "confidence": round(o.confidence, 6),
             "correct": bool(o.correct)}
            for o in thresh_run.outcomes if o.field_class == "scalar"
        ]
        return scores, outcomes

    def calibrate(self, *, out_dir: str | Path = "reports") -> BenchReport:
        """Calibrate and stop: issue or refuse the certificates, and read no test document.

        The certificates are exactly the ones `run` would issue, because `run` calibrates by
        this same `fit_and_certify`. Only the measurement of a split is left out, so the
        report carries the certificate or the refusal and no accuracy figure.
        """
        started = time.monotonic()
        started_at = _now()
        run_id = f"{self.corpus.name}-calibration-{uuid.uuid4().hex[:8]}"
        self._verify_corpus()

        (model, certificate, failures, thresh_run,
         line_certificate, line_failures) = self.fit_and_certify()
        calibration_scores, calibration_outcomes = self._calibration_evidence(thresh_run)
        runs = self.calibration_runs

        metrics: dict[str, Any] = {"calibration_only": True}
        if thresh_run.row_outcomes:
            metrics["line_items"] = {
                "certified": line_certificate is not None,
                "certificate_id": (
                    line_certificate.certificate_id if line_certificate else None
                ),
                "gate_failures": [{"gate": f.gate, "detail": f.detail}
                                  for f in line_failures],
            }
        notes = [
            "Calibration only: the test split was not read, so this report makes no "
            "accuracy claim.",
        ]
        if not model.fitted:
            notes.append(
                "Confidence model kept its prior weights: calibration data did not contain "
                "both correct and incorrect fields."
            )
        report = BenchReport(
            run_id=run_id,
            corpus_name=self.corpus.name,
            schema_id=self.schema.id,
            schema_version=self.schema.version_hash(),
            split="cal",
            metrics=metrics,
            normalisation_spec_hash=spec_hash(),
            split_manifest_hash=self.corpus.split_manifest_hash(),
            model=self.hunter_model,
            backend=getattr(self.backend, "name", "unknown"),
            n_documents=sum(r.n_documents for _, r in runs),
            certificate=certificate,
            line_item_certificate=line_certificate,
            calibration_scores=calibration_scores,
            calibration_outcomes=calibration_outcomes,
            confidence_model=model,
            gate_failures=failures,
            cost_usd=sum(r.cost_usd for _, r in runs),
            tokens=sum(r.tokens for _, r in runs),
            wall_seconds=time.monotonic() - started,
            cache_hits=sum(r.cache_hits for _, r in runs),
            notes=notes,
            calibration_only=True,
            run_record=_run_record(started_at, runs),
        )
        report.save(out_dir)
        return report

    def run(self, *, split: str = "test", out_dir: str | Path = "reports") -> BenchReport:
        """Full benchmark: calibrate on held-out data, then measure the requested split."""
        started = time.monotonic()
        started_at = _now()
        run_id = f"{self.corpus.name}-{split}-{uuid.uuid4().hex[:8]}"
        self._verify_corpus()

        (model, certificate, failures, thresh_run,
         line_certificate, line_failures) = self.fit_and_certify()
        calibration_scores, calibration_outcomes = self._calibration_evidence(thresh_run)

        documents = self.corpus.split(split)  # type: ignore[arg-type]
        if self.progress:
            print(f"measuring {len(documents)} {split} documents", flush=True)
        run = self._run_split(
            documents, certificate=certificate, confidence_model=model, label=split,
            table_certificate=line_certificate,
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

        # Line items get their OWN block, never merged into the headline numbers. A reader
        # who sees one coverage figure will assume it covers everything the engine returned;
        # keeping the two scopes physically separate is what stops that.
        line_only = [o for o in run.outcomes if o.field_class == "line_item"]
        if line_only:
            line_metrics = summarise(
                line_only, alpha=self.alpha,
                threshold=line_certificate.threshold if line_certificate else None,
            )
            row_metrics = summarise(
                run.row_outcomes, alpha=self.alpha,
                threshold=line_certificate.threshold if line_certificate else None,
            ) if run.row_outcomes else {}
            metrics["line_items"] = {
                # The certified claim is at ROW granularity: every cell in the row correct.
                # Cell figures are reported beside it, descriptively, because they are what
                # a reader expects to see -- but they are NOT what the bound covers, and a
                # per-cell bound over cells that share one score would overstate the
                # effective sample by the number of columns.
                "certified_granularity": "row",
                "n_rows_scored": len(run.row_outcomes),
                "row_all_cells_correct": row_metrics.get("field_exact_match"),
                "row_coverage": row_metrics.get("coverage"),
                "row_selective_risk": row_metrics.get("selective_risk"),
                "n_rows_accepted": row_metrics.get("n_accepted"),
                "n_rows_accepted_and_wrong": row_metrics.get("n_errors_accepted"),
                "certified": line_certificate is not None,
                "certificate_id": (
                    line_certificate.certificate_id if line_certificate else None
                ),
                "threshold": line_certificate.threshold if line_certificate else None,
                "n_cells": len(line_only),
                "exact_match": line_metrics.get("field_exact_match"),
                "coverage": line_metrics.get("coverage"),
                "selective_risk": line_metrics.get("selective_risk"),
                "n_accepted": line_metrics.get("n_accepted"),
                "n_errors_accepted": line_metrics.get("n_errors_accepted"),
                "invention_rate": line_metrics.get("false_invention_rate"),
                "gate_failures": [{"gate": f.gate, "detail": f.detail}
                                  for f in line_failures],
            }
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
        if line_only and line_certificate is None:
            notes.append(
                "Line-item cells did NOT certify; their coverage and selective-risk figures "
                "are descriptive only. Scalar certification is unaffected -- the two are "
                "calibrated against separate populations on purpose."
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
            line_item_certificate=line_certificate,
            calibration_scores=calibration_scores,
            calibration_outcomes=calibration_outcomes,
            confidence_model=model,
            gate_failures=failures,
            cost_usd=run.cost_usd,
            tokens=run.tokens,
            wall_seconds=time.monotonic() - started,
            cache_hits=run.cache_hits,
            kill_criteria=kill,
            notes=notes,
            run_record=_run_record(started_at, [*self.calibration_runs, (split, run)]),
        )
        report.save(out_dir)
        return report
