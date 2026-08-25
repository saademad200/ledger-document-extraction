#!/usr/bin/env python3
"""Build a Ledger corpus from CORD-v2 (Consolidated Receipt Dataset).

CORD is the corpus that matters, for one reason: the 2026 selective-risk paper
(arXiv 2608.14639) evaluates **claude-sonnet-5 on CORD and reports 49.0% field-level
correctness**. Every other number in this repository is measured on documents we generated
ourselves, which makes them a check on the pipeline and not evidence about the world.

**Licence:** CORD is CC BY-SA 4.0 (Naver Clova AI). Images are never committed; this script
materialises them locally and writes a manifest of hashes. Attribution is in the manifest.

**Transport:** the HuggingFace *datasets-server* row API rather than the parquet shards. The
shards are ~234 MB each and the connection here dropped repeatedly at ~8 MB; many small
requests with per-image retry finish, one large one does not. The images are also served
pre-decoded, so no parquet dependency is needed to build the corpus.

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


def _get_json(url: str, *, timeout: int = 90, attempts: int = 5) -> dict[str, Any]:
    import time
    import urllib.request

    last: Exception | None = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ledger-bench/0.1"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except Exception as exc:  # transient network failure; retry with backoff
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"failed to fetch {url[:90]}: {last}")


def _get_bytes(url: str, *, timeout: int = 90, attempts: int = 4) -> bytes | None:
    import time
    import urllib.request

    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ledger-bench/0.1"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return bytes(r.read())
        except Exception:  # one unfetchable image must not abandon the corpus
            time.sleep(2 * (attempt + 1))
    return None


ROWS_URL = (
    "https://datasets-server.huggingface.co/rows"
    "?dataset=naver-clova-ix%2Fcord-v2&config=default&split={split}"
    "&offset={offset}&length={length}"
)


def build(
    splits: list[tuple[str, int]], out_dir: Path, min_menu_rows: int
) -> dict[str, Any]:
    from PIL import Image

    from ledger.corpus import Corpus, Document

    images_dir = out_dir / "documents"
    images_dir.mkdir(parents=True, exist_ok=True)

    documents: list[Document] = []
    skipped = 0
    seen_hashes: set[str] = set()

    unavailable: list[str] = []
    for split_name, wanted in splits:
        fetched = 0
        offset = 0
        while fetched < wanted:
            batch = min(100, wanted - fetched)
            try:
                payload = _get_json(
                    ROWS_URL.format(split=split_name, offset=offset, length=batch)
                )
            except RuntimeError as exc:
                # A split the server will not serve must not discard the ones it will. The
                # shortfall is recorded in the corpus summary rather than silently absorbed,
                # because corpus size is what decides whether certification is even possible.
                print(f"  ! {split_name} unavailable: {exc}", flush=True)
                unavailable.append(split_name)
                break
            rows_ = payload.get("rows", [])
            if not rows_:
                break

            for entry in rows_:
                row = entry["row"]
                try:
                    gt = json.loads(row["ground_truth"]).get("gt_parse", {})
                except (json.JSONDecodeError, TypeError, KeyError):
                    skipped += 1
                    continue

                gold = gold_from_gt_parse(gt)
                if len(gold["line_items"]) < min_menu_rows:
                    skipped += 1
                    continue

                doc_id_early = f"cord-{split_name}-{entry['row_idx']:04d}"
                cached = images_dir / f"{doc_id_early}.jpg"
                if cached.exists() and cached.stat().st_size > 0:
                    # Already materialised by an earlier run; a rebuild should be cheap.
                    blob = cached.read_bytes()
                    already_local = True
                else:
                    src = (row.get("image") or {}).get("src")
                    if not src:
                        skipped += 1
                        continue
                    fetched_blob = _get_bytes(src)
                    if not fetched_blob:
                        skipped += 1
                        continue
                    blob = fetched_blob
                    already_local = False

                digest = hashlib.sha256(blob).hexdigest()
                if digest in seen_hashes:
                    # Identical bytes land in the same split but double-count in every
                    # metric, so drop rather than inflate the denominator.
                    skipped += 1
                    continue
                seen_hashes.add(digest)

                doc_id = doc_id_early
                path = cached
                try:
                    if already_local:
                        pass  # already normalised and on disk
                    else:
                        with Image.open(io.BytesIO(blob)) as img:
                            img = img.convert("RGB")
                            # Receipts are tall and narrow. Cap the long edge so a page
                            # stays inside the vision request limits without destroying
                            # small print.
                            if max(img.size) > 1600:
                                scale = 1600 / max(img.size)
                                img = img.resize(
                                    (int(img.width * scale), int(img.height * scale)),
                                    Image.LANCZOS,
                                )
                            img.save(path, quality=88)
                except Exception:
                    skipped += 1
                    continue

                documents.append(Document.from_path(
                    path, gold=gold, doc_id=doc_id,
                    meta={"source": "cord-v2", "hf_split": split_name,
                          "n_menu_rows": len(gold["line_items"])},
                ))

            fetched += len(rows_)
            offset += len(rows_)
            print(f"  {split_name}: {len(documents)} kept, {skipped} skipped", flush=True)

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
        "unavailable_splits": unavailable,
        "size_note": (
            "The CORD train split is not served by the HuggingFace datasets-server (HTTP 500 "
            "at every offset), so this corpus is test + validation only. At this size the "
            "calibration split falls below the certification gate; the accuracy numbers "
            "stand, and the run reports UNCERTIFIED rather than lowering the gate."
        ) if unavailable else "",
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
    ap.add_argument("--out", type=Path, default=Path("data/corpora/cord"))
    ap.add_argument("--test", type=int, default=100)
    ap.add_argument("--validation", type=int, default=100)
    ap.add_argument("--train", type=int, default=200,
                    help="extra documents so the calibration split clears its size gate")
    ap.add_argument("--min-menu-rows", type=int, default=1,
                    help="drop receipts with fewer menu rows than this")
    args = ap.parse_args()

    splits = [(name, n) for name, n in
              (("test", args.test), ("validation", args.validation), ("train", args.train))
              if n > 0]
    print(f"building CORD corpus: {splits}")
    summary = build(splits, args.out, args.min_menu_rows)
    print()
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
