#!/usr/bin/env python3
"""Stage 2 of `docs/preregistration/P2-native-invoices.md`: the held-out check.

    python scripts/eval_heldout.py --corpus data/corpora/zugferd/manifest.json \\
        --schema configs/invoice.json --certificates certs/

Reads every scenario of the held-out set (all splits: it calibrates nothing) through the
released engine. Each document is read under the certificate set the service would choose
for it (`SchemaRegistry.certificate_set`): the native set when every page kind is one the
native certificate saw, else the default set. Nothing is published.

**Scoring.** The seven scalar fields of the schema, by the benchmark's own scorer. A gold
value the fetch script excluded (`meta.excluded_fields`: the XML value is not on the page in
a form the schema's normalisation reads) is skipped entirely. It is not scored as an absent
value, which would count a correct reading as an invention.

**Reported, by scenario.** Fields scored, correct, auto-accepted, auto-accepted and wrong,
the certificate set used, and every excluded gold value with its recorded reason (and the
traced cause, when `--causes` gives one). Totals: exact match, false-invention rate,
coverage and realised risk among auto-accepted fields.

**The transfer check, as pre-registered.** Among held-out fields the native certificate
auto-accepts, if the lower end of the two-sided 95% Clopper-Pearson interval for the error
rate exceeds the certificate's alpha, the certificate does not transfer to these invoices.
Fields from one scenario are not independent, so the interval is narrower than the true one;
that errs towards withdrawing. The count by scenario (scenarios with at least one
auto-accepted wrong field, out of scenarios with any auto-accepted field) is reported beside
it and decides nothing.

A call that gets no answer stops the run with nothing written, as in `ledger bench`; the next
run replays every answered call from the transcript cache.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ledger.api import SchemaRegistry
from ledger.backends import (
    ClaudeCLIBackend,
    TranscriptCache,
    UsageLimitError,
    get_backend,
    ocr_cache_dir,
)
from ledger.bench import BenchStopped
from ledger.calibrate import binomial_cdf
from ledger.corpus import Corpus, Document
from ledger.engine import Decision, LedgerEngine, field_outcomes_from
from ledger.ingest import Ingestor
from ledger.schema import DocumentSchema, load_schema

EXIT_STOPPED = 4


def clopper_pearson_lower(k: int, n: int, confidence: float = 0.95) -> float:
    """Lower end of the two-sided Clopper-Pearson interval for k events in n trials."""
    if n <= 0 or k <= 0:
        return 0.0
    tail = (1.0 - confidence) / 2.0
    lo, hi = 0.0, k / n
    for _ in range(200):  # P(X >= k | p) rises with p; find where it reaches `tail`
        mid = (lo + hi) / 2.0
        if 1.0 - binomial_cdf(k - 1, n, mid) < tail:
            lo = mid
        else:
            hi = mid
    return lo


@dataclass
class ScenarioResult:
    doc_id: str
    source_path: str
    certificate_set: str  # "native", "default" or "none"
    certificate_id: str | None
    fields: list[dict[str, Any]] = field(default_factory=list)
    excluded: list[dict[str, str]] = field(default_factory=list)
    certificate_warnings: list[str] = field(default_factory=list)
    calls: dict[str, int] = field(default_factory=lambda: {"cached": 0, "live": 0})
    backend_versions: set[str] = field(default_factory=set)
    reported_models: dict[str, set[str]] = field(default_factory=dict)

    def count(self, key: str) -> int:
        return sum(1 for f in self.fields if f[key])

    @property
    def n_accepted_wrong(self) -> int:
        return sum(1 for f in self.fields if f["accepted"] and not f["correct"])


def read_scenario(
    doc: Document,
    schema: DocumentSchema,
    registry: SchemaRegistry,
    backend: Any,
    causes: dict[str, dict[str, str]],
    *,
    hunter_model: str,
    mapper_model: str,
) -> ScenarioResult:
    with Ingestor(ocr_cache_dir=ocr_cache_dir(backend)) as ing:
        ingested = ing.ingest(doc.path)
        chosen = registry.certificate_set(schema.id, ingested)
        cert = chosen.certificates.get(schema.id)
        engine = LedgerEngine(
            schema, backend,
            certificate=cert,
            table_certificate=chosen.table_certificates.get(schema.id),
            confidence_model=chosen.models.get(schema.id),
            hunter_model=hunter_model,
            mapper_model=mapper_model,
            raise_backend_errors=True,
        )
        result = engine.process_ingested(ingested, doc_id=doc.doc_id)

    set_name = (
        "none" if cert is None else ("native" if chosen is registry.native else "default")
    )
    # Recorded only when the engine admitted the certificate it was given.
    applied = engine.certificate.certificate_id if engine.certificate else None
    out = ScenarioResult(
        doc_id=doc.doc_id,
        source_path=str(doc.meta.get("source_path", doc.path.name)),
        certificate_set=set_name,
        certificate_id=applied,
        certificate_warnings=list(engine.certificate_warnings),
    )
    excluded: dict[str, str] = dict(doc.meta.get("excluded_fields") or {})
    for name, reason in sorted(excluded.items()):
        out.excluded.append({
            "field": name,
            "gold": str(doc.gold.get(name)),
            "reason": reason,
            "cause": causes.get(doc.doc_id, {}).get(name, "not traced"),
        })
    decisions = {f.name: f.decision for f in result.fields}
    for o in field_outcomes_from(result, doc.gold, schema):
        if o.field_class != "scalar" or o.field_name in excluded:
            continue
        out.fields.append({
            "field": o.field_name,
            "correct": bool(o.correct),
            "accepted": decisions.get(o.field_name) is Decision.AUTO_ACCEPT,
            "gold_present": bool(o.gold_present),
            "predicted_present": bool(o.predicted_present),
        })
    for role, served in result.models.items():
        if not served:
            continue
        out.calls["cached" if served.get("cached") else "live"] += 1
        if served.get("backend_version"):
            out.backend_versions.add(str(served["backend_version"]))
        if served.get("reported") and not served.get("failed"):
            out.reported_models.setdefault(role, set()).add(str(served["reported"]))
    return out


def read_all(
    documents: list[Document], concurrency: int, read: Any
) -> list[ScenarioResult]:
    """Read every document, stopping at the first one that got no answer (as `ledger bench`
    does): a non-answer is not a reading, and a partial set is not the pre-registered one."""
    stop = threading.Event()

    def one(doc: Document) -> ScenarioResult | None:
        if stop.is_set():
            return None
        try:
            return read(doc)  # type: ignore[no-any-return]
        except Exception as exc:
            stop.set()
            raise BenchStopped(doc.doc_id, exc) from exc

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = [pool.submit(one, d) for d in documents]
        wait(futures, return_when=FIRST_EXCEPTION)
        if stop.is_set():
            for f in futures:
                f.cancel()
    stops = [e for f in futures
             if not f.cancelled() and isinstance(e := f.exception(), BenchStopped)]
    if stops:
        raise next((e for e in stops if e.usage_limit), stops[0])
    return [r for f in futures if (r := f.result()) is not None]


def summarise(
    scenarios: list[ScenarioResult], alpha: float | None
) -> dict[str, Any]:
    fields = [f for s in scenarios for f in s.fields]
    absent = [f for f in fields if not f["gold_present"]]
    accepted = [f for f in fields if f["accepted"]]
    native = [s for s in scenarios if s.certificate_set == "native"]
    native_accepted = [f for s in native for f in s.fields if f["accepted"]]
    k = sum(1 for f in native_accepted if not f["correct"])
    n = len(native_accepted)
    lower = clopper_pearson_lower(k, n)
    with_accepted = [s for s in native if s.count("accepted")]
    transfer: dict[str, Any] = {
        "applies": bool(native) and alpha is not None,
        "n_native_scenarios": len(native),
        "n_accepted_fields": n,
        "n_accepted_wrong": k,
        "clopper_pearson_95_lower": round(lower, 6),
        "alpha": alpha,
        "scenarios_with_an_accepted_wrong_field": sum(
            1 for s in with_accepted if s.n_accepted_wrong
        ),
        "scenarios_with_any_accepted_field": len(with_accepted),
    }
    if transfer["applies"]:
        transfer["transfers"] = not (alpha is not None and lower > alpha)
    return {
        "n_scenarios": len(scenarios),
        "n_fields_scored": len(fields),
        "n_gold_values_excluded": sum(len(s.excluded) for s in scenarios),
        "exact_match": round(sum(f["correct"] for f in fields) / len(fields), 6)
        if fields else None,
        "n_absent_gold_fields": len(absent),
        "false_invention_rate": round(
            sum(f["predicted_present"] for f in absent) / len(absent), 6
        ) if absent else None,
        "n_accepted": len(accepted),
        "coverage": round(len(accepted) / len(fields), 6) if fields else None,
        "realised_risk": round(
            sum(not f["correct"] for f in accepted) / len(accepted), 6
        ) if accepted else None,
        "certificate_sets": {
            name: sum(1 for s in scenarios if s.certificate_set == name)
            for name in ("native", "default", "none")
        },
        "transfer_check": transfer,
    }


def render(record: dict[str, Any]) -> str:
    t = record["summary"]["transfer_check"]
    s = record["summary"]
    lines = [
        f"# Held-out check — {record['corpus']} ({s['n_scenarios']} scenarios)",
        "",
        f"{record['run_record']['started_at']} to {record['run_record']['finished_at']} (UTC)",
        "",
        "Mostly German sample invoices from software vendors (ZUGFeRD/corpus, Apache-2.0). "
        "This set calibrates nothing; every figure here is descriptive except the transfer "
        "check.",
        "",
        "## Totals",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| Fields scored | {s['n_fields_scored']} ({s['n_gold_values_excluded']} gold values "
        f"excluded, listed below) |",
        f"| Exact match | {s['exact_match']} |",
        f"| False-invention rate | {s['false_invention_rate']} "
        f"(n = {s['n_absent_gold_fields']}) |",
        f"| Coverage | {s['coverage']} |",
        f"| Realised risk among auto-accepted | {s['realised_risk']} "
        f"(n = {s['n_accepted']}) |",
        f"| Scenarios by certificate set | {s['certificate_sets']} |",
        "",
        "## Transfer check",
        "",
    ]
    if not t["applies"]:
        lines.append("Not applicable: no scenario was read under a native certificate.")
    else:
        verdict = "transfers" if t["transfers"] else "DOES NOT TRANSFER"
        lines += [
            f"{t['n_accepted_wrong']} of {t['n_accepted_fields']} auto-accepted fields are "
            f"wrong; the lower end of the 95% Clopper-Pearson interval is "
            f"{t['clopper_pearson_95_lower']} against alpha = {t['alpha']}: the native "
            f"certificate **{verdict}** to these invoices.",
            "",
            f"By scenario (descriptive): {t['scenarios_with_an_accepted_wrong_field']} of "
            f"{t['scenarios_with_any_accepted_field']} scenarios with an auto-accepted field "
            f"have at least one auto-accepted wrong field. Fields from one scenario are not "
            f"independent, so the interval above is narrower than the true one.",
        ]
    lines += [
        "",
        "## By scenario",
        "",
        "| Scenario | Source | Set | Scored | Correct | Accepted | Accepted and wrong |",
        "|---|---|---|---|---|---|---|",
    ]
    for sc in record["scenarios"]:
        lines.append(
            f"| `{sc['doc_id']}` | {sc['source_path']} | {sc['certificate_set']} | "
            f"{sc['n_scored']} | {sc['n_correct']} | {sc['n_accepted']} | "
            f"{sc['n_accepted_wrong']} |"
        )
    lines += ["", "## Excluded gold values", "",
              "| Scenario | Field | XML value | Cause |", "|---|---|---|---|"]
    for sc in record["scenarios"]:
        for ex in sc["excluded"]:
            lines.append(
                f"| `{sc['doc_id']}` | {ex['field']} | `{ex['gold']}` | {ex['cause']} |"
            )
    rr = record["run_record"]
    lines += [
        "",
        "## Run record",
        "",
        f"- Backend versions reported: {', '.join(rr['backend_versions']) or 'none'}",
        f"- Models reported serving: {rr['reported_models']}",
        f"- Calls: {rr['calls']['cached']} from the cache, {rr['calls']['live']} live",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--corpus", type=Path, required=True)
    ap.add_argument("--schema", type=Path, required=True)
    ap.add_argument("--certificates", type=Path, default=Path("certs"))
    ap.add_argument("--causes", type=Path, default=None,
                    help="JSON {doc_id: {field: traced cause}} for the excluded gold values")
    ap.add_argument("--hunter-model", default="claude-sonnet-5")
    ap.add_argument("--mapper-model", default="claude-haiku-4-5")
    ap.add_argument("--backend", default="claude_cli")
    ap.add_argument("--cache", default=".ledger_cache")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--out", type=Path, default=Path("reports"))
    args = ap.parse_args(argv)

    schema = load_schema(args.schema)
    corpus = Corpus.from_manifest(args.corpus)
    problems = corpus.verify()
    if problems:
        print("corpus failed integrity checks:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    registry = SchemaRegistry(args.schema.parent, args.certificates)
    cache = TranscriptCache(args.cache)
    backend = (ClaudeCLIBackend(cache=cache) if args.backend == "claude_cli"
               else get_backend(args.backend, cache=cache))
    causes = (json.loads(args.causes.read_text(encoding="utf-8")) if args.causes else {})
    native_cert = registry.native.certificates.get(schema.id)

    started = datetime.now(UTC).isoformat(timespec="seconds")
    try:
        scenarios = read_all(
            list(corpus.documents), args.concurrency,
            lambda doc: read_scenario(doc, schema, registry, backend, causes,
                                      hunter_model=args.hunter_model,
                                      mapper_model=args.mapper_model),
        )
    except BenchStopped as exc:
        what = ("the account's usage limit refused a call"
                if isinstance(exc.cause, UsageLimitError) else f"no answer: {exc.cause}")
        print(f"stopped at {exc.doc_id}: {what}. Nothing was written; run the same "
              f"command again to resume from the cache.", file=sys.stderr)
        return EXIT_STOPPED

    reported: dict[str, set[str]] = {}
    for sc in scenarios:
        for role, ids in sc.reported_models.items():
            reported.setdefault(role, set()).update(ids)
    record: dict[str, Any] = {
        "corpus": corpus.name,
        "split_manifest_hash": corpus.split_manifest_hash(),
        "schema_id": schema.id,
        "schema_version": schema.version_hash(),
        "native_certificate_id": native_cert.certificate_id if native_cert else None,
        "summary": summarise(scenarios, native_cert.alpha if native_cert else None),
        "scenarios": [
            {
                "doc_id": sc.doc_id, "source_path": sc.source_path,
                "certificate_set": sc.certificate_set, "certificate_id": sc.certificate_id,
                "n_scored": len(sc.fields), "n_correct": sc.count("correct"),
                "n_accepted": sc.count("accepted"), "n_accepted_wrong": sc.n_accepted_wrong,
                "fields": sc.fields, "excluded": sc.excluded,
                "certificate_warnings": sc.certificate_warnings,
            }
            for sc in sorted(scenarios, key=lambda s: s.doc_id)
        ],
        "run_record": {
            "started_at": started,
            "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "backend_versions": sorted({v for sc in scenarios for v in sc.backend_versions}),
            "reported_models": {r: sorted(v) for r, v in sorted(reported.items())},
            "calls": {
                "cached": sum(sc.calls["cached"] for sc in scenarios),
                "live": sum(sc.calls["live"] for sc in scenarios),
            },
        },
    }
    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"{corpus.name}-heldout-{started.replace(':', '')}"
    (args.out / f"{stem}.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    (args.out / f"{stem}.md").write_text(render(record), encoding="utf-8")
    print(f"report: {args.out / (stem + '.md')}")
    t = record["summary"]["transfer_check"]
    if t["applies"]:
        print(f"transfer check: {t['n_accepted_wrong']} of {t['n_accepted_fields']} accepted "
              f"fields wrong, CP95 lower {t['clopper_pearson_95_lower']} vs alpha "
              f"{t['alpha']}: {'transfers' if t['transfers'] else 'DOES NOT TRANSFER'}")
    else:
        print("transfer check: not applicable (no native certificate was applied)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
