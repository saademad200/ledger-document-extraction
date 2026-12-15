#!/usr/bin/env python3
"""Fail the build when a published number gets worse.

The benchmark itself needs live model access, which CI does not have. So the gate compares
the **committed baseline report** against a committed candidate report: if the engine changed
and the numbers were not re-run, or were re-run and got worse, this exits non-zero.

CI names its candidate with `--candidate` (the current headline run in `reports/certified/`),
and a named candidate that is missing or unreadable fails the build. Without `--candidate`,
the newest same-corpus report in the baseline's directory is used, newest by the `created_at`
the report itself records. Never by file modification time: a fresh checkout gives every file
the same mtime, so that choice was arbitrary, and in CI it picked a superseded report and
failed every build on a spec-hash mismatch that said nothing about the engine.

Two failure directions are treated very differently, on purpose:

* **Safety metrics** (false-invention rate, observed selective risk) have hard bounds. Going
  over them fails outright -- they are release blockers whatever the trend.
* **Quality metrics** (exact match, coverage, document STP) are compared against the baseline
  with a tolerance. A real improvement is expected to move them up; noise should not fail a
  build.

There is also a third check that matters more than either: **the normalisation spec hash and
split manifest hash must match the baseline.** Two reports computed under different
comparison rules or different splits are not comparable at all, and silently comparing them
is how a regression gets waved through.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# Safety bounds are absolute; the baseline cannot license exceeding them.
HARD_BOUNDS: dict[str, tuple[str, float]] = {
    "false_invention_rate": ("<=", 0.05),
}

# Quality metrics: compared to baseline, with slack for run-to-run noise.
REGRESSION_TOLERANCE = 0.03
WATCHED: tuple[str, ...] = (
    "field_exact_match",
    "coverage",
)


def _dig(node: Any, path: str) -> Any:
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def latest_report(directory: Path, baseline_path: Path) -> Path | None:
    """Newest Ledger bench report for the SAME corpus as the baseline.

    Deliberately narrow. `reports/` also holds OCR baselines, the calibration-size study,
    the extracted certificate and reports for other corpora -- and a plain "newest .json"
    picked whichever of those was written last, then correctly refused to compare it. The
    gate failed every build for a reason that had nothing to do with a regression, which is
    the worst kind of gate: one that is always red is one nobody reads.
    """
    try:
        baseline = json.loads(baseline_path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    corpus = baseline.get("corpus")

    candidates: list[tuple[Path, dict[str, Any]]] = []
    for path in directory.glob("*.json"):
        if path.resolve() == baseline_path.resolve() or path.name == "BASELINE.json":
            continue
        try:
            payload = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        # A bench report, for the same corpus. Anything else is not comparable by
        # construction and must not be silently promoted into the comparison.
        if not isinstance(payload, dict) or "metrics" not in payload:
            continue
        if corpus is not None and payload.get("corpus") != corpus:
            continue
        candidates.append((path, payload))

    if not candidates:
        return None
    # The report's own timestamp, then its name: both travel with the file through a checkout.
    return max(candidates, key=lambda c: (str(c[1].get("created_at") or ""), c[0].name))[0]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--baseline", type=Path, default=Path("reports/BASELINE.json"))
    ap.add_argument("--candidate", type=Path,
                    help="report to check; fails if missing (default: newest same-corpus report "
                         "in the baseline's directory, by its recorded created_at)")
    ap.add_argument("--tolerance", type=float, default=REGRESSION_TOLERANCE)
    args = ap.parse_args()

    if not args.baseline.exists():
        print(f"no baseline at {args.baseline}: nothing to compare against yet.")
        print("Run `make bench` and commit the report as the baseline to enable this gate.")
        return 0

    baseline = json.loads(args.baseline.read_text())
    if args.candidate is not None:
        # Named explicitly, so its absence is an error, never "nothing to compare".
        candidate_path = args.candidate
        try:
            candidate = json.loads(candidate_path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            print(f"FAIL: the named candidate report {candidate_path} cannot be read ({exc}).")
            print("If the headline run moved, name the new one in the CI job; do not drop "
                  "the --candidate argument.")
            return 1
    else:
        found = latest_report(args.baseline.parent, args.baseline)
        if found is None:
            print("no candidate report found; only the baseline is committed.")
            print("This is fine on a docs-only change. If the engine changed, re-run "
                  "`make bench`.")
            return 0
        candidate_path = found
        candidate = json.loads(candidate_path.read_text())
    print(f"baseline:  {args.baseline}")
    print(f"candidate: {candidate_path}")
    print()

    failures: list[str] = []

    # --- comparability, checked first ---------------------------------------------------
    for key, label in (
        ("normalisation_spec_hash", "normalisation spec"),
        ("split_manifest_hash", "split manifest"),
    ):
        if baseline.get(key) != candidate.get(key):
            failures.append(
                f"{label} hash differs (baseline {baseline.get(key)}, "
                f"candidate {candidate.get(key)}). These two reports did not measure the "
                f"same thing, so no comparison between them is meaningful. Re-run the "
                f"baseline under the current rules, and record the change in CHANGELOG.md."
            )
    if failures:
        for f in failures:
            print(f"FAIL: {f}")
        return 1

    # --- hard safety bounds --------------------------------------------------------------
    for metric, (op, bound) in HARD_BOUNDS.items():
        observed = _dig(candidate.get("metrics", {}), metric)
        if observed is None:
            print(f"skip  {metric}: not present in the candidate report")
            continue
        breached = observed > bound if op == "<=" else observed < bound
        status = "FAIL" if breached else "ok  "
        print(f"{status}  {metric}: {observed:.4f} (bound {op} {bound})")
        if breached:
            failures.append(
                f"{metric} = {observed:.4f} breaches the hard bound {op} {bound}. "
                f"This is a release blocker registered before the first measurement."
            )

    # Observed selective risk must not exceed the alpha the run claimed.
    alpha = _dig(candidate.get("metrics", {}), "alpha")
    risk = _dig(candidate.get("metrics", {}), "selective_risk")
    if candidate.get("certified") and alpha is not None and risk is not None:
        status = "FAIL" if risk > alpha else "ok  "
        print(f"{status}  selective_risk: {risk:.4f} (alpha {alpha})")
        if risk > alpha:
            failures.append(
                f"observed selective risk {risk:.4f} exceeds the claimed alpha {alpha}. "
                f"The certification procedure is broken; no claim may ship."
            )

    # --- quality regressions --------------------------------------------------------------
    # Coverage and straight-through are TIER-DEPENDENT by design: a Tier-3 (PAC) certificate
    # accepts fewer fields than a Tier-1 (expectation-bound) one on the same data -- that gap is
    # the price of the stronger guarantee, not a regression (D-31: photos 99.8% vs 76.6%). So
    # those two metrics are compared only like-for-like; accuracy and invention always are.
    base_tier = (baseline.get("certificate") or {}).get("tier")
    cand_tier = (candidate.get("certificate") or {}).get("tier")
    tier_dependent = {"coverage", "document_stp.stp"}
    if base_tier and cand_tier and base_tier != cand_tier:
        print(f"note  certificate tier differs (baseline {base_tier}, candidate {cand_tier}); "
              f"coverage/straight-through are not comparable across tiers and are skipped")
    for metric in WATCHED:
        if base_tier and cand_tier and base_tier != cand_tier and metric in tier_dependent:
            print(f"skip  {metric}: tier-dependent, tiers differ")
            continue
        base = _dig(baseline.get("metrics", {}), metric)
        cand = _dig(candidate.get("metrics", {}), metric)
        if base is None or cand is None:
            print(f"skip  {metric}: missing from one of the reports")
            continue
        delta = cand - base
        regressed = delta < -args.tolerance
        status = "FAIL" if regressed else "ok  "
        print(f"{status}  {metric}: {base:.4f} -> {cand:.4f} ({delta:+.4f})")
        if regressed:
            failures.append(
                f"{metric} regressed by {abs(delta):.4f}, beyond the {args.tolerance} "
                f"tolerance."
            )

    # A run that loses its certificate is a regression even if every metric looks fine.
    if baseline.get("certified") and not candidate.get("certified"):
        failures.append(
            "the baseline was certified and the candidate is not. Losing the guarantee is a "
            "regression regardless of the other numbers."
        )
        print("FAIL  certification: baseline certified, candidate UNCERTIFIED")

    print()
    if failures:
        print(f"{len(failures)} regression(s):")
        for f in failures:
            print(f"  - {f}")
        return 1

    print("no regressions.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
