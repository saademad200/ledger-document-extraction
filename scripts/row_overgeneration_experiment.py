#!/usr/bin/env python3
"""Measure line-item row over-generation for a given schema, on the TRAIN split.

Exists because the first attempt to fix over-generation was evaluated on six documents
containing exactly one over-generating case -- a sample with no power to detect anything, in
either direction. Judging a prompt change on that would have been guessing with a table
attached.

Runs on **train** only. The fix is being tuned here, so measuring it on `test` would
contaminate the number the product actually reports.

    python scripts/row_overgeneration_experiment.py --schema configs/cord_receipt.json -n 50

Reports, per schema: how many documents emit too many rows, the total surplus, and the
per-document row-count error. Run it once per schema variant and compare.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ledger.backends import ClaudeCLIBackend, TranscriptCache, ocr_cache_dir
from ledger.corpus import Corpus, Document
from ledger.engine import LedgerEngine
from ledger.ingest import Ingestor
from ledger.schema import load_schema
from ledger.tables import compare_tables


def run(
    schema_path: Path, n: int, model: str, concurrency: int, table: str
) -> dict[str, Any]:
    schema = load_schema(schema_path)
    corpus = Corpus.from_manifest("data/corpora/cord/manifest.json")
    # Manifest order, unenriched. Picking documents *because* they have many line items would
    # raise the observed over-generation rate and make any later comparison meaningless.
    docs = corpus.split("train")[:n]

    engine = LedgerEngine(
        schema, ClaudeCLIBackend(cache=TranscriptCache()), certificate=None,
        hunter_model=model, mapper_model="claude-haiku-4-5",
    )

    done = 0

    def one(doc: Document) -> dict[str, Any] | None:
        nonlocal done
        try:
            with Ingestor(ocr_cache_dir=ocr_cache_dir(engine.backend)) as ing:
                ingested = ing.ingest(doc.path)
                result = engine.process_ingested(ingested, doc_id=doc.doc_id)
        except Exception as exc:
            print(f"  ! {doc.doc_id}: {exc}", flush=True)
            return None
        pred = (result.tables.get(table) or {}).get("rows", [])
        gold = doc.gold.get(table, [])
        comparison = compare_tables({table: pred}, {table: gold}, schema)[table]
        done += 1
        print(f"  [{done}/{len(docs)}] {doc.doc_id} pred={len(pred)} gold={len(gold)}",
              flush=True)
        return {
            "doc_id": doc.doc_id,
            "n_pred": len(pred),
            "n_gold": len(gold),
            "delta": len(pred) - len(gold),
            "invented_rows": comparison.n_invented_rows,
            "missed_rows": comparison.n_missed_rows,
        }

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        rows = [r for r in pool.map(one, docs) if r]

    over = [r for r in rows if r["delta"] > 0]
    under = [r for r in rows if r["delta"] < 0]
    return {
        "schema": str(schema_path),
        "schema_version": schema.version_hash(),
        "model": model,
        "n_documents": len(rows),
        "docs_over_generating": len(over),
        "docs_under_generating": len(under),
        "docs_exact": len(rows) - len(over) - len(under),
        "surplus_rows": sum(r["delta"] for r in over),
        "missing_rows": -sum(r["delta"] for r in under),
        "total_gold_rows": sum(r["n_gold"] for r in rows),
        "total_invented_rows": sum(r["invented_rows"] for r in rows),
        "over_generation_rate": len(over) / len(rows) if rows else 0.0,
        "per_document": rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--schema", type=Path, required=True)
    ap.add_argument("-n", type=int, default=50)
    ap.add_argument("--model", default="claude-sonnet-5")
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--table", default="line_items")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    result = run(args.schema, args.n, args.model, args.concurrency, args.table)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print()
    print(f"schema {result['schema_version']}  over {args.n} train documents")
    print(f"  documents over-generating : {result['docs_over_generating']} "
          f"({result['over_generation_rate'] * 100:.1f}%)")
    print(f"  documents exact           : {result['docs_exact']}")
    print(f"  documents under-generating: {result['docs_under_generating']}")
    print(f"  surplus rows              : {result['surplus_rows']} "
          f"(of {result['total_gold_rows']} gold rows)")
    print(f"  wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
