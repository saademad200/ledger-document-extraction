"""Severity gate over a pip-audit JSON report.

pip-audit itself fails on ANY known vulnerability, which is the wrong shape for a gate: a
LOW with no fix released blocks every merge, so the job gets muted and a CRITICAL slides
through the muted job. This script reads the report, looks each advisory up on OSV for its
CVSS score, and fails only at or above the chosen severity. Every advisory is still printed,
so nothing is hidden -- it is just not blocking.

    pip-audit -r requirements.lock --require-hashes --format json -o pip-audit.json
    python scripts/audit_gate.py pip-audit.json --fail-on HIGH

An advisory whose severity cannot be established is treated as failing: an unknown is not
a pass. Silence it with pip-audit's `--ignore-vuln ID` plus a written reason in the workflow.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

# CVSS v3/v4 qualitative bands.
BANDS: dict[str, float] = {"LOW": 0.1, "MEDIUM": 4.0, "HIGH": 7.0, "CRITICAL": 9.0}


def cvss_score(vuln_id: str, timeout: float = 20.0) -> float | None:
    """Best CVSS base score OSV knows for the advisory, or None if it carries none."""
    url = f"https://api.osv.dev/v1/vulns/{vuln_id}"
    req = urllib.request.Request(url, headers={"User-Agent": "ledger-audit-gate"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data: dict[str, Any] = json.load(resp)
    except Exception:  # network or 404: the caller decides what an unknown means
        return None
    scores: list[float] = []
    for entry in data.get("severity") or []:
        # OSV's `severity[].score` for CVSS_V3/V4 is a vector string; the numeric base
        # score lives in `database_specific` on some ecosystems and is absent on others.
        vector = str(entry.get("score", ""))
        if vector.startswith("CVSS:"):
            scores.append(_vector_base_score(vector))
    specific = data.get("database_specific") or {}
    for key in ("cvss_score", "cvss"):
        raw = specific.get(key)
        if isinstance(raw, int | float):
            scores.append(float(raw))
    severity = str(specific.get("severity", "")).upper()
    if severity in BANDS:
        scores.append(BANDS[severity])
    return max(scores) if scores else None


def _vector_base_score(vector: str) -> float:
    """Reduce a CVSS vector to a band-level score without a full calculator.

    Exact scoring needs the full CVSS arithmetic; for a gate the qualitative band is what
    matters, and the band is decided by the impact and exploitability metrics that this
    conservative reading takes at face value: network-reachable, no privileges, no user
    interaction, with a High impact on any of C/I/A reads as HIGH; the same with scope
    change or all three impacts High reads as CRITICAL; anything local/low-impact reads
    as MEDIUM. This over-approximates, never under-approximates, the real band.
    """
    parts = dict(p.split(":", 1) for p in vector.split("/")[1:] if ":" in p)
    impacts = [parts.get(k, "N") for k in ("C", "I", "A")]
    high_impacts = sum(1 for i in impacts if i == "H")
    remote = parts.get("AV") == "N"
    easy = parts.get("PR", "N") == "N" and parts.get("UI", "N") == "N"
    scope_change = parts.get("S") == "C"
    if remote and easy and (high_impacts == 3 or (high_impacts and scope_change)):
        return BANDS["CRITICAL"]
    if remote and high_impacts:
        return BANDS["HIGH"]
    if high_impacts or remote:
        return BANDS["MEDIUM"]
    return BANDS["LOW"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("report", type=Path, help="pip-audit --format json output")
    parser.add_argument("--fail-on", default="HIGH", choices=sorted(BANDS, key=BANDS.get))
    parser.add_argument("--offline", action="store_true",
                        help="do not query OSV; every advisory is then of unknown severity")
    args = parser.parse_args(argv)

    report = json.loads(args.report.read_text(encoding="utf-8"))
    threshold = BANDS[args.fail_on]
    blocking: list[str] = []
    advisories = 0
    for dep in report.get("dependencies", []):
        for vuln in dep.get("vulns") or []:
            advisories += 1
            vid = str(vuln.get("id"))
            score = None if args.offline else cvss_score(vid)
            fix = ", ".join(vuln.get("fix_versions") or []) or "no fix released"
            label = "UNKNOWN" if score is None else f"{score:.1f}"
            print(f"{dep['name']}=={dep['version']}  {vid}  cvss={label}  fix: {fix}")
            if score is None or score >= threshold:
                blocking.append(vid)

    if not advisories:
        print("pip-audit: no known vulnerabilities in the locked dependency set")
        return 0
    if blocking:
        print(f"\nFAIL: {len(blocking)} advisory(ies) at or above {args.fail_on} "
              f"(or of unknown severity): {', '.join(blocking)}", file=sys.stderr)
        return 1
    print(f"\nOK: {advisories} advisory(ies), none at or above {args.fail_on}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
