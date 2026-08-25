#!/usr/bin/env python3
"""Build the head-to-head: Ledger vs free OCR + rules, on identical data.

The comparison is only meaningful if both sides were measured the same way, so this script
**refuses to compare** reports whose normalisation-spec hash, split-manifest hash or split
differ. Two numbers computed under different comparison rules are not a comparison.

It also reports the dimension an accuracy table cannot show: the baseline has no confidence
model, so it offers every answer with equal certainty and cannot support selective acceptance
at *any* coverage. That is the actual product difference, and leaving it out of the table
would flatter the baseline in the only way it can be flattered.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ledger", type=Path, required=True, help="Ledger report json")
    ap.add_argument("--baseline", type=Path, required=True, help="OCR baseline json")
    ap.add_argument("--out", type=Path, default=Path("reports/HEAD_TO_HEAD.md"))
    args = ap.parse_args()

    ledger = json.loads(args.ledger.read_text())
    base = json.loads(args.baseline.read_text())
    lm: dict[str, Any] = ledger["metrics"]

    # Comparability gate, before anything is rendered.
    problems = []
    if ledger["normalisation_spec_hash"] != base["normalisation_spec_hash"]:
        problems.append("normalisation spec hashes differ")
    if ledger["split_manifest_hash"] != base["split_manifest_hash"]:
        problems.append("split manifest hashes differ")
    if ledger["split"] != base["split"]:
        problems.append(f"different splits ({ledger['split']} vs {base['split']})")
    if problems:
        print("REFUSING to compare — these did not measure the same thing:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1

    cert = ledger.get("certificate")
    stp = lm.get("document_stp", {})

    # LIKE-FOR-LIKE SCOPE. The baseline extracts scalar fields only -- it has no table
    # support -- so comparing aggregate numbers across different field populations is not a
    # comparison. On CORD this made Ledger's invention rate look 0.4pp WORSE than the
    # baseline's while it was 0.0% against 3.1% on the fields both sides actually attempt:
    # the aggregate denominators were 175 and 98. Where the reports carry a per-class split,
    # the headline comparison is restricted to the shared scope and the rest is reported
    # separately as work the baseline did not attempt.
    by_class = lm.get("false_invention_by_class") or {}
    ledger_scalar_inv = (by_class.get("scalar") or {}) if by_class else {}
    ledger_line_inv = (by_class.get("line_item") or {}) if by_class else {}
    shared_scope = bool(ledger_scalar_inv) and bool(ledger_line_inv)

    L: list[str] = []
    L.append("# Head-to-head — Ledger vs free OCR + rules")
    L.append("")
    L.append(
        f"Corpus `{ledger['corpus']}` ({ledger['split']} split, {ledger['n_documents']} "
        f"documents). Both sides scored on the **same documents, the same splits and the same "
        f"frozen normalisation spec** (`{ledger['normalisation_spec_hash']}`)."
    )
    L.append("")
    L.append(
        "The baseline is RapidOCR (PaddleOCR models) plus a label-keyed rule set — "
        "deliberately a stronger baseline than Tesseract, so that beating it means more."
    )
    L.append("")

    L.append("## Accuracy")
    L.append("")
    L.append("| Metric | Free OCR + rules | **Ledger** | Delta |")
    L.append("|---|---|---|---|")

    b_em = base["field_exact_match"]
    l_em = lm.get("field_exact_match_scalar") if shared_scope else lm["field_exact_match"]
    scope = "scalar fields — the set both sides attempt" if shared_scope else "all fields"
    L.append(
        f"| Field exact match *({scope})* | {_pct(b_em)} | **{_pct(l_em)}** | "
        f"{((l_em or 0) - b_em) * 100:+.1f} pp |"
    )

    b_fi = base["false_invention_rate"]
    l_fi = ledger_scalar_inv.get("rate") if shared_scope else lm["false_invention_rate"]
    L.append(
        f"| **False-invention rate** *({scope}, lower is better)* | {_pct(b_fi)} | "
        f"**{_pct(l_fi)}** | {((l_fi or 0) - b_fi) * 100:+.1f} pp |"
    )
    n_ledger_absent = (
        int(ledger_scalar_inv.get("n_absent", 0)) if shared_scope
        else lm["n_absent_gold_fields"]
    )
    L.append(
        f"| Absent fields available to measure it | {base['n_absent_gold_fields']} | "
        f"{n_ledger_absent} | — |"
    )
    L.append("")
    if shared_scope:
        L.append(
            f"> Restricted to the **shared scope** on purpose. The baseline has no table "
            f"support, so an aggregate comparison would pit "
            f"{lm.get('n_absent_gold_fields')} of Ledger's absent fields against "
            f"{base['n_absent_gold_fields']} of the baseline's and call the difference a "
            f"result. Ledger's line items are reported below as work the baseline does not "
            f"attempt at all."
        )
        L.append("")
        L.append("| Line items — attempted by Ledger only | Value |")
        L.append("|---|---|")
        L.append(f"| Exact match | {_pct(lm.get('field_exact_match_line_item'))} |")
        L.append(
            f"| False-invention rate | {_pct(ledger_line_inv.get('rate'))} "
            f"({int(ledger_line_inv.get('n_invented', 0))} of "
            f"{int(ledger_line_inv.get('n_absent', 0))}) |"
        )
        L.append("| Baseline | ❌ does not extract line items |")
        L.append("")

    L.append("## The dimension accuracy cannot show")
    L.append("")
    L.append("| Capability | Free OCR + rules | **Ledger** |")
    L.append("|---|---|---|")
    L.append("| Per-field confidence | ❌ none — every answer equally certain "
             "| ✅ fused from 7 signals |")
    L.append("| Knows which answers to trust | ❌ | ✅ |")
    certified_cell = (
        f"✅ α={cert['alpha']}, δ={cert['delta']} ({cert['tier']})" if cert
        else "⚠️ not certified on this run"
    )
    L.append("| Certified error bound on accepted fields "
             "| ❌ impossible without a confidence model "
             f"| {certified_cell} |")
    L.append("| Provenance (page + position) | ❌ | ✅ computed, not model-reported |")
    L.append("| Detects a value that is not on the page | ❌ | ✅ deterministic anchor |")
    L.append("| Cost per 1,000 documents | $0.00 | "
             f"${ledger['cost_per_1000_docs']:.2f} |")
    L.append("")
    L.append(
        "> The baseline is free, and on a pure accuracy table that looks like a real trade-off. "
        "It is not. A pipeline that cannot rank its own answers gives you no way to skip the "
        "human review step, which is the entire cost being optimised. Its "
        f"**{_pct(b_fi)} invention rate** means it fabricates values for absent fields and "
        "presents them exactly as confidently as the correct ones."
    )
    L.append("")

    if cert:
        L.append("## What Ledger can actually automate")
        L.append("")
        L.append("| Metric | Value |")
        L.append("|---|---|")
        L.append(f"| Field coverage @ risk ≤ {cert['alpha']} | {_pct(lm.get('coverage'))} |")
        L.append(f"| Document straight-through | {_pct(stp.get('stp'))} |")
        L.append(f"| Observed selective risk | {lm.get('selective_risk', 0):.4f} |")
        L.append(f"| Silent failures (accepted but wrong docs) | "
                 f"{int(stp.get('n_silent_failures', 0))} |")
        L.append("")
        L.append(
            "> The baseline has no equivalent row. It cannot auto-accept a subset at a bounded "
            "error rate at any coverage, because it has no basis on which to choose the subset."
        )
        L.append("")

    L.append("## Per field")
    L.append("")
    L.append("| Field | OCR P | OCR R | Ledger P | Ledger R |")
    L.append("|---|---|---|---|---|")
    for name in sorted(set(base["per_field"]) | set(lm.get("per_field", {}))):
        b = base["per_field"].get(name, {})
        l_ = lm.get("per_field", {}).get(name, {})
        L.append(
            f"| `{name}` | {_pct(b.get('precision'))} | {_pct(b.get('recall'))} | "
            f"**{_pct(l_.get('precision'))}** | **{_pct(l_.get('recall'))}** |"
        )
    L.append("")

    L.append("## Provenance")
    L.append("")
    L.append(f"- Ledger report: `{args.ledger.name}` · model `{ledger['model']}` · "
             f"backend `{ledger['backend']}`")
    L.append(f"- Baseline report: `{args.baseline.name}` · `{base['baseline']}`")
    L.append(f"- Normalisation spec: `{ledger['normalisation_spec_hash']}`")
    L.append(f"- Split manifest: `{ledger['split_manifest_hash']}`")
    L.append("")
    L.append(
        "Reproduce: `make corpus-hard && make bench && python scripts/ocr_baseline.py ...`"
    )
    L.append("")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L[:30]))
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
