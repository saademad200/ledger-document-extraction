#!/usr/bin/env python3
"""Build a Ledger corpus from CORD-v2 (Consolidated Receipt Dataset).

CORD is the corpus that matters, for one reason: the 2026 selective-risk paper
(arXiv 2608.14639) evaluates **claude-sonnet-5 on CORD and reports 49.0% field-level
correctness**. Every other number in this repository is measured on documents we generated
ourselves, which makes them a check on the pipeline and not evidence about the world.

**Licence:** CORD is CC BY-SA 4.0 (Naver Clova AI). Images are never committed; this script
materialises them locally from the HuggingFace parquet shards and writes a manifest of hashes.
Attribution is carried in the manifest.

## On comparing to the published 49.0%

We do not control the paper's field selection, its normalisation, or how it counted line
items, so a direct "we beat 49.0%" claim would be unfounded. What this script does is fix a
field set explicitly and record it in the manifest, so our number is reproducible and its
scope is legible. The comparison is reported as **indicative**, with the difference in
protocol stated -- which is the honest form of the claim and the only one that survives
someone checking.

## Field mapping

CORD's ground truth nests under `gt_parse`:

    {"menu": [{"nm", "cnt", "unitprice", "price"}, ...],
     "sub_total": {"subtotal_price", "tax_price", "service_price", ...},
     "total": {"total_price", "cashprice", "changeprice", "menuqty_cnt", ...}}

`menu` may be a single dict rather than a list when a receipt has one item -- handled, because
silently dropping single-item receipts would quietly bias the corpus towards easy multi-item
layouts.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
from typing import Any

# The scalar fields we extract and score. Chosen to be the ones a receipt-processing client
# actually needs, and fixed here so the field set is part of the recorded protocol rather
# than an implicit choice buried in a schema file.
SCALAR_MAP: dict[str, tuple[str, str]] = {
    "subtotal_price": ("sub_total", "subtotal_price"),
    "tax_price": ("sub_total", "tax_price"),
    "service_price": ("sub_total", "service_price"),
    "total_price": ("total", "total_price"),
    "cash_price": ("total", "cashprice"),
    "change_price": ("total", "changeprice"),
}


def _first(value: Any) -> Any:
    """CORD sometimes stores a repeated field as a list. Take the first, deterministically."""
    if isinstance(value, list):
        return value[0] if value else None
    return value


def gold_from_gt_parse(gt: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, (section, key) in SCALAR_MAP.items():
        block = gt.get(section) or {}
        if isinstance(block, list):
            block = block[0] if block else {}
        out[name] = _first(block.get(key)) if isinstance(block, dict) else None

    menu = gt.get("menu") or []
    if isinstance(menu, dict):
        menu = [menu]  # single-item receipts store a dict, not a list
    rows = []
    for item in menu:
        if not isinstance(item, dict):
            continue
        rows.append({
            "name": _first(item.get("nm")),
            "quantity": _first(item.get("cnt")),
            "unit_price": _first(item.get("unitprice")),
            "line_total": _first(item.get("price")),
        })
    out["line_items"] = rows
    return out


def build(
    shards: list[Path], out_dir: Path, limit: int | None, min_menu_rows: int
) -> dict[str, Any]:
    import pyarrow.parquet as pq
    from PIL import Image

    from ledger.corpus import Corpus, Document

    images_dir = out_dir / "documents"
    images_dir.mkdir(parents=True, exist_ok=True)

    documents: list[Document] = []
    skipped = 0
    seen_hashes: set[str] = set()

    for shard in shards:
        if not shard.exists():
            print(f"  ! missing shard {shard}", flush=True)
            continue
        table = pq.read_table(shard)
        print(f"  {shard.name}: {table.num_rows} rows", flush=True)

        for i in range(table.num_rows):
            if limit is not None and len(documents) >= limit:
                break
            raw_gt = table.column("ground_truth")[i].as_py()
            try:
                gt = json.loads(raw_gt).get("gt_parse", {})
            except (json.JSONDecodeError, AttributeError):
                skipped += 1
                continue

            gold = gold_from_gt_parse(gt)
            if len(gold["line_items"]) < min_menu_rows:
                skipped += 1
                continue

            image_cell = table.column("image")[i].as_py()
            image_bytes = image_cell["bytes"] if isinstance(image_cell, dict) else image_cell
            if not image_bytes:
                skipped += 1
                continue

            digest = hashlib.sha256(image_bytes).hexdigest()
            if digest in seen_hashes:
                # Identical bytes would land in the same split but double-count in every
                # metric, so drop the duplicate rather than let it inflate the denominator.
                skipped += 1
                continue
            seen_hashes.add(digest)

            doc_id = f"cord-{shard.stem}-{i:04d}"
            path = images_dir / f"{doc_id}.jpg"
            with Image.open(io.BytesIO(image_bytes)) as img:
                img = img.convert("RGB")
                # Receipts are tall and narrow; cap the long edge so a page stays well inside
                # the vision request limits without destroying small print.
                if max(img.size) > 1600:
                    scale = 1600 / max(img.size)
                    img = img.resize(
                        (int(img.width * scale), int(img.height * scale)), Image.LANCZOS
                    )
                img.save(path, quality=88)

            documents.append(Document.from_path(
                path, gold=gold, doc_id=doc_id,
                meta={"source": "cord-v2", "shard": shard.stem,
                      "n_menu_rows": len(gold["line_items"])},
            ))
        if limit is not None and len(documents) >= limit:
            break

    corpus = Corpus(name=out_dir.name, documents=documents, root=out_dir)
    corpus.write_manifest(out_dir / "manifest.json")

    counts = corpus.counts()
    n_absent = sum(
        1 for d in documents for k in SCALAR_MAP if d.gold.get(k) in (None, "")
    )
    summary = {
        "name": corpus.name,
        "source": "naver-clova-ix/cord-v2",
        "licence": "CC BY-SA 4.0 (Naver Clova AI) — attribution required, share-alike",
        "n_documents": len(documents),
        "n_skipped": skipped,
        "splits": counts,
        "split_manifest_hash": corpus.split_manifest_hash(),
        "scalar_fields": sorted(SCALAR_MAP),
        "absent_scalar_cells": n_absent,
        "total_menu_rows": sum(len(d.gold["line_items"]) for d in documents),
        "synthetic": False,
        "protocol_note": (
            "Field set fixed by scripts/build_cord_corpus.py. The published 49.0% "
            "claude-sonnet-5 CORD figure (arXiv 2608.14639) uses its own field selection and "
            "normalisation, which we do not control; comparison is indicative, not exact."
        ),
    }
    (out_dir / "CORPUS.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", type=Path, default=Path("data/raw/cord"))
    ap.add_argument("--out", type=Path, default=Path("data/corpora/cord"))
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--min-menu-rows", type=int, default=1,
                    help="drop receipts with fewer menu rows than this")
    args = ap.parse_args()

    shards = sorted(args.raw.glob("*.parquet"))
    if not shards:
        print(f"no parquet shards under {args.raw}", flush=True)
        return 1

    print(f"building CORD corpus from {len(shards)} shard(s)")
    summary = build(shards, args.out, args.limit, args.min_menu_rows)
    print()
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
