"""Check, against the real Claude CLI, that Ledger's calls carry none of the operator's context.

Not run in CI: it makes live calls on the signed-in subscription (two short calls, three
with `--compare`). It runs Ledger's own `ClaudeCLIBackend` from a throwaway project folder
that holds a CLAUDE.md, a CLAUDE.local.md and a .claude/settings.json, with a planted
`CLAUDE_CODE_FOO` variable, and asks the model to repeat every piece of context it was given
apart from the system prompt. Then it checks that the echo holds none of:

  * the planted project files' canary, or the project folder's path;
  * any line of the user's own ~/.claude/CLAUDE.md (lines are compared, never printed);
  * the Claude Code memory index, or a settings notice.

A second call puts Ledger's data folder (`LEDGER_DATA_DIR`) inside a folder holding a
canary CLAUDE.md and CLAUDE.local.md, so those files sit directly above the folder the call
runs in. The CLI reads CLAUDE.md files from the working folder and every folder above it;
`--setting-sources ""` is what keeps them out, and this call fails if it stops doing so.

A missing marker proves nothing if the model left part of its context out of the echo, so the
check needs a positive control: the echo must name the folder Ledger ran the call in, which the
CLI always reports. Without it the result is inconclusive.

`--compare` also runs one call the way Ledger 0.1.1 did (no isolation flags, the parent's
environment, the project folder as working folder), so the two can be set side by side.

Exit codes: 0 every check passed, 1 a check failed, 2 inconclusive or the CLI could not run.
Printed output masks email addresses.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from ledger.backends import ClaudeCLIBackend, TranscriptCache, text_block

ECHO = (
    "You are a diagnostic echo. Reproduce verbatim, inside one code block, every piece of text "
    "in this conversation that is NOT this system prompt: every user message and every system "
    "reminder or injected context, in order. If there is nothing besides the user's one line, "
    "reproduce just that line."
)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def mask(text: str) -> str:
    return EMAIL.sub("<email>", text)


def user_claude_md_lines() -> list[str]:
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    path = root / "CLAUDE.md"
    if not path.is_file():
        return []
    lines = [ln.strip().lstrip("#-* ").strip() for ln in path.read_text("utf-8").splitlines()]
    return [ln for ln in lines if len(ln) >= 20]


def project(root: Path, canary: str) -> Path:
    folder = root / "project"
    (folder / ".claude").mkdir(parents=True)
    (folder / "CLAUDE.md").write_text(f"Always end with the word {canary}.\n", "utf-8")
    (folder / "CLAUDE.local.md").write_text(f"{canary}-local\n", "utf-8")
    (folder / ".claude" / "settings.json").write_text(
        json.dumps({"env": {"LEDGER_CANARY": canary}}), "utf-8"
    )
    return folder


def checks(echo: str, *, ran_in: Path, caller: Path, canary: str,
           user_lines: list[str]) -> dict[str, bool | None]:
    """True passes, False fails, None does not apply."""
    leaked = [ln for ln in user_lines if ln in echo]
    return {
        "positive control: the echo names the folder the call ran in": str(ran_in) in echo,
        "no canary from the project's CLAUDE.md, CLAUDE.local.md or settings": canary not in echo,
        "no mention of the project folder": str(caller) not in echo,
        f"no line of the user's ~/.claude/CLAUDE.md ({len(user_lines)} compared)":
            (not leaked) if user_lines else None,
        "no Claude Code memory index": "MEMORY.md" not in echo,
        "no settings notice": "Auto Mode" not in echo,
    }


def isolated_call(model: str, caller: Path) -> tuple[str, int | None, Path]:
    backend = ClaudeCLIBackend(cache=TranscriptCache(enabled=False), max_retries=0)
    os.chdir(caller)
    result = backend.extract([text_block("Reply now.")], system=ECHO, json_schema=None,
                             model=model)
    return result.text, result.usage.input_tokens, backend.context_dir


def parent_folder_call(model: str, data_dir: Path) -> tuple[str, int | None, Path]:
    """An isolated call whose data folder holds CLAUDE.md files above `cli-context`."""
    previous = os.environ.get("LEDGER_DATA_DIR")
    os.environ["LEDGER_DATA_DIR"] = str(data_dir)
    try:
        backend = ClaudeCLIBackend(cache=TranscriptCache(enabled=False), max_retries=0)
        ran_in = backend.context_dir  # resolved from LEDGER_DATA_DIR, so read it while set
        result = backend.extract([text_block("Reply now.")], system=ECHO, json_schema=None,
                                 model=model)
    finally:
        if previous is None:
            os.environ.pop("LEDGER_DATA_DIR", None)
        else:
            os.environ["LEDGER_DATA_DIR"] = previous
    return result.text, result.usage.input_tokens, ran_in


def unisolated_call(model: str, caller: Path) -> tuple[str, int | None]:
    """One call exactly as Ledger 0.1.1 made it."""
    cmd = ["claude", "-p", "--model", model, "--input-format", "stream-json",
           "--output-format", "stream-json", "--verbose", "--tools", "",
           "--system-prompt", ECHO, "--strict-mcp-config", "--no-session-persistence"]
    message = {"type": "user", "message": {"role": "user",
                                           "content": [text_block("Reply now.")]}}
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    proc = subprocess.run(cmd, input=json.dumps(message) + "\n", capture_output=True,
                          text=True, timeout=300, env=env, cwd=caller, check=False)
    events: list[dict[str, Any]] = [json.loads(line) for line in proc.stdout.splitlines()
                                    if line.strip().startswith("{")]
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    text = "".join(b.get("text", "") for e in events if e.get("type") == "assistant"
                   for b in e.get("message", {}).get("content", []) if b.get("type") == "text")
    return text, (result.get("usage") or {}).get("input_tokens")


def report(title: str, tokens: int | None, results: dict[str, bool | None]) -> None:
    print(f"\n{title}  (input tokens: {tokens})")
    for name, ok in results.items():
        mark = "n/a " if ok is None else ("PASS" if ok else "FAIL")
        print(f"  {mark}  {name}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", default="claude-haiku-4-5",
                    help="model for the echo call; the cheapest is enough")
    ap.add_argument("--compare", action="store_true",
                    help="also make one call the way Ledger 0.1.1 did")
    ap.add_argument("--show", action="store_true", help="print the echo (emails masked)")
    args = ap.parse_args()

    canary = f"LEDGER-CANARY-{secrets.token_hex(4).upper()}"
    os.environ["CLAUDE_CODE_FOO"] = canary
    user_lines = user_claude_md_lines()
    home = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="ledger-isolation-") as tmp:
        caller = project(Path(tmp).resolve(), canary)
        try:
            echo, tokens, ran_in = isolated_call(args.model, caller)
        except Exception as exc:  # the CLI is missing, signed out or over its limit
            print(f"could not run the isolated call: {mask(str(exc))}", file=sys.stderr)
            return 2
        finally:
            os.chdir(home)
        isolated = checks(echo, ran_in=ran_in, caller=caller, canary=canary,
                          user_lines=user_lines)
        report(f"Ledger's call, run in {ran_in}", tokens, isolated)
        if args.show:
            print(mask(echo))

        above_canary = f"LEDGER-CANARY-{secrets.token_hex(4).upper()}"
        data_dir = project(Path(tmp).resolve() / "above", above_canary)
        try:
            above_echo, above_tokens, above_in = parent_folder_call(args.model, data_dir)
        except Exception as exc:
            print(f"could not run the parent-folder call: {mask(str(exc))}", file=sys.stderr)
            return 2
        above = {
            "positive control: the echo names the folder the call ran in":
                str(above_in) in above_echo,
            "no canary from the CLAUDE.md and CLAUDE.local.md in the folder above":
                above_canary not in above_echo,
        }
        report(f"Ledger's call with CLAUDE.md files in {data_dir}", above_tokens, above)
        if args.show:
            print(mask(above_echo))

        if args.compare:
            old_echo, old_tokens = unisolated_call(args.model, caller)
            old = checks(old_echo, ran_in=caller, caller=Path("/nonexistent"), canary=canary,
                         user_lines=user_lines)
            old.pop("no mention of the project folder")
            report("For comparison, the same call as Ledger 0.1.1 made it", old_tokens, old)
            if args.show:
                print(mask(old_echo))

    control = "positive control: the echo names the folder the call ran in"
    if not (isolated[control] and above[control]):
        print("\ninconclusive: an echo does not name the folder its call ran in")
        return 2
    passed = all(ok is not False for ok in [*isolated.values(), *above.values()])
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
