"""Command line interface.

    ledger extract  invoice.pdf --schema configs/invoice.json
    ledger bench    --corpus data/corpora/x/manifest.json --schema configs/invoice.json
    ledger validate-schema configs/invoice.json
    ledger corpus-info data/corpora/x/manifest.json
    ledger cache purge --cache .ledger_cache --older-than 7

Exit codes matter for CI: `bench` exits non-zero when a release-blocking kill criterion
trips, so a regression fails the build instead of being read past in a log, and exits 4 when
a call got no answer (a usage-limit refusal included) and the run stopped with nothing
written.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from ledger.backends import ClaudeCLIBackend, TranscriptCache, get_backend
from ledger.bench import BenchRunner, BenchStopped
from ledger.cachefiles import OCR_FOLDER, purge
from ledger.calibrate import CalibrationCertificate
from ledger.certsets import CertificateSet, choose_set, load_sets
from ledger.confidence import ConfidenceModel
from ledger.corpus import Corpus
from ledger.engine import NATIVE_SET_DIR, Decision, LedgerEngine, native_only
from ledger.ingest import Ingestor
from ledger.report import BenchReport
from ledger.schema import load_schema

DEFAULT_HUNTER = "claude-sonnet-5"
DEFAULT_MAPPER = "claude-haiku-4-5"
# `bench` stopped because a call got no answer; nothing was written or published.
EXIT_STOPPED = 4


def _backend(args: argparse.Namespace) -> Any:
    cache = TranscriptCache(args.cache, enabled=not args.no_cache)
    if args.backend == "claude_cli":
        return ClaudeCLIBackend(cache=cache)
    return get_backend(args.backend, cache=cache)


# --- extract ------------------------------------------------------------------------------


def _models(
    args: argparse.Namespace, certificate: CalibrationCertificate | None
) -> tuple[str, str]:
    """The Hunter and Mapper ids: as given, else the ones the certificate was calibrated
    with, else the defaults. Any other id voids the certificate (the engine refuses it), so
    an extraction under a certificate uses its models unless told otherwise."""
    binding = (certificate.binding if certificate is not None else None) or {}
    hunter = args.hunter_model or binding.get("hunter_model") or DEFAULT_HUNTER
    mapper = args.mapper_model or binding.get("mapper_model") or DEFAULT_MAPPER
    return str(hunter), str(mapper)


def cmd_extract(args: argparse.Namespace) -> int:
    schema = load_schema(args.schema)
    if args.certificate and args.certificate_dir:
        raise ValueError("give --certificate or --certificate-dir, not both")

    def engine_for(certificate: CalibrationCertificate | None,
                   model: ConfidenceModel | None,
                   table_certificate: CalibrationCertificate | None = None) -> LedgerEngine:
        hunter, mapper = _models(args, certificate)
        return LedgerEngine(
            schema,
            _backend(args),
            certificate=certificate,
            table_certificate=table_certificate,
            confidence_model=model,
            hunter_model=hunter,
            mapper_model=mapper,
            use_mapper=not args.single_pass,
            fast_path=not args.no_fast_path,
            dpi=args.dpi,
        )

    if args.certificate_dir:
        # The folder's default set or its native set, chosen by the same evidence test the
        # engine applies, exactly as the HTTP service chooses (ledger.certsets, D-39).
        if not args.certificate_dir.is_dir():
            raise FileNotFoundError(f"no certificate folder at {args.certificate_dir}")
        default, native = CertificateSet(), CertificateSet()
        load_sets(default, native, args.certificate_dir, schema.id)
        ocr_dir = None if args.no_cache else Path(args.cache) / OCR_FOLDER
        with Ingestor(dpi=args.dpi, ocr_cache_dir=ocr_dir) as ing:
            ingested = ing.ingest(args.document)
            chosen = choose_set(default, native, schema.id, ingested)
            certificate = chosen.certificates.get(schema.id)
            if certificate is None:
                label = "none: UNCALIBRATED, every field goes to review"
            else:
                which = "native-text" if chosen is native else "default"
                label = f"{certificate.certificate_id} from the {which} set"
            print(f"certificate: {label}", file=sys.stderr)
            engine = engine_for(certificate, chosen.models.get(schema.id),
                                chosen.table_certificates.get(schema.id))
            result = engine.process_ingested(ingested)
    else:
        certificate = (
            CalibrationCertificate.load(args.certificate) if args.certificate else None
        )
        model_file = args.model_file
        if model_file is None and args.certificate:
            # The fitted model is published beside its certificate as <id>.model.json. A
            # certificate applied to any other scoring function guarantees nothing, and the
            # engine refuses it -- so pick the sibling up by default.
            sibling = args.certificate.with_name(args.certificate.stem + ".model.json")
            model_file = sibling if sibling.exists() else None
        model = ConfidenceModel.load(model_file) if model_file else None
        result = engine_for(certificate, model).process(args.document)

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


def _withdraw(path: Path) -> None:
    """Remove an artifact this run did not re-issue. Stated loudly: a certificate left on
    disk after the run that would have replaced it refused is the stale-threshold failure."""
    if path.exists():
        path.unlink()
        print(f"withdrew stale artifact: {path}")


def _publish_certificates(report: BenchReport, cert_dir: Path) -> list[Path]:
    """Write the run's certificates where `SchemaRegistry` looks for them.

    Every artifact this run did NOT issue is withdrawn from `cert_dir`. The tempting
    behaviour -- leaving whatever is already on disk -- is the dangerous one: the service
    would go on applying a threshold from an older corpus, older normalisation spec, older
    schema or older model while the evidence for it no longer exists. The scalar and
    line-item certificates are published independently, because scalars can certify in a run
    where line items do not.

    The scalar certificate travels with two siblings that make it meaningful:
    `<id>.model.json` (the fitted scoring model it is bound to by hash -- without it the
    engine refuses the certificate) and `<id>.scores.json` (the drift reference).
    """
    _check_certificate_folder(report, cert_dir)
    written: list[Path] = []
    cert_dir.mkdir(parents=True, exist_ok=True)
    sid = report.schema_id
    scalar_path = cert_dir / f"{sid}.json"
    model_path = cert_dir / f"{sid}.model.json"
    scores_path = cert_dir / f"{sid}.scores.json"
    line_path = cert_dir / f"{sid}.line_items.json"

    if report.certificate is not None:
        if report.confidence_model is None:
            raise RuntimeError(
                "refusing to publish a scalar certificate without the fitted model it was "
                "calibrated against; the engine would refuse it anyway"
            )
        report.certificate.save(scalar_path)
        written.append(scalar_path)
        report.confidence_model.save(model_path)
        written.append(model_path)
        if report.calibration_scores:
            from ledger.drift import ReferenceScores

            # The drift reference carries the certificate id, so the two can never be paired
            # wrongly: a reference from an older calibration guarding a newer threshold
            # would be a silent lie about what "same population" means.
            ref = ReferenceScores(
                schema_id=sid,
                certificate_id=report.certificate.certificate_id,
                normalisation_spec_hash=report.normalisation_spec_hash,
                split_manifest_hash=report.split_manifest_hash,
                scores=report.calibration_scores,
            )
            written.append(ref.save(scores_path))
        else:
            _withdraw(scores_path)
    else:
        for p in (scalar_path, model_path, scores_path):
            _withdraw(p)

    if report.line_item_certificate is not None:
        report.line_item_certificate.save(line_path)
        written.append(line_path)
    else:
        _withdraw(line_path)
    return written


def _check_certificate_folder(report: BenchReport, cert_dir: Path) -> None:
    """Refuse a folder that does not match the pages the calibration read.

    A folder named `native` is the native certificate set: the service reads a document
    under it only when every page has a native text layer, so only a calibration on such
    pages may write there. Any other folder is a default set, and a native-only calibration
    written there would replace (or, refused, withdraw) the certificate the default set
    serves. Either mistake is refused before a file is written or withdrawn, so a run on one
    folder never changes the other.
    """
    mix = report.run_record.get("calibration_evidence_mix") or (
        dict(report.certificate.evidence_mix) if report.certificate else {}
    )
    is_native_dir = cert_dir.name == NATIVE_SET_DIR
    if is_native_dir and not native_only(mix):
        raise SystemExit(
            f"refusing to publish to {cert_dir}: it is the native certificate set, and this "
            f"calibration read pages other than native text ({mix}). Nothing was written."
        )
    if not is_native_dir and native_only(mix):
        raise SystemExit(
            f"refusing to publish to {cert_dir}: this calibration read native-text pages "
            f"only, so its certificates belong in {cert_dir / NATIVE_SET_DIR}. Nothing was "
            f"written."
        )


def cmd_drift(args: argparse.Namespace) -> int:
    """Is a certificate still applicable to a batch? Compare the batch's fused scores to the
    calibration reference published beside the certificate."""
    from ledger.drift import ReferenceScores, assess_drift

    reference = ReferenceScores.load(args.reference)
    scores: list[float] = []
    n_docs = 0
    paths = [args.results] if args.results.is_file() else sorted(args.results.glob("*.json"))
    n_unreadable = 0
    for p in paths:
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            n_unreadable += 1
            continue
        # Accept both a single DocumentResult (`extract --out`) and a `write_json` batch
        # envelope (`{"documents": [...]}`); skipping the envelope silently produced
        # "0 documents -> inconclusive" with no explanation.
        docs: list[Any] = (
            loaded["documents"]
            if isinstance(loaded, dict) and isinstance(loaded.get("documents"), list)
            else [loaded]
        )
        for doc in docs:
            fields = doc.get("fields") if isinstance(doc, dict) else None
            if not isinstance(fields, list):
                n_unreadable += 1
                continue
            n_docs += 1
            scores.extend(float(f["confidence"]) for f in fields if "confidence" in f)

    if n_docs == 0:
        print(f"no DocumentResult records found under {args.results} "
              f"({n_unreadable} file(s)/record(s) unreadable or not results); nothing to judge",
              file=sys.stderr)
        return 3
    verdict = assess_drift(reference, scores)
    out = verdict.as_dict() | {
        "schema_id": reference.schema_id,
        "certificate_id": reference.certificate_id,
        "n_documents": n_docs,
    }
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print(f"\ndrift check  schema {reference.schema_id}  certificate "
              f"{reference.certificate_id}")
        print(f"  reference scores   {verdict.n_reference}")
        print(f"  batch scores       {verdict.n_current} across {n_docs} document(s)")
        if verdict.verdict != "inconclusive":
            print(f"  PSI                {verdict.psi:.4f}   (warn >= {verdict.psi_warn}, "
                  f"shifted >= {verdict.psi_shifted})")
            print(f"  KS D               {verdict.ks:.4f}")
        print(f"  verdict            {verdict.verdict.upper()}")
        print(f"  certificate applies: {'yes' if verdict.certificate_applies else 'NO'}")
        print(f"  {verdict.detail}")
    # Non-zero when the certificate must not be applied, so a pipeline cannot ignore it.
    return 0 if verdict.certificate_applies else 3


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

    try:
        report = (
            runner.calibrate(out_dir=args.out) if args.calibrate_only
            else runner.run(split=args.split, out_dir=args.out)
        )
    except BenchStopped as exc:
        print(file=sys.stderr)
        if exc.usage_limit:
            print(f"stopped: the account's usage limit refused a call ({exc.doc_id}).",
                  file=sys.stderr)
            print("  Run the same command after the limit resets; every answered call "
                  "replays from the transcript cache.", file=sys.stderr)
        else:
            print(f"stopped: {exc.doc_id} got no answer or could not be read: {exc.cause}",
                  file=sys.stderr)
        print("  No report was written and no certificate was published or withdrawn.",
              file=sys.stderr)
        return EXIT_STOPPED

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
    if report.calibration_only:
        if report.certified and report.certificate:
            print(f"  {report.certificate.summary_line()}")
        else:
            print("  REFUSED — no certificate. Gate failures:")
            for g in report.gate_failures:
                print(f"    - {g}")
        calls = report.run_record.get("calls", {})
        for label, n in calls.items():
            print(f"  calls {label}: {n['cached']} from the cache, {n['live']} live")
        return 0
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


def _version() -> str:
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("ledger-extract")
    except PackageNotFoundError:  # pragma: no cover - running from a bare source tree
        return "unknown"


def cmd_cache_purge(args: argparse.Namespace) -> int:
    report = purge(args.cache, older_than_days=args.older_than, everything=args.all)
    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
        return 0
    print(f"{report.folder}: deleted {report.deleted} cached transcript(s) "
          f"({report.deleted_bytes} bytes), kept {report.kept}")
    if report.refused_links:
        print(f"left {len(report.refused_links)} symbolic link(s) alone: "
              + ", ".join(report.refused_links), file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ledger", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"ledger {_version()}")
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
    p_extract.add_argument("--certificate-dir", type=Path,
                           help="a certificate folder: the document is read under its "
                                "native-text set (native/) when that set's certificate "
                                "covers every page, else under the folder's own set")
    p_extract.add_argument("--model-file", type=Path, help="fitted confidence model")
    p_extract.add_argument("--out", type=Path)
    p_extract.add_argument("--json", action="store_true")
    p_extract.add_argument("--redact-pii", action="store_true",
                           help="hide values of fields flagged `pii` in the JSON output and "
                                "the saved file (redacted-export mode)")
    common(p_extract)
    # Unset means "the certificate's own models" (see _models), so a model id is only ever
    # overridden on purpose.
    p_extract.set_defaults(func=cmd_extract, hunter_model=None, mapper_model=None)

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
        "--calibrate-only", action="store_true",
        help="calibrate and stop: issue or refuse the certificates and read no test "
             "document (--split is ignored)",
    )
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

    p_drift = sub.add_parser(
        "drift",
        help="check whether a batch's score distribution still matches the certificate's "
             "calibration population (PSI/KS); exit 3 if the certificate must not be applied",
    )
    p_drift.add_argument("--reference", type=Path, required=True,
                         help="<schema_id>.scores.json published beside the certificate")
    p_drift.add_argument("--results", type=Path, required=True,
                         help="a DocumentResult JSON (from `extract --out`) or a directory "
                              "of them -- the batch to judge")
    p_drift.add_argument("--json", action="store_true")
    p_drift.set_defaults(func=cmd_drift)

    p_cache = sub.add_parser("cache", help="manage a transcript cache folder")
    cache_sub = p_cache.add_subparsers(dest="cache_command", required=True)
    p_purge = cache_sub.add_parser(
        "purge", help="delete cached transcripts and OCR results; nothing else is touched")
    p_purge.add_argument("--cache", type=Path, required=True,
                         help="the cache folder (named on purpose: no default)")
    age = p_purge.add_mutually_exclusive_group(required=True)
    age.add_argument("--older-than", type=float, metavar="DAYS",
                     help="delete entries last written more than DAYS days ago")
    age.add_argument("--all", action="store_true", help="delete every entry")
    p_purge.add_argument("--json", action="store_true")
    p_purge.set_defaults(func=cmd_cache_purge)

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
