#!/usr/bin/env python3
"""End-to-end demo: one real document, every decision explained.

Shows the thing the product is actually about -- not "here is some JSON" but *which values
the engine will stand behind, which it will not, and why*. Runs on the free subscription
backend, so it costs a few cents of quota and no API key.

    python scripts/demo.py                       # a degraded photograph
    python scripts/demo.py --corpus data/corpora/cord/manifest.json \\
                           --schema configs/cord_receipt.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ledger.backends import ClaudeCLIBackend, TranscriptCache
from ledger.calibrate import CalibrationCertificate
from ledger.corpus import Corpus
from ledger.engine import Decision, LedgerEngine, field_outcomes_from
from ledger.schema import load_schema

GREEN, YELLOW, RED, DIM, BOLD, OFF = (
    "\033[32m", "\033[33m", "\033[31m", "\033[2m", "\033[1m", "\033[0m"
)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", type=Path,
                    default=Path("data/corpora/hard-photos/manifest.json"))
    ap.add_argument("--schema", type=Path, default=Path("configs/invoice.json"))
    ap.add_argument("--certificate", type=Path)
    ap.add_argument("--line-item-certificate", type=Path,
                    help="separate certificate for table rows; without it no row auto-accepts")
    ap.add_argument("--index", type=int, default=0, help="which test document to use")
    ap.add_argument("--model", default="claude-sonnet-5")
    args = ap.parse_args()

    schema = load_schema(args.schema)
    corpus = Corpus.from_manifest(args.corpus)
    test_docs = corpus.split("test")
    if not test_docs:
        print("corpus has no test documents")
        return 1
    doc = test_docs[args.index % len(test_docs)]

    certificate = (
        CalibrationCertificate.load(args.certificate) if args.certificate else None
    )
    table_certificate = (
        CalibrationCertificate.load(args.line_item_certificate)
        if args.line_item_certificate else None
    )

    print(f"\n{BOLD}Ledger demo{OFF}")
    print(f"{DIM}document {doc.doc_id}  ({doc.path.name}, {doc.split} split){OFF}")
    print(f"{DIM}schema   {schema.id} @ {schema.version_hash()}{OFF}")
    if certificate:
        print(f"{DIM}cert     {certificate.certificate_id}  {certificate.tier}  "
              f"α={certificate.alpha}{OFF}")
    else:
        print(f"{YELLOW}         UNCALIBRATED — nothing will be auto-accepted{OFF}")
    print()

    engine = LedgerEngine(
        schema,
        ClaudeCLIBackend(cache=TranscriptCache()),
        certificate=certificate,
        table_certificate=table_certificate,
        hunter_model=args.model,
        mapper_model="claude-haiku-4-5",
    )
    result = engine.process(doc.path, doc_id=doc.doc_id)

    # Ground truth is shown ONLY to make the demo checkable by the reader. The engine never
    # sees it, and the decisions below were made without it.
    outcomes = {o.field_name: o for o in field_outcomes_from(result, doc.gold, schema)}

    width = max(len(f.name) for f in result.fields)
    print(f"  {'':2} {'field':<{width}}  {'extracted':<24} {'conf':>6}  "
          f"{'evidence':<20} truth")
    print(f"  {'-' * (width + 62)}")

    for f in result.fields:
        outcome = outcomes.get(f.name)
        correct = outcome.correct if outcome else None
        mark = {Decision.AUTO_ACCEPT: f"{GREEN}✓{OFF}",
                Decision.REVIEW: f"{YELLOW}?{OFF}",
                Decision.FAILED: f"{RED}✗{OFF}"}[f.decision]
        truth = ("" if correct is None
                 else f"{GREEN}correct{OFF}" if correct else f"{RED}WRONG{OFF}")
        value = "—" if f.value is None else str(f.value)
        page = f"p{f.anchor.page_number}" if f.anchor.page_number else "  "
        print(f"  {mark}  {f.name:<{width}}  {value:<24.24} {f.confidence:6.3f}  "
              f"{page} {f.anchor.match_kind:<16} {truth}")
        if f.decision is not Decision.AUTO_ACCEPT:
            for reason in f.reasons:
                print(f"     {DIM}└ {reason}{OFF}")

    for name, payload in result.tables.items():
        print()
        cert_note = (
            "no line-item certificate — every row routes to review"
            if table_certificate is None
            else f"line-item cert {table_certificate.certificate_id}"
        )
        print(f"  {BOLD}{name}{OFF}: {payload['n_rows']} rows, "
              f"{payload['anchored_rows']} anchored on the page, "
              f"row-count cross-check: {payload['row_count_agrees']}")
        print(f"  {DIM}{cert_note}{OFF}")
        confidences = payload.get("row_confidence") or []
        decisions = payload.get("row_decision") or []
        for i, row in enumerate(payload["rows"][:6]):
            conf = confidences[i] if i < len(confidences) else None
            decision = decisions[i] if i < len(decisions) else "review"
            mark = f"{GREEN}✓{OFF}" if decision == "auto_accept" else f"{YELLOW}?{OFF}"
            conf_s = f"{conf:.3f}" if conf is not None else "  -  "
            print(f"     {mark} {conf_s}  "
                  f"{DIM}{json.dumps(row, ensure_ascii=False)[:88]}{OFF}")
        if payload["n_rows"] > 6:
            print(f"     {DIM}... {payload['n_rows'] - 6} more{OFF}")

    accepted = [f for f in result.fields if f.decision is Decision.AUTO_ACCEPT]
    wrong_accepted = [
        f for f in accepted
        if outcomes.get(f.name) and not outcomes[f.name].correct
    ]

    print()
    print(f"  auto-accepted   {len(accepted)}/{len(result.fields)}")
    print(f"  straight-through {result.straight_through}")
    print(f"  cost            ${result.cost_usd:.4f}   "
          f"{'fast-path' if result.fast_path else 'two-pass'}")
    if wrong_accepted:
        # The number that matters. Anything here is a value the engine vouched for and got
        # wrong -- the failure mode the whole design exists to prevent.
        print(f"  {RED}SILENT ERRORS   {len(wrong_accepted)} "
              f"({', '.join(f.name for f in wrong_accepted)}){OFF}")
    else:
        print(f"  {GREEN}silent errors   0{OFF}  "
              f"{DIM}(nothing was accepted that turned out to be wrong){OFF}")

    for w in result.warnings:
        print(f"  {YELLOW}! {w}{OFF}")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
