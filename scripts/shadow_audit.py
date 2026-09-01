#!/usr/bin/env python3
"""Run a Shadow Audit over a corpus -- the GTM wedge, label-free and model-call-free.

Two modes:

  --incumbent FILE   JSON mapping doc_id -> {field: posted_value}: a real prospect's dump of
                     what their current tool posted. Every posted value is judged against the
                     document's own pixels.

  --self-test        No incumbent file: use each document's OWN gold as the "incumbent" record
                     and confirm the audit reports near-zero exposure (gold values are on the
                     page, so a false-positive shows up as exposure here). With
                     --inject-errors, a fraction of docs get a fabricated total and a swapped
                     subtotal/total so you can see the report CATCH real errors too. This is
                     the precision+recall check the elevation plan calls for before any sales
                     call, and it costs nothing (ingestion is local; anchoring needs no model).

Ingestion (rasterise + OCR) is the only cost and it is local. Use --limit to sample.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from ledger.corpus import Corpus
from ledger.ingest import Ingestor
from ledger.schema import load_schema
from ledger.shadow_audit import audit_incumbent, render_markdown


def _load_incumbent(path: Path, id_column: str) -> dict[str, dict]:
    """A prospect's posted-values dump, from JSON or CSV. CSV is what they actually have."""
    if path.suffix.lower() == ".csv":
        import csv

        out: dict[str, dict] = {}
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames is None or id_column not in reader.fieldnames:
                raise SystemExit(
                    f"CSV incumbent needs a {id_column!r} column; got {reader.fieldnames}"
                )
            for row in reader:
                doc_id = (row.get(id_column) or "").strip()
                if not doc_id:
                    continue
                out[doc_id] = {k: v for k, v in row.items()
                               if k != id_column and v not in (None, "")}
        return out
    return json.loads(path.read_text())


def _perturb(gold: dict, rng: random.Random) -> dict:
    """Simulate an incumbent that fabricates a total and swaps subtotal<->total."""
    posted = dict(gold)
    if "total_amount" in posted and rng.random() < 0.5:
        posted["total_amount"] = "9,999,999"  # a value on no page -> invention
    if "subtotal_price" in posted and "total_price" in posted:
        posted["subtotal_price"], posted["total_price"] = (
            posted["total_price"], posted["subtotal_price"])  # misplacement
    return posted


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", type=Path, required=True, help="manifest.json")
    ap.add_argument("--schema", type=Path, required=True)
    ap.add_argument("--split", default="test")
    ap.add_argument("--incumbent", type=Path,
                    help="what the prospect's current tool posted. JSON (doc_id -> "
                         "{field: value}) or CSV (one row per document; --id-column names the "
                         "doc-id column, every other column is a posted field).")
    ap.add_argument("--id-column", default="doc_id",
                    help="CSV incumbent: the column holding the document id (default doc_id)")
    ap.add_argument("--self-test", action="store_true",
                    help="use each doc's gold as the incumbent record")
    ap.add_argument("--inject-errors", action="store_true",
                    help="with --self-test, perturb a fraction of docs to prove recall")
    ap.add_argument("--limit", type=int, default=0, help="sample the first N docs")
    ap.add_argument("--out", type=Path, default=Path("reports/shadow_audit.md"))
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--no-ocr", action="store_true")
    args = ap.parse_args()

    if not args.incumbent and not args.self_test:
        ap.error("pass --incumbent FILE or --self-test")

    schema = load_schema(args.schema)
    corpus = Corpus.from_manifest(args.corpus)
    docs = corpus.split(args.split)  # type: ignore[arg-type]
    if args.limit:
        docs = docs[: args.limit]

    incumbent: dict[str, dict] = {}
    if args.incumbent:
        incumbent = _load_incumbent(args.incumbent, args.id_column)

    rng = random.Random(0)
    ingested_pairs = []
    with Ingestor(dpi=args.dpi, ocr=not args.no_ocr) as ing:
        for i, d in enumerate(docs, 1):
            print(f"  [{i}/{len(docs)}] ingest {d.doc_id}", flush=True)
            result = ing.ingest(d.path)
            if args.self_test:
                posted = _perturb(d.gold, rng) if args.inject_errors else dict(d.gold)
            else:
                posted = incumbent.get(d.doc_id, {})
            ingested_pairs.append((result, posted))

    report = audit_incumbent(ingested_pairs, schema, corpus_name=corpus.name)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_markdown(report), encoding="utf-8")
    args.out.with_suffix(".json").write_text(json.dumps(report.as_dict(), indent=2, default=str),
                                             encoding="utf-8")

    print()
    print(f"report: {args.out}")
    print(f"  documents examined     {report.n_documents}")
    print(f"  posted fields examined {report.n_fields_examined}")
    print(f"  invented               {report.verdict_counts.get('invented', 0)}")
    print(f"  contradicted           {report.verdict_counts.get('contradicted', 0)}")
    print(f"  validation failures    {report.verdict_counts.get('validation_failure', 0)}")
    print(f"  anchored (clean)       {report.verdict_counts.get('anchored', 0)}")
    print(f"  unverifiable           {report.verdict_counts.get('unverifiable', 0)}")
    print(f"  EXPOSURE RATE          {report.exposure_rate * 100:.1f}%")
    print(f"  $ at risk              {report.dollar_exposure:,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
