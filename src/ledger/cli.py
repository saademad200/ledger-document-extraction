"""Command line interface.

    ledger extract  invoice.pdf --schema configs/invoice.json
    ledger bench    --corpus data/corpora/x/manifest.json --schema configs/invoice.json
    ledger validate-schema configs/invoice.json
    ledger corpus-info data/corpora/x/manifest.json

Exit codes matter for CI: `bench` exits non-zero when a release-blocking kill criterion
trips, so a regression fails the build instead of being read past in a log.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from ledger.backends import ClaudeCLIBackend, TranscriptCache, get_backend
from ledger.bench import BenchRunner
from ledger.calibrate import CalibrationCertificate
from ledger.confidence import ConfidenceModel
from ledger.corpus import Corpus
from ledger.engine import Decision, LedgerEngine
from ledger.report import BenchReport
from ledger.schema import load_schema

DEFAULT_HUNTER = "claude-sonnet-5"
DEFAULT_MAPPER = "claude-haiku-4-5"


def _backend(args: argparse.Namespace) -> Any:
    cache = TranscriptCache(args.cache, enabled=not args.no_cache)
    if args.backend == "claude_cli":
        return ClaudeCLIBackend(cache=cache)
    return get_backend(args.backend, cache=cache)


# --- extract ------------------------------------------------------------------------------


def cmd_extract(args: argparse.Namespace) -> int:
    schema = load_schema(args.schema)
    certificate = (
        CalibrationCertificate.load(args.certificate) if args.certificate else None
    )
    model = ConfidenceModel.load(args.model_file) if args.model_file else None

    engine = LedgerEngine(
        schema,
        _backend(args),
        certificate=certificate,
        confidence_model=model,
        hunter_model=args.hunter_model,
        mapper_model=args.mapper_model,
        use_mapper=not args.single_pass,
        fast_path=not args.no_fast_path,
        dpi=args.dpi,
    )

    result = engine.process(args.document)

    redact = schema.pii_field_names() if args.redact_pii else None

    if args.json:
        from ledger.output import _redact_document_dict
        doc = _redact_document_dict(result.as_dict(), redact) if redact else result.as_dict()
        print(json.dumps(doc, indent=2, default=str))
    else:
        _print_human(result)

    if args.out:
        if redact:
            from ledger.output import write_json
            write_json([result], args.out, accepted_only=False, redact=redact)
        else:
            result.save(args.out)
        print(f"\nwrote {args.out}", file=sys.stderr)

    # Non-zero when a human still has to look at something, so a shell pipeline cannot
    # treat a partially-reviewed document as fully automated.
    return 0 if result.straight_through else 2


def _print_human(result: Any) -> None:
    width = max((len(f.name) for f in result.fields), default=10)
    print(f"\n{result.doc_id}  ({result.n_pages} page(s), schema {result.schema_id})")
    if not result.calibrated:
        print("\n  ⚠ UNCALIBRATED — no certified threshold exists for this schema.")
        print("    Nothing is auto-accepted; every value below needs human review.")
    print()
    for f in result.fields:
        mark = {"auto_accept": "✓", "review": "?", "failed": "✗"}[str(f.decision)]
        value = "—" if f.value is None else str(f.value)
        page = f"p{f.anchor.page_number}" if f.anchor.page_number else "  "
        print(f"  {mark} {f.name:<{width}}  {value:<32.32}  {f.confidence:.3f}  "
              f"{page}  {f.anchor.match_kind}")
        for reason in f.reasons:
            if f.decision is not Decision.AUTO_ACCEPT:
                print(f"      └ {reason}")
    print()
    print(f"  straight-through: {result.straight_through}   "
          f"review queue: {result.n_review}/{len(result.fields)}   "
          f"cost: ${result.cost_usd:.4f}   "
          f"{'fast-path' if result.fast_path else 'two-pass'}")
    for w in result.warnings:
        print(f"  ! {w}")


# --- bench --------------------------------------------------------------------------------


def _publish_certificates(report: BenchReport, cert_dir: Path) -> list[Path]:
    """Write the run's certificates where `SchemaRegistry` looks for them.

    Deliberately writes nothing when a run does not certify. The tempting behaviour --
    leaving whatever is already on disk -- is the dangerous one: the service would go on
    applying a threshold from an older corpus, older normalisation spec or older schema
    while the evidence for it no longer exists. The two certificates are published
    independently, because scalars can certify in a run where line items do not.
    """
    written: list[Path] = []
    cert_dir.mkdir(parents=True, exist_ok=True)
    if report.certificate is not None:
        path = cert_dir / f"{report.schema_id}.json"
        report.certificate.save(path)
        written.append(path)
    if report.line_item_certificate is not None:
        path = cert_dir / f"{report.schema_id}.line_items.json"
        report.line_item_certificate.save(path)
        written.append(path)
    return written


def cmd_bench(args: argparse.Namespace) -> int:
    schema = load_schema(args.schema)
    corpus = Corpus.from_manifest(args.corpus)

    runner = BenchRunner(
        corpus,
        schema,
        _backend(args),
        hunter_model=args.hunter_model,
        mapper_model=args.mapper_model,
        alpha=args.alpha,
        delta=args.delta,
        use_mapper=not args.single_pass,
        fast_path=not args.no_fast_path,
        n_few_shot=args.few_shot,
        dpi=args.dpi,
        tier=args.tier,
        allow_tier1=args.allow_tier1,
        concurrency=args.concurrency,
    )

    report = runner.run(split=args.split, out_dir=args.out)

    if args.publish_certs:
        published = _publish_certificates(report, args.publish_certs)
        print()
        if published:
            for path in published:
                print(f"published certificate: {path}")
        else:
            print("no certificate was issued, so nothing was published "
                  "(a stale certificate is worse than none)")

    print()
    print(f"report: {Path(args.out) / (report.run_id + '.md')}")
    print()
    m = report.metrics
    print(f"  field exact match      {m.get('field_exact_match', 0) * 100:.1f}%")
    print(f"  false-invention rate   {m.get('false_invention_rate', 0) * 100:.1f}% "
          f"(n={m.get('n_absent_gold_fields', 0)})")
    if report.certified and report.certificate:
        stp = m.get("document_stp", {})
        print(f"  coverage @ risk {report.certificate.alpha}     "
              f"{m.get('coverage', 0) * 100:.1f}%")
        print(f"  document straight-through  {stp.get('stp', 0) * 100:.1f}%")
        print(f"  observed selective risk    {m.get('selective_risk', 0):.4f}")
        print(f"  {report.certificate.summary_line()}")
    else:
        print("  UNCERTIFIED — no guarantee. Gate failures:")
        for g in report.gate_failures:
            print(f"    - {g}")
    print(f"  cost / 1000 docs       ${report.cost_per_1000_docs:.2f}")

    tripped = [k for k, v in report.kill_criteria.items() if v.get("tripped")]
    blockers = [
        k for k in tripped if report.kill_criteria[k].get("release_blocker")
    ]
    if tripped:
        print()
        for k in sorted(tripped):
            row = report.kill_criteria[k]
            flag = "RELEASE BLOCKER" if row.get("release_blocker") else "narrows the claim"
            print(f"  🔴 {k} TRIPPED ({flag}): {row['criterion']} — "
                  f"observed {row['observed_str']}")

    # A tripped release-blocker must fail the build, not appear in a log nobody reads.
    return 1 if blockers else 0


# --- utilities ----------------------------------------------------------------------------


def cmd_validate_schema(args: argparse.Namespace) -> int:
    schema = load_schema(args.schema)
    print(f"{schema.id}  version {schema.version_hash()}")
    print(f"  {len(schema.fields)} fields, {len(schema.tables)} tables, "
          f"{len(schema.rules)} rules")
    print(f"  required: {', '.join(schema.required_field_names()) or '(none)'}")
    if not schema.required_field_names():
        print("  ! no required fields: document straight-through cannot be measured")
    print()
    print(json.dumps(schema.to_json_schema(), indent=2))
    return 0


def cmd_corpus_info(args: argparse.Namespace) -> int:
    corpus = Corpus.from_manifest(args.corpus)
    counts = corpus.counts()
    print(f"{corpus.name}: {len(corpus)} documents")
    print(f"  splits: {counts}")
    print(f"  split manifest hash: {corpus.split_manifest_hash()}")
    fit, thresh = corpus.calibration_halves()
    print(f"  calibration halves: fit={len(fit)} thresh={len(thresh)} (disjoint by document)")

    problems = corpus.verify()
    if problems:
        print("\n  INTEGRITY PROBLEMS — no measurement from this corpus is valid:")
        for p in problems:
            print(f"    - {p}")
        return 1
    print("  integrity: clean")
    return 0


# --- parser -------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ledger", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--backend", default="claude_cli",
                       choices=["claude_cli", "anthropic_sdk"],
                       help="claude_cli needs no API key (default)")
        p.add_argument("--hunter-model", default=DEFAULT_HUNTER)
        p.add_argument("--mapper-model", default=DEFAULT_MAPPER)
        p.add_argument("--cache", default=".ledger_cache")
        p.add_argument("--no-cache", action="store_true")
        p.add_argument("--single-pass", action="store_true",
                       help="skip the Mapper cross-check (cheaper, weaker confidence)")
        p.add_argument("--no-fast-path", action="store_true")
        p.add_argument("--dpi", type=int, default=200)

    p_extract = sub.add_parser("extract", help="extract one document")
    p_extract.add_argument("document", type=Path)
    p_extract.add_argument("--schema", type=Path, required=True)
    p_extract.add_argument("--certificate", type=Path,
                           help="without one the schema is UNCALIBRATED and nothing is "
                                "auto-accepted")
    p_extract.add_argument("--model-file", type=Path, help="fitted confidence model")
    p_extract.add_argument("--out", type=Path)
    p_extract.add_argument("--json", action="store_true")
    p_extract.add_argument("--redact-pii", action="store_true",
                           help="hide values of fields flagged `pii` in the JSON output and "
                                "the saved file (redacted-export mode)")
    common(p_extract)
    p_extract.set_defaults(func=cmd_extract)

    p_bench = sub.add_parser("bench", help="calibrate and measure a corpus")
    p_bench.add_argument("--corpus", type=Path, required=True, help="manifest.json")
    p_bench.add_argument("--schema", type=Path, required=True)
    p_bench.add_argument("--split", default="test", choices=["train", "cal", "test"])
    p_bench.add_argument("--alpha", type=float, default=0.05)
    p_bench.add_argument("--delta", type=float, default=0.05)
    p_bench.add_argument("--few-shot", type=int, default=0,
                         help="examples drawn from the train split only")
    p_bench.add_argument("--tier", default="tier3_rigorous",
                         choices=["tier3_rigorous", "tier1_practical"],
                         help="tier3 certifies with probability 1-delta; tier1 bounds "
                              "expected risk only")
    p_bench.add_argument("--allow-tier1", action="store_true",
                         help="if tier 3 is unreachable, issue a tier 1 certificate instead. "
                              "It is LABELLED tier1_practical everywhere — a weaker guarantee, "
                              "explicitly chosen, never silently substituted")
    p_bench.add_argument("--concurrency", type=int, default=4)
    p_bench.add_argument("--out", type=Path, default=Path("reports"))
    p_bench.add_argument(
        "--publish-certs", type=Path, default=None, metavar="DIR",
        help="write the certificates this run issued into DIR, named as the service expects "
             "(<schema_id>.json and <schema_id>.line_items.json). Without this the loop is "
             "manual: a run can certify and the running service never learns of it. Nothing "
             "is written for a run that did not certify — a stale certificate on disk is "
             "worse than none, because the service would keep applying it")
    common(p_bench)
    p_bench.set_defaults(func=cmd_bench)

    p_schema = sub.add_parser("validate-schema", help="check a schema and print its JSON Schema")
    p_schema.add_argument("schema", type=Path)
    p_schema.set_defaults(func=cmd_validate_schema)

    p_corpus = sub.add_parser("corpus-info", help="show splits and verify integrity")
    p_corpus.add_argument("corpus", type=Path)
    p_corpus.set_defaults(func=cmd_corpus_info)

    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
