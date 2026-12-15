#!/usr/bin/env python3
"""Probe what the zero-added-cost Claude backend can actually do.

Every capability claim in docs/RESEARCH.md §3 is produced by this script. It exists so the
claims are re-runnable rather than asserted -- if a future CLI version breaks one of them,
this is what tells us.

Runs against the Claude Code CLI in headless mode using a personal subscription (no API key).
Deliberately uses the cheapest model by default: this checks capability, not quality.

    python scripts/probe_backend.py            # all probes, claude-haiku-4-5
    python scripts/probe_backend.py --model claude-sonnet-5
    python scripts/probe_backend.py --only schema

Exit code 0 if every probe reached a definite verdict, 1 if a probe errored unexpectedly.
A probe that returns a *negative* result (feature absent) is still a success: we learned it.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CLI_TIMEOUT_S = 300

# The fixture is generated rather than committed so the repo carries no binary blobs and the
# ground truth is defined in one place, here.
FIXTURE_LINES = [
    "ACME SUPPLIES LTD",
    "Invoice No: INV-2026-0871",
    "Date: 2026-03-14",
    "Subtotal: 1,140.00",
    "VAT 20%: 228.00",
    "TOTAL DUE: 1,368.00",
]
GROUND_TRUTH = {"invoice_number": "INV-2026-0871", "total_due": 1368.0, "vat": 228.0}


@dataclass
class ProbeResult:
    name: str
    supported: bool | None  # None = could not determine
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def render(self) -> str:
        mark = {True: "PASS", False: "ABSENT", None: "UNKNOWN"}[self.supported]
        return f"[{mark:>7}] {self.name}: {self.detail}"


# --------------------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------------------


def make_png(path: Path) -> None:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (700, 260), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(FIXTURE_LINES):
        draw.text((30, 30 + i * 40), line, fill="black")
    img.save(path)


def make_pdf(path: Path) -> None:
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=(595, 400))
    c.setFont("Helvetica", 12)
    for i, line in enumerate(FIXTURE_LINES):
        c.drawString(40, 350 - i * 40, line)
    c.save()


def b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode()


# --------------------------------------------------------------------------------------
# CLI invocation
# --------------------------------------------------------------------------------------


def call_cli(content_blocks: list[dict], *, model: str, system: str,
             json_schema: dict | None = None) -> dict:
    """Invoke `claude -p` with a full content-block message and return parsed stream events.

    Uses --input-format stream-json because that is the only way to send image/document
    content blocks; the CLI then *requires* --output-format stream-json, so we parse events.
    """
    message = {"type": "user", "message": {"role": "user", "content": content_blocks}}

    cmd = [
        "claude", "-p",
        "--model", model,
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--verbose",
        "--tools", "",                    # a completion backend, not an agent
        "--system-prompt", system,        # replace, never append
        "--strict-mcp-config",
    ]
    if json_schema is not None:
        cmd += ["--json-schema", json.dumps(json_schema)]

    # An inherited ANTHROPIC_API_KEY would silently bill a key instead of the subscription,
    # and would make the zero-cost claim false without any visible symptom.
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}

    proc = subprocess.run(
        cmd,
        input=json.dumps(message) + "\n",
        capture_output=True,
        text=True,
        timeout=CLI_TIMEOUT_S,
        env=env,
    )

    events = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    if not events:
        raise RuntimeError(f"no events from CLI (rc={proc.returncode}): {proc.stderr[:400]}")
    return {"events": events, "stderr": proc.stderr, "returncode": proc.returncode}


def assistant_text_blocks(events: list[dict]) -> list[dict]:
    """Every text block across assistant messages.

    Deliberately not the `result` field: with citations enabled the response splits into
    multiple text blocks and `result` holds only the last one. See RESEARCH.md §3.1.
    """
    blocks = []
    for ev in events:
        if ev.get("type") == "assistant":
            blocks.extend(b for b in ev["message"]["content"] if b.get("type") == "text")
    return blocks


def result_event(events: list[dict]) -> dict:
    for ev in reversed(events):
        if ev.get("type") == "result":
            return ev
    return {}


# --------------------------------------------------------------------------------------
# Probes
# --------------------------------------------------------------------------------------


def probe_vision(png: Path, model: str) -> ProbeResult:
    """Can the subscription backend see an image at all? Everything depends on this."""
    out = call_cli(
        [
            {"type": "image",
             "source": {"type": "base64", "media_type": "image/png", "data": b64(png)}},
            {"type": "text",
             "text": "Read this document image. Return ONLY the total due amount as a "
                     "bare number."},
        ],
        model=model,
        system="You read document images and answer exactly.",
    )
    text = " ".join(b["text"] for b in assistant_text_blocks(out["events"]))
    ok = "1368" in text.replace(",", "")
    res = result_event(out["events"])
    return ProbeResult(
        "vision (image content block)",
        ok,
        f"read the image correctly -> {text.strip()[:60]!r}" if ok
        else f"did not return the known value; got {text.strip()[:80]!r}",
        {"cost_usd": res.get("total_cost_usd"), "usage": res.get("usage", {})},
    )


def probe_pdf(pdf: Path, model: str) -> ProbeResult:
    """Native PDF document blocks -- avoids rasterising text-layer PDFs ourselves."""
    out = call_cli(
        [
            {"type": "document",
             "source": {"type": "base64", "media_type": "application/pdf", "data": b64(pdf)},
             "title": "invoice.pdf"},
            {"type": "text", "text": "What is the TOTAL DUE? Return only the number."},
        ],
        model=model,
        system="You extract data from documents.",
    )
    text = " ".join(b["text"] for b in assistant_text_blocks(out["events"]))
    ok = "1368" in text.replace(",", "")
    return ProbeResult(
        "pdf (document content block)",
        ok,
        "PDF accepted and read" if ok else f"unexpected answer {text.strip()[:80]!r}",
    )


def probe_citations(pdf: Path, model: str) -> ProbeResult:
    """Would give page-level provenance for free -- if it populated.

    A negative here is a real finding, not a failure: it is why provenance is deterministic
    (we locate values in the page text ourselves) rather than model-reported.
    """
    out = call_cli(
        [
            {"type": "document",
             "source": {"type": "base64", "media_type": "application/pdf", "data": b64(pdf)},
             "citations": {"enabled": True},
             "title": "invoice.pdf"},
            {"type": "text",
             "text": "What is the TOTAL DUE and the invoice number? Cite the source."},
        ],
        model=model,
        system="You extract data from documents and cite the source passage.",
    )
    blocks = assistant_text_blocks(out["events"])
    cited = [b for b in blocks if b.get("citations")]
    field_present = any("citations" in b for b in blocks)

    if cited:
        return ProbeResult("citations (page provenance)", True,
                           f"{len(cited)} cited block(s) returned", {"blocks": cited[:2]})
    detail = ("citations field plumbs through but came back empty -- provenance must be "
              "computed deterministically" if field_present else
              "no citations field on any block")
    return ProbeResult("citations (page provenance)", False, detail,
                       {"n_text_blocks": len(blocks)})


def probe_multiblock(pdf: Path, model: str) -> ProbeResult:
    """The `result` trap: does `result` equal the full response, or just the last block?

    If these diverge, any pipeline reading `result` is a confident-wrong generator.
    """
    out = call_cli(
        [
            {"type": "document",
             "source": {"type": "base64", "media_type": "application/pdf", "data": b64(pdf)},
             "citations": {"enabled": True},
             "title": "invoice.pdf"},
            {"type": "text",
             "text": "What is the TOTAL DUE and the invoice number? Cite the source."},
        ],
        model=model,
        system="You extract data from documents and cite the source passage.",
    )
    blocks = assistant_text_blocks(out["events"])
    joined = "".join(b["text"] for b in blocks)
    result_field = result_event(out["events"]).get("result", "")
    diverged = len(blocks) > 1 and result_field.strip() != joined.strip()
    return ProbeResult(
        "result-field fidelity",
        not diverged,
        (f"TRAP CONFIRMED: {len(blocks)} text blocks, `result`={result_field[:20]!r} but full "
         f"text is {len(joined)} chars -- parse content blocks, never `result`")
        if diverged else
        f"`result` matched the joined content blocks ({len(blocks)} block(s))",
        {"n_blocks": len(blocks), "result_field": result_field[:120]},
    )


def probe_schema(png: Path, model: str) -> ProbeResult:
    """Schema-enforced structured output -- the whole 'config-driven' premise rests on this."""
    schema = {
        "type": "object",
        "properties": {
            "invoice_number": {"type": "string"},
            "total_due": {"type": "number"},
            "vat": {"type": "number"},
        },
        "required": ["invoice_number", "total_due", "vat"],
        "additionalProperties": False,
    }
    out = call_cli(
        [
            {"type": "image",
             "source": {"type": "base64", "media_type": "image/png", "data": b64(png)}},
            {"type": "text", "text": "Extract the requested fields from the document image."},
        ],
        model=model,
        system="Extract the requested fields from the document image.",
        json_schema=schema,
    )
    res = result_event(out["events"])
    structured = res.get("structured_output")
    if structured is None:
        return ProbeResult("json-schema structured output", False,
                           "no `structured_output` key on the result event")

    mismatches = {
        k: (structured.get(k), v) for k, v in GROUND_TRUTH.items()
        if not _matches(structured.get(k), v)
    }
    return ProbeResult(
        "json-schema structured output",
        True,
        f"validated object returned; {len(GROUND_TRUTH) - len(mismatches)}/{len(GROUND_TRUTH)} "
        f"fields match ground truth",
        {"structured_output": structured, "mismatches": mismatches,
         "cost_usd": res.get("total_cost_usd")},
    )


def _matches(got: Any, want: Any) -> bool:
    if isinstance(want, float):
        try:
            return abs(float(got) - want) < 1e-6
        except (TypeError, ValueError):
            return False
    return str(got).strip() == str(want)


PROBES = {
    "vision": (probe_vision, "png"),
    "pdf": (probe_pdf, "pdf"),
    "citations": (probe_citations, "pdf"),
    "multiblock": (probe_multiblock, "pdf"),
    "schema": (probe_schema, "png"),
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default="claude-haiku-4-5",
                    help="cheapest capable model by default; quota is a real consumable")
    ap.add_argument("--only", choices=sorted(PROBES), action="append",
                    help="run a subset (repeatable)")
    ap.add_argument("--json", type=Path, help="write full results here")
    args = ap.parse_args()

    if os.environ.get("ANTHROPIC_API_KEY"):
        print("note: ANTHROPIC_API_KEY is set in the environment; probes strip it so the "
              "subscription path is what actually gets measured.", file=sys.stderr)

    selected = args.only or list(PROBES)

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        fixtures = {"png": tmp / "invoice.png", "pdf": tmp / "invoice.pdf"}
        make_png(fixtures["png"])
        make_pdf(fixtures["pdf"])

        results: list[ProbeResult] = []
        errored = False
        for name in selected:
            fn, fixture = PROBES[name]
            try:
                results.append(fn(fixtures[fixture], args.model))
            except Exception as exc:  # a crashed probe is a real failure, not a verdict
                errored = True
                results.append(ProbeResult(name, None, f"probe raised: {exc}"))
            print(results[-1].render(), flush=True)

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(
            [{"name": r.name, "supported": r.supported, "detail": r.detail,
              "evidence": r.evidence} for r in results], indent=2))
        print(f"\nwrote {args.json}")

    return 1 if errored else 0


if __name__ == "__main__":
    raise SystemExit(main())
