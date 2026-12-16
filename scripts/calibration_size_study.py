#!/usr/bin/env python3
"""How many labelled documents does certification actually need?

This is the first question a client asks, and `docs/SCHEMA_GUIDE.md` currently answers it
from the gate constants (">= 30 calibration documents, so ~150 labelled overall"). That is an
answer derived from the code's own thresholds, not from evidence -- exactly the kind of claim
that should be measured before a client measures it for us.

Method: score the corpus once (cache-warm, so no new model calls), then repeatedly draw
random subsets of the calibration documents at increasing sizes and ask `calibrate()` whether
each subset certifies, and at what coverage. Subsetting is **by document**, never by field,
for the same reason the real splits are: fields cluster within a document, so drawing fields
would fabricate independence the data does not have.

    python scripts/calibration_size_study.py --corpus data/corpora/hard-photos/manifest.json \\
        --schema configs/invoice.json

Output is a table of `n_documents -> P(certifies), median coverage`, which is the shape a
client can plan against.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from ledger.backends import ClaudeCLIBackend, TranscriptCache, ocr_cache_dir
from ledger.calibrate import calibrate
from ledger.corpus import Corpus
from ledger.engine import LedgerEngine, field_outcomes_from
from ledger.ingest import Ingestor
from ledger.metrics import FieldOutcome
from ledger.normalise import spec_hash
from ledger.schema import load_schema


def score_corpus(
    corpus: Corpus, schema_path: Path, model: str, split: str, max_docs: int | None = None
) -> dict[str, list[FieldOutcome]]:
    """Outcomes keyed by document.

    Bounded by `max_docs` on purpose. A split that has never been scored is a COLD cache, and
    scoring 200 documents to answer a methodological question is a poor use of quota -- the
    study needs enough documents to subsample from, not the whole split. (I assumed this run
    would be free; it was not, because the train split had never been scored.)
    """
    schema = load_schema(schema_path)
    engine = LedgerEngine(
        schema, ClaudeCLIBackend(cache=TranscriptCache()),
        certificate=None, hunter_model=model, mapper_model="claude-haiku-4-5",
    )

    by_doc: dict[str, list[FieldOutcome]] = {}
    docs = corpus.split(split)  # type: ignore[arg-type]
    if max_docs is not None:
        docs = docs[:max_docs]
    with Ingestor(ocr_cache_dir=ocr_cache_dir(engine.backend)) as ing:
        for i, doc in enumerate(docs, start=1):
            print(f"  scoring {i}/{len(docs)} {doc.doc_id}", flush=True)
            try:
                ingested = ing.ingest(doc.path)
                result = engine.process_ingested(ingested, doc_id=doc.doc_id)
            except Exception as exc:  # one bad document must not end the study
                print(f"    ! {exc}", flush=True)
                continue
            by_doc[doc.doc_id] = field_outcomes_from(result, doc.gold, schema)
    return by_doc


def study(
    by_doc: dict[str, list[FieldOutcome]],
    sizes: list[int],
    draws: int,
    alpha: float,
    delta: float,
    seed: int,
    allow_tier1: bool,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    doc_ids = sorted(by_doc)
    rows: list[dict[str, Any]] = []

    for n in sizes:
        if n > len(doc_ids):
            continue
        certified = 0
        coverages: list[float] = []
        reasons: dict[str, int] = defaultdict(int)

        for _ in range(draws):
            chosen = rng.sample(doc_ids, n)
            outcomes = [o for d in chosen for o in by_doc[d]]
            cert, failures = calibrate(
                outcomes,
                schema_id="study", schema_version="v", corpus_name="study",
                normalisation_spec_hash=spec_hash(), split_manifest_hash="study",
                model="study", backend="study",
                alpha=alpha, delta=delta, allow_tier1_fallback=allow_tier1,
            )
            if cert is not None:
                certified += 1
                coverages.append(cert.coverage)
            else:
                for f in failures:
                    reasons[f.gate] += 1

        rows.append({
            "n_documents": n,
            "n_fields": sum(len(by_doc[d]) for d in doc_ids[:n]),
            "p_certifies": certified / draws,
            "median_coverage": statistics.median(coverages) if coverages else 0.0,
            "top_blocker": max(reasons, key=lambda k: reasons[k]) if reasons else None,
        })
        print(f"  n={n:3d}  P(certify)={certified / draws:.2f}  "
              f"median coverage={rows[-1]['median_coverage']:.3f}  "
              f"blocker={rows[-1]['top_blocker']}", flush=True)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", type=Path, required=True)
    ap.add_argument("--schema", type=Path, required=True)
    ap.add_argument("--split", default="train",
                    help="which split to draw from; train is the largest and is never used "
                         "for a published number, so drawing from it costs nothing")
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--delta", type=float, default=0.05)
    ap.add_argument("--draws", type=int, default=40)
    ap.add_argument("--seed", type=int, default=20260825)
    ap.add_argument("--model", default="claude-sonnet-5")
    ap.add_argument("--allow-tier1", action="store_true", default=True)
    ap.add_argument("--sizes", type=int, nargs="*",
                    default=[10, 15, 20, 25, 30, 40, 50, 60, 80, 100])
    ap.add_argument("--max-docs", type=int, default=80,
                    help="cap on documents scored; the study subsamples from these")
    ap.add_argument("--out", type=Path, default=Path("reports/calibration_size_study.json"))
    args = ap.parse_args()

    corpus = Corpus.from_manifest(args.corpus)
    print(f"scoring {args.split} split of {corpus.name} (cache-warm runs are free)")
    by_doc = score_corpus(corpus, args.schema, args.model, args.split, args.max_docs)
    if not by_doc:
        print("no documents scored")
        return 1

    print(f"\nsubsampling {len(by_doc)} documents, {args.draws} draws per size "
          f"(alpha={args.alpha}, delta={args.delta})")
    rows = study(by_doc, args.sizes, args.draws, args.alpha, args.delta, args.seed,
                 args.allow_tier1)

    payload = {
        "corpus": corpus.name,
        "split": args.split,
        "alpha": args.alpha,
        "delta": args.delta,
        "draws_per_size": args.draws,
        "n_documents_available": len(by_doc),
        "normalisation_spec_hash": spec_hash(),
        "rows": rows,
        "method_note": (
            "Subsets are drawn BY DOCUMENT, never by field. Fields cluster within a "
            "document, so drawing fields would fabricate independence the data does not "
            "have and would make certification look reachable at smaller sizes than it is."
        ),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    reliable = [r for r in rows if r["p_certifies"] >= 0.9]
    print()
    if reliable:
        n = reliable[0]["n_documents"]
        print(f"ANSWER: ~{n} calibration documents certify reliably "
              f"(>=90% of draws) at alpha={args.alpha}. At the 60/20/20 split that is "
              f"~{n * 5} labelled documents overall.")
    else:
        print(f"ANSWER: no tested size reached 90% certification at alpha={args.alpha}. "
              f"More documents, a tighter extractor, or a looser alpha are the options.")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
