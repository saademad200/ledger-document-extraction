"""Model backends -- one interface, two implementations.

`claude_cli` runs on a personal Claude subscription with **no API key**, which is what makes
the zero-added-cost constraint satisfiable. `anthropic_sdk` is the path a client runs on their
own key, and unlocks prompt caching, the Batch API and strict tool use.

Every rule in the CLI backend below was established by running `scripts/probe_backend.py`
against the real CLI, not by reading documentation. Four of them are traps that produce
*silently wrong* behaviour rather than errors:

1. **Never read the `result` field.** With multiple content blocks it holds only the last
   one -- a probe returned the literal string `"."` for a complete answer. Parse the
   `assistant` message content blocks.
2. **Sum all four usage fields.** The system prompt lands in `cache_creation_input_tokens`;
   reading only `input_tokens + output_tokens` under-reports by ~200x.
3. **Strip `ANTHROPIC_API_KEY` from the environment.** An inherited key silently bills a key
   instead of the subscription, making the zero-cost claim false with no visible symptom.
4. **There is no temperature or seed control.** Any determinism claim on this backend is
   false; reproducibility comes from the transcript cache and provenance says exactly that.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

__all__ = [
    "Backend",
    "BackendError",
    "BackendResult",
    "ClaudeCLIBackend",
    "TranscriptCache",
    "Usage",
    "document_block",
    "get_backend",
    "image_block",
    "text_block",
]

ContentBlock = dict[str, Any]

_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}


class BackendError(RuntimeError):
    """The backend failed to produce a usable response."""


# --- content blocks ---------------------------------------------------------------------


def text_block(text: str) -> ContentBlock:
    return {"type": "text", "text": text}


def image_block(path: str | Path) -> ContentBlock:
    p = Path(path)
    media = _MEDIA_TYPES.get(p.suffix.lower())
    if media is None or not media.startswith("image/"):
        raise ValueError(f"not a supported image type: {p.suffix!r}")
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": media,
            "data": base64.b64encode(p.read_bytes()).decode(),
        },
    }


def document_block(path: str | Path, *, title: str | None = None) -> ContentBlock:
    """A native PDF block. Claude reads PDFs directly -- no rasterisation needed."""
    p = Path(path)
    if p.suffix.lower() != ".pdf":
        raise ValueError(f"document blocks are PDF only, got {p.suffix!r}")
    block: ContentBlock = {
        "type": "document",
        "source": {
            "type": "base64",
            "media_type": "application/pdf",
            "data": base64.b64encode(p.read_bytes()).decode(),
        },
    }
    if title:
        block["title"] = title
    return block


# --- results ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Usage:
    """Token accounting. All four fields, because three of them are easy to miss."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    @property
    def total(self) -> int:
        """Every token the request actually consumed.

        Omitting the cache fields under-reports by ~200x on a cached system prompt, which
        turns any cost comparison into fiction.
        """
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_creation_input_tokens
            + self.cache_read_input_tokens
        )

    @classmethod
    def from_payload(cls, payload: dict[str, Any] | None) -> Usage:
        p = payload or {}
        return cls(
            input_tokens=int(p.get("input_tokens", 0) or 0),
            output_tokens=int(p.get("output_tokens", 0) or 0),
            cache_creation_input_tokens=int(p.get("cache_creation_input_tokens", 0) or 0),
            cache_read_input_tokens=int(p.get("cache_read_input_tokens", 0) or 0),
        )

    def as_dict(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_creation_input_tokens": self.cache_creation_input_tokens,
            "cache_read_input_tokens": self.cache_read_input_tokens,
            "total": self.total,
        }


@dataclass(frozen=True)
class BackendResult:
    """One model call's outcome."""

    structured: dict[str, Any] | None
    text: str
    usage: Usage
    cost_usd: float
    model: str
    backend: str
    duration_ms: int = 0
    cached: bool = False
    sampling_control: Literal["none", "temperature"] = "none"
    raw: dict[str, Any] = field(default_factory=dict)
    # `model` is the id that was REQUESTED (and is part of the cache key). `reported_model`
    # is the id the backend itself says served the call, or None when it did not say -- as
    # on every transcript cached before this field existed. They are kept apart because a
    # certificate is a statement about the model that produced its scores, and only the
    # backend's own report is evidence of which model that was.
    reported_model: str | None = None
    backend_version: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "structured": self.structured,
            "text": self.text,
            "usage": self.usage.as_dict(),
            "cost_usd": self.cost_usd,
            "model": self.model,
            "backend": self.backend,
            "duration_ms": self.duration_ms,
            "cached": self.cached,
            "sampling_control": self.sampling_control,
            "reported_model": self.reported_model,
            "backend_version": self.backend_version,
        }


class Backend(Protocol):
    name: str

    def extract(
        self,
        blocks: list[ContentBlock],
        *,
        system: str,
        json_schema: dict[str, Any] | None = None,
        model: str = "claude-sonnet-5",
    ) -> BackendResult: ...


