#!/usr/bin/env python3
"""Fetch the ZUGFeRD/Factur-X held-out set pre-registered in
`docs/preregistration/P2-native-invoices.md`.

**Licence.** The files come from github.com/ZUGFeRD/corpus, published under Apache-2.0.
They are never committed here: this script downloads them at a pinned commit and refuses any
file whose SHA-256 differs from `data/locks/zugferd-corpus.lock.json`.

**What it builds.** One document per scenario, with ground truth read from the invoice XML
each PDF carries. The corpus repeats many scenarios in several renderings (ZUGFeRD 1, 2.0,
2.1 and XRechnung versions of the same invoice), so the unit is the scenario, not the file:

1. Candidates: every PDF under `ZUGFeRDv1/correct/`, `ZUGFeRDv2/correct/`,
   `XML-Rechnung/FX/` and `unstructured/` at the pinned commit.
2. Kept: a candidate that carries invoice XML and whose every page has a native text layer
   (`ledger.ingest.usable_text`).
3. Scenario: (document id, grand total, seller name) from the XML. The rendering whose path
   sorts first stands for its scenario.
4. Gold, for the seven fields of `configs/invoice.json`, from the XML. A gold value is scored
   only if Ledger's anchor finds it on the page under the schema's own normalisation;
   otherwise the field is excluded for that document and the reason recorded. The page,
   not the XML, is what the extractor reads.

This set is held out. It is not used to design, tune or calibrate anything.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

REPO = "ZUGFeRD/corpus"
COMMIT = "02d4b5684738cb2d9faac2cec6599dc0e86c16d5"
LICENCE = "Apache-2.0"
LOCK = Path("data/locks/zugferd-corpus.lock.json")
CANDIDATE_FOLDERS = (
    "ZUGFeRDv1/correct/",
    "ZUGFeRDv2/correct/",
    "XML-Rechnung/FX/",
    "unstructured/",
)
SCHEMA = Path("configs/invoice.json")


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "ledger-corpus-fetch"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def _raw_url(path: str) -> str:
    return f"https://raw.githubusercontent.com/{REPO}/{COMMIT}/{urllib.parse.quote(path)}"


def candidate_paths(tree: dict[str, Any]) -> list[str]:
    return sorted(
        e["path"]
        for e in tree["tree"]
        if e["type"] == "blob"
        and e["path"].lower().endswith(".pdf")
        and e["path"].startswith(CANDIDATE_FOLDERS)
    )


def write_lock() -> dict[str, Any]:
    tree = json.loads(_get(f"https://api.github.com/repos/{REPO}/git/trees/{COMMIT}?recursive=1"))
    if tree.get("truncated"):
        raise SystemExit("the tree listing was truncated; cannot pin a complete file list")
    files = []
    for path in candidate_paths(tree):
        blob = _get(_raw_url(path))
        files.append({"path": path, "sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob)})
    lock = {
        "repo": REPO,
        "commit": COMMIT,
        "licence": LICENCE,
        "candidate_folders": list(CANDIDATE_FOLDERS),
        "files": files,
    }
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    LOCK.write_text(json.dumps(lock, indent=1) + "\n", encoding="utf-8")
    return lock


# --- XML -------------------------------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el: ET.Element, *names: str) -> ET.Element | None:
    for c in el:
        if _local(c.tag) in names:
            return c
    return None


def _find(root: ET.Element, *path: str) -> ET.Element | None:
    """First element reached by following local names, at any depth for the first step."""
    for start in root.iter():
        if _local(start.tag) != path[0]:
            continue
        el: ET.Element | None = start
        for name in path[1:]:
            el = _child(el, name) if el is not None else None
        if el is not None:
            return el
    return None


def _text(el: ET.Element | None) -> str | None:
    if el is None or el.text is None or not el.text.strip():
        return None
    return " ".join(el.text.split())


def gold_from_xml(xml: bytes) -> tuple[dict[str, Any], tuple[str | None, ...]]:
    """The seven invoice fields and the scenario key, from CII (ZUGFeRD 1 and 2, Factur-X)."""
    root = ET.fromstring(xml)
    # Explicit `is None`: an Element with no children is falsy, so `or` would skip it.
    header = _find(root, "ExchangedDocument")
    if header is None:
        header = _find(root, "HeaderExchangedDocument")
    number = _text(_child(header, "ID")) if header is not None else None
    raw_date = _text(_find(root, "IssueDateTime", "DateTimeString"))
    issued = (
        f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}"
        if raw_date and len(raw_date) == 8 and raw_date.isdigit()
        else raw_date
    )
    seller = _text(_find(root, "SellerTradeParty", "Name"))
    summation = _find(root, "SpecifiedTradeSettlementHeaderMonetarySummation")
    if summation is None:
        summation = _find(root, "SpecifiedTradeSettlementMonetarySummation")

    def amount(*names: str) -> str | None:
        if summation is None:
            return None
        for name in names:
            v = _text(_child(summation, name))
            if v is not None:
                return v
        return None

    po_doc = _find(root, "BuyerOrderReferencedDocument")
    po = None
    if po_doc is not None:
        po = _text(_child(po_doc, "IssuerAssignedID")) or _text(_child(po_doc, "ID"))
    grand_total = amount("GrandTotalAmount")
    gold = {
        "invoice_number": number,
        "invoice_date": issued,
        "supplier_name": seller,
        "subtotal": amount("TaxBasisTotalAmount"),
        "tax_amount": amount("TaxTotalAmount"),
        # The schema's total is "the final amount payable": the due amount after any
        # prepayment, which only equals the grand total when nothing was paid in advance.
        "total_amount": amount("DuePayableAmount", "GrandTotalAmount"),
        "purchase_order_number": po,
    }
    return gold, (number, grand_total, seller)


# --- build -------------------------------------------------------------------------------------


def build(out_dir: Path) -> dict[str, Any]:
    from pypdf import PdfReader

    from ledger.anchor import anchor_value
    from ledger.corpus import Corpus, Document
    from ledger.ingest import Ingestor, usable_text
    from ledger.schema import load_schema

    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    if lock["commit"] != COMMIT:
        raise SystemExit(f"lock pins {lock['commit']}, script pins {COMMIT}")
    schema = load_schema(SCHEMA)
    staging = out_dir / "candidates"
    staging.mkdir(parents=True, exist_ok=True)

    kept: dict[tuple[str | None, ...], list[tuple[str, Path, dict[str, Any]]]] = {}
    dropped: Counter[str] = Counter()
    for entry in lock["files"]:
        path = staging / f"{entry['sha256'][:16]}.pdf"
        if not path.exists():
            path.write_bytes(_get(_raw_url(entry["path"])))
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != entry["sha256"]:
            raise SystemExit(f"{entry['path']}: SHA-256 {digest} does not match the lock")
        reader = PdfReader(str(path))
        xml = next(
            (
                blobs[0]
                for name, blobs in (reader.attachments or {}).items()
                if name.lower().endswith(".xml")
            ),
            None,
        )
        if xml is None:
            dropped["no invoice XML"] += 1
            continue
        if not all(usable_text(p.extract_text() or "") for p in reader.pages):
            dropped["a page without a native text layer"] += 1
            continue
        gold, key = gold_from_xml(xml)
        kept.setdefault(key, []).append((entry["path"], path, gold))

    docs_dir = out_dir / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)
    documents: list[Document] = []
    excluded: Counter[str] = Counter()
    ingestor = Ingestor(ocr=False)
    for key in sorted(kept, key=lambda k: min(p for p, _, _ in kept[k])):
        renderings = sorted(kept[key], key=lambda r: r[0])
        source, path, gold = renderings[0]
        doc_id = f"zf-{hashlib.sha256(source.encode()).hexdigest()[:10]}"
        target = docs_dir / f"{doc_id}.pdf"
        target.write_bytes(path.read_bytes())
        pages = ingestor.ingest(target, render=False).pages
        reasons: dict[str, str] = {}
        for spec in schema.fields:
            value = gold.get(spec.name)
            if value is None:
                continue
            a = anchor_value(
                value,
                pages,
                field_type=spec.type,
                locale=schema.field_locale(spec.name),
                date_order=schema.field_date_order(spec.name),
            )
            if a.match_kind not in {"exact", "normalised"}:
                reasons[spec.name] = (
                    f"the XML value {value!r} is not on the page in a form the "
                    f"schema's normalisation reads as that value"
                )
                excluded[spec.name] += 1
        documents.append(
            Document.from_path(
                target,
                gold=gold,
                doc_id=doc_id,
                meta={
                    "kind": "native_pdf",
                    "source_path": source,
                    "source_commit": COMMIT,
                    "licence": LICENCE,
                    "renderings": [r[0] for r in renderings],
                    "excluded_fields": reasons,
                },
            )
        )
    ingestor.close()

    corpus = Corpus(name=out_dir.name, documents=documents, root=out_dir)
    corpus.write_manifest(out_dir / "manifest.json")
    n_gold = sum(1 for d in documents for v in d.gold.values() if v is not None)
    summary = {
        "name": corpus.name,
        "source": f"https://github.com/{REPO}/tree/{COMMIT}",
        "licence": LICENCE,
        "n_files_in_lock": len(lock["files"]),
        "dropped": dict(dropped),
        "n_scenarios": len(documents),
        "n_files_kept": sum(len(v) for v in kept.values()),
        "n_gold_values": n_gold,
        "n_gold_values_excluded": sum(excluded.values()),
        "excluded_by_field": dict(sorted(excluded.items())),
        "split_manifest_hash": corpus.split_manifest_hash(),
        "held_out": True,
    }
    (out_dir / "CORPUS.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--out", type=Path, default=Path("data/corpora/zugferd"))
    ap.add_argument(
        "--write-lock",
        action="store_true",
        help="pin the file list and hashes at COMMIT (maintainers only)",
    )
    args = ap.parse_args()
    if args.write_lock:
        lock = write_lock()
        print(f"locked {len(lock['files'])} files at {COMMIT} -> {LOCK}")
        return 0
    summary = build(args.out)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
