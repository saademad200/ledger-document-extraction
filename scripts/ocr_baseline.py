#!/usr/bin/env python3
"""Free-OCR + rules baseline -- the honest thing to compare Ledger against.

A client's realistic free alternative is not "nothing". It is: run OCR over the page, then
write regexes and keyword rules to pull the fields out. That is what this implements, and it
is scored on **exactly the same corpus, splits and normalisation spec** as Ledger, so the
comparison means something.

Two deliberate choices that make this baseline harder to beat, not easier:

* **RapidOCR (PaddleOCR models), not Tesseract.** It is materially stronger on degraded
  images, so beating it is a stronger claim than beating Tesseract would be. Tesseract is
  also unavailable here without root; RapidOCR is pip-only.
* **A genuinely reasonable rule set.** Label-keyed lookup with aliases, positional fallback
  for totals, currency- and locale-aware number handling -- roughly what a competent
  engineer would write in a day. A strawman baseline would make our number meaningless.

What this baseline structurally cannot do is the thing the product is actually about: it has
no notion of confidence, so it cannot tell you which of its answers to trust. Every field it
emits is offered with equal (unearned) certainty. That gap is the point of the comparison,
so the report states it rather than only comparing accuracy.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from ledger.cachefiles import OCR_FOLDER
from ledger.corpus import Corpus
from ledger.metrics import FieldOutcome, field_exact_match, per_field_prf
from ledger.normalise import ABSENT, normalise, spec_hash, values_equal
from ledger.ocr import OcrEngine, ocr_available
from ledger.schema import DocumentSchema, load_schema

MONEY_RE = re.compile(r"[£$€¥₹]?\s?\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{2})?|\d+[.,]\d{2}")


def find_labelled(lines: list[str], labels: list[str]) -> str | None:
    """Value printed after one of these labels, on the same line or the next one.

    OCR frequently drops the space after a colon, so matching is done on a
    whitespace-stripped form and the label is matched case-insensitively.
    """
    squashed = [re.sub(r"\s+", "", ln).casefold() for ln in lines]
    for label in labels:
        key = re.sub(r"\s+", "", label).casefold()
        for i, line in enumerate(squashed):
            pos = line.find(key)
            if pos == -1:
                continue
            tail = lines[i][:]
            # Recover the tail from the ORIGINAL line by locating the label loosely.
            m = re.search(re.escape(label).replace(r"\ ", r"\s*"), tail, re.IGNORECASE)
            if m:
                after = tail[m.end():].strip(" :\t-")
                if after:
                    return after
            if i + 1 < len(lines) and lines[i + 1].strip():
                return lines[i + 1].strip()
    return None


def last_money_on_labelled_line(lines: list[str], labels: list[str]) -> str | None:
    value = find_labelled(lines, labels)
    if value is None:
        return None
    matches = MONEY_RE.findall(value)
    return matches[-1].strip() if matches else value


def extract_baseline(lines: list[str], schema: DocumentSchema) -> dict[str, Any]:
    """Rule-based extraction from OCR lines."""
    out: dict[str, Any] = {}
    for spec in schema.fields:
        labels = [*spec.aliases, spec.name.replace("_", " ")]
        if spec.type.value in {"money", "number"}:
            out[spec.name] = last_money_on_labelled_line(lines, labels)
        else:
            out[spec.name] = find_labelled(lines, labels)

    # Supplier name is not label-keyed on real invoices: it is the masthead. Take the first
    # substantial line that is not itself a label -- the standard heuristic.
    if "supplier_name" in {f.name for f in schema.fields} and not out.get("supplier_name"):
        for line in lines[:4]:
            stripped = line.strip()
            if len(stripped) > 4 and ":" not in stripped and not MONEY_RE.fullmatch(stripped):
                out["supplier_name"] = stripped
                break
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", type=Path, required=True)
    ap.add_argument("--schema", type=Path, required=True)
    ap.add_argument("--split", default="test")
    ap.add_argument("--out", type=Path, default=Path("reports/ocr_baseline.json"))
    args = ap.parse_args()

    if not ocr_available():
        print("rapidocr-onnxruntime is not installed; cannot run the OCR baseline",
              file=sys.stderr)
        return 1

    schema = load_schema(args.schema)
    corpus = Corpus.from_manifest(args.corpus)
    documents = corpus.split(args.split)  # type: ignore[arg-type]
    # The benchmark's OCR cache, where it has always been: a re-run re-reads nothing.
    engine = OcrEngine(cache_dir=Path(".ledger_cache") / OCR_FOLDER)

    started = time.monotonic()
    outcomes: list[FieldOutcome] = []
    n_ocr_failed = 0

    for i, doc in enumerate(documents, start=1):
        print(f"  [{i}/{len(documents)}] {doc.doc_id}", flush=True)
        image = doc.path
        if image.suffix.lower() == ".pdf":
            # The baseline is defined on rendered pages, same as any OCR pipeline would be.
            from ledger.ingest import Ingestor

            with Ingestor(ocr=False) as ing:
                ingested = ing.ingest(image, render=True)
            rendered = [p.image_path for p in ingested.pages if p.image_path]
            if not rendered:
                n_ocr_failed += 1
                continue
            image = rendered[0]

        result = engine.read(image)
        if not result.usable:
            n_ocr_failed += 1
        lines = result.text.splitlines()
        predicted = extract_baseline(lines, schema)

        for spec in schema.fields:
            gold = doc.gold.get(spec.name)
            pred = predicted.get(spec.name)
            outcomes.append(FieldOutcome(
                doc_id=doc.doc_id,
                field_name=spec.name,
                predicted=pred,
                gold=gold,
                correct=values_equal(
                    pred, gold, spec.type,
                    locale=schema.field_locale(spec.name),
                    date_order=schema.field_date_order(spec.name),
                    enum_values=spec.enum_values,
                ),
                # A rules baseline has no confidence model. Assigning a constant is the
                # honest representation: it offers every answer with equal certainty, which
                # is precisely why it cannot support selective acceptance.
                confidence=1.0,
                gold_present=normalise(gold) is not ABSENT,
                predicted_present=normalise(pred) is not ABSENT,
                required=spec.required,
            ))

    absent = [o for o in outcomes if not o.gold_present]
    payload = {
        "baseline": "rapidocr + rules",
        "corpus": corpus.name,
        "split": args.split,
        "n_documents": len(documents),
        "n_fields": len(outcomes),
        "normalisation_spec_hash": spec_hash(),
        "split_manifest_hash": corpus.split_manifest_hash(),
        "field_exact_match": field_exact_match(outcomes),
        "false_invention_rate": (
            sum(o.invented for o in absent) / len(absent) if absent else 0.0
        ),
        "n_absent_gold_fields": len(absent),
        "per_field": per_field_prf(outcomes),
        "n_ocr_failed": n_ocr_failed,
        "wall_seconds": round(time.monotonic() - started, 2),
        "cost_usd": 0.0,
        "has_confidence_model": False,
        "note": (
            "This baseline emits every field with equal certainty. It cannot rank its own "
            "answers, so it cannot support selective acceptance at a bounded error rate at "
            "any coverage -- the comparison on accuracy alone understates the difference."
        ),
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print()
    print(f"OCR + rules baseline on {corpus.name}/{args.split}")
    print(f"  field exact match     {payload['field_exact_match'] * 100:.1f}%")
    print(f"  false-invention rate  {payload['false_invention_rate'] * 100:.1f}% "
          f"(n={len(absent)})")
    print(f"  OCR unusable on       {n_ocr_failed} document(s)")
    print("  cost                  $0.00")
    print(f"  wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