# --- cache ------------------------------------------------------------------------------


class TranscriptCache:
    """Content-addressed cache of model responses.

    This is the *only* reproducibility mechanism we honestly have: the CLI backend exposes no
    temperature or seed, so identical inputs are not guaranteed to produce identical outputs.
    A cache hit reproduces a previous run exactly; it does not make the model deterministic,
    and provenance must not imply otherwise.

    Also the thing that makes re-running a benchmark free, which matters because quota is a
    real consumable.
    """

    def __init__(self, root: str | Path = ".ledger_cache", *, enabled: bool = True) -> None:
        self.root = Path(root)
        self.enabled = enabled
        if enabled:
            self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def key(
        blocks: list[ContentBlock],
        *,
        system: str,
        json_schema: dict[str, Any] | None,
        model: str,
        backend: str,
    ) -> str:
        # Base64 document payloads are hashed rather than embedded so the key stays small,
        # while still being sensitive to any change in the document bytes.
        digest_blocks = []
        for b in blocks:
            if "source" in b and isinstance(b["source"], dict) and "data" in b["source"]:
                copy = {k: v for k, v in b.items() if k != "source"}
                copy["source_digest"] = hashlib.sha256(
                    b["source"]["data"].encode()
                ).hexdigest()[:32]
                digest_blocks.append(copy)
            else:
                digest_blocks.append(b)

        payload = json.dumps(
            {
                "blocks": digest_blocks,
                "system": system,
                "schema": json_schema,
                "model": model,
                "backend": backend,
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    def get(self, key: str) -> BackendResult | None:
        if not self.enabled:
            return None
        path = self.root / f"{key}.json"
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return BackendResult(
            structured=data["structured"],
            text=data["text"],
            usage=Usage(**{k: v for k, v in data["usage"].items() if k != "total"}),
            cost_usd=data["cost_usd"],
            model=data["model"],
            backend=data["backend"],
            duration_ms=data.get("duration_ms", 0),
            cached=True,
            sampling_control=data.get("sampling_control", "none"),
            # Absent on entries written before it was recorded: read as "not reported",
            # never back-filled from the requested id, which would be a guess posing as a
            # measurement.
            reported_model=data.get("reported_model"),
            backend_version=data.get("backend_version"),
        )

    def put(self, key: str, result: BackendResult) -> None:
        if not self.enabled:
            return
        (self.root / f"{key}.json").write_text(
            json.dumps(result.as_dict(), indent=2), encoding="utf-8"
        )

    def stats(self) -> dict[str, int]:
        if not self.enabled or not self.root.exists():
            return {"entries": 0}
        return {"entries": len(list(self.root.glob("*.json")))}


# --- CLI backend ------------------------------------------------------------------------


class ClaudeCLIBackend:
    """Claude Code CLI in headless mode, authenticated by a personal subscription.

    Deliberately configured as a *completion* backend, not an agent: all tools disabled and
    the system prompt replaced rather than appended. Otherwise the thing being measured is
    Claude Code, not our engine.
    """

    name = "claude_cli"

    def __init__(
        self,
        *,
        cache: TranscriptCache | None = None,
        timeout_s: int = 300,
        binary: str = "claude",
        max_retries: int = 2,
    ) -> None:
        self.cache = cache if cache is not None else TranscriptCache()
        self.timeout_s = timeout_s
        self.binary = binary
        self.max_retries = max_retries

    def extract(
        self,
        blocks: list[ContentBlock],
        *,
        system: str,
        json_schema: dict[str, Any] | None = None,
        model: str = "claude-sonnet-5",
    ) -> BackendResult:
        key = TranscriptCache.key(
            blocks, system=system, json_schema=json_schema, model=model, backend=self.name
        )
        if (hit := self.cache.get(key)) is not None:
            return hit

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                result = self._invoke(blocks, system=system, json_schema=json_schema,
                                      model=model)
            except BackendError as exc:
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(2 ** attempt)
                    continue
                raise
            self.cache.put(key, result)
            return result

        raise BackendError(str(last_error))  # pragma: no cover - loop always returns/raises

    def _invoke(
        self,
        blocks: list[ContentBlock],
        *,
        system: str,
        json_schema: dict[str, Any] | None,
        model: str,
    ) -> BackendResult:
        message = {"type": "user", "message": {"role": "user", "content": blocks}}

        cmd = [
            self.binary, "-p",
            "--model", model,
            "--input-format", "stream-json",   # the only way to send image/document blocks
            "--output-format", "stream-json",  # which the CLI then requires
            "--verbose",
            "--tools", "",                     # completion backend, not an agent
            "--system-prompt", system,         # replace, never append
            "--strict-mcp-config",
            "--no-session-persistence",
        ]
        if json_schema is not None:
            cmd += ["--json-schema", json.dumps(json_schema)]

        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}

        started = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                input=json.dumps(message) + "\n",
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise BackendError(f"claude CLI timed out after {self.timeout_s}s") from exc
        except FileNotFoundError as exc:
            raise BackendError(
                f"{self.binary!r} not found on PATH; the CLI backend needs Claude Code "
                f"installed and logged in"
            ) from exc
        duration_ms = int((time.monotonic() - started) * 1000)

        events = _parse_stream(proc.stdout)
        if not events:
            raise BackendError(
                f"no events from claude CLI (rc={proc.returncode}): {proc.stderr[:500]}"
            )

        result_event = _last_result_event(events)
        if result_event.get("is_error"):
            raise BackendError(
                f"claude CLI reported an error: {result_event.get('result', '')[:400]}"
            )

        # Trap 1: join the assistant content blocks. `result` holds only the final block.
        text = "".join(
            b.get("text", "")
            for ev in events
            if ev.get("type") == "assistant"
            for b in ev.get("message", {}).get("content", [])
            if b.get("type") == "text"
        )

        structured = result_event.get("structured_output")
        if structured is None and json_schema is not None:
            structured = _salvage_json(text)

        return BackendResult(
            structured=structured,
            text=text,
            usage=Usage.from_payload(result_event.get("usage")),
            cost_usd=float(result_event.get("total_cost_usd", 0.0) or 0.0),
            model=model,
            backend=self.name,
            duration_ms=duration_ms,
            cached=False,
            sampling_control="none",  # no temperature/seed exists on this backend
            raw={"stop_reason": result_event.get("stop_reason")},
            reported_model=_reported_model(events, result_event),
            backend_version=_cli_version(events),
        )


def _parse_stream(stdout: str) -> list[dict[str, Any]]:
    events = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # the CLI may emit non-JSON diagnostics alongside the stream
    return events


def _last_result_event(events: list[dict[str, Any]]) -> dict[str, Any]:
    for ev in reversed(events):
        if ev.get("type") == "result":
            return ev
    return {}


def _reported_model(
    events: list[dict[str, Any]], result_event: dict[str, Any]
) -> str | None:
    """The model the CLI says served this call, from its own accounting.

    `modelUsage` (keyed by model, with a `canonicalModel`) is the primary source, the
    assistant messages' `model` the fallback. The `init` event's model is deliberately not
    used: it echoes the `--model` argument -- it read `no-such-model-xyz` on a call no model
    served -- so it is not evidence of anything. Several distinct models are joined with
    `+`, which matches no certificate and so routes the document to review rather than
    choosing one of them.

    On this CLI the reported id is the canonical name (`claude-sonnet-5`), not a dated
    snapshot, so a change made behind that name cannot be seen here; `ledger.drift` is the
    defence for that.
    """
    usage = result_event.get("modelUsage")
    if isinstance(usage, dict) and usage:
        names = {
            str((v.get("canonicalModel") if isinstance(v, dict) else None) or k)
            for k, v in usage.items()
        }
        return "+".join(sorted(names))
    names = {
        str(ev["message"]["model"])
        for ev in events
        if ev.get("type") == "assistant"
        and isinstance(ev.get("message"), dict)
        and ev["message"].get("model")
        and ev["message"]["model"] != "<synthetic>"
    }
    return "+".join(sorted(names)) if names else None


def _cli_version(events: list[dict[str, Any]]) -> str | None:
    for ev in events:
        if ev.get("type") == "system" and ev.get("subtype") == "init":
            version = ev.get("claude_code_version")
            return f"claude-code {version}" if version else None
    return None


def _salvage_json(text: str) -> dict[str, Any] | None:
    """Last-resort parse when schema enforcement did not return `structured_output`.

    Handles the fenced-markdown case (```json ... ```). Returning None is correct and
    expected: a caller must treat a failed parse as an extraction failure, never as an
    empty extraction, or every field silently becomes 'absent'.
    """
    body = text.strip()
    if "```" in body:
        chunks = body.split("```")
        for chunk in chunks[1:]:
            candidate = chunk.split("\n", 1)[-1] if chunk[:20].strip() in {"json", ""} else chunk
            try:
                parsed = json.loads(candidate.strip())
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed
    start, end = body.find("{"), body.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(body[start : end + 1])
        except json.JSONDecodeError:
            return None
        if isinstance(parsed, dict):
            return parsed
    return None


def get_backend(name: str = "claude_cli", **kwargs: Any) -> Backend:
    if name == "claude_cli":
        return ClaudeCLIBackend(**kwargs)
    if name == "anthropic_sdk":
        from ledger.backends_sdk import AnthropicSDKBackend

        return AnthropicSDKBackend(**kwargs)
    raise ValueError(f"unknown backend {name!r}; expected 'claude_cli' or 'anthropic_sdk'")
