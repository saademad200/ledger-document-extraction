"""Anthropic SDK backend -- the production path, running on the client's own key.

The CLI backend is what *we* benchmark on, because it costs nothing beyond an existing
subscription. This is what a client deploys, and it unlocks the things the CLI cannot
reach: prompt caching on the stable schema prefix, the Batch API at half price, the Files API,
and strict tool use.

Kept in its own module so `anthropic` stays an optional dependency: the engine, its tests and
its benchmark all run with the package absent.
"""

from __future__ import annotations

import json
import time
from typing import Any

from ledger.backends import (
    CONTEXT_ISOLATION,
    BackendError,
    BackendResult,
    ContentBlock,
    TranscriptCache,
    Usage,
)

__all__ = ["AnthropicSDKBackend"]

_EXTRACT_TOOL = "emit_extraction"


class AnthropicSDKBackend:
    """Messages API backend using schema-enforced tool use.

    Schema enforcement goes through a `strict: true` tool rather than `output_config.format`
    because strict tool use guarantees the input validates exactly against our JSON Schema,
    and because `output_config.format` is mutually exclusive with citations -- keeping the
    door open for citations as an *extra* signal later, without them ever becoming the
    provenance of record.
    """

    name = "anthropic_sdk"
    # The Messages API receives exactly the request Ledger builds: there is no operator
    # context for this backend to add, so its calls are isolated by construction (D-38).
    context_isolation = CONTEXT_ISOLATION

    def __init__(
        self,
        *,
        cache: TranscriptCache | None = None,
        api_key: str | None = None,
        max_tokens: int = 8192,
        cache_prompt_prefix: bool = True,
        max_retries: int = 2,
    ) -> None:
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - depends on the environment
            raise BackendError(
                "the anthropic_sdk backend needs the SDK: pip install 'ledger-extract[sdk]'. "
                "The claude_cli backend needs no API key and no extra package."
            ) from exc

        self._client = (
            anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        )
        self.cache = cache if cache is not None else TranscriptCache()
        self.max_tokens = max_tokens
        self.cache_prompt_prefix = cache_prompt_prefix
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

        result = self._invoke(blocks, system=system, json_schema=json_schema, model=model)
        self.cache.put(key, result)
        return result

    def _invoke(
        self,
        blocks: list[ContentBlock],
        *,
        system: str,
        json_schema: dict[str, Any] | None,
        model: str,
    ) -> BackendResult:
        # The system prompt is the stable prefix across every document in a corpus, so it is
        # the natural cache breakpoint; the document blocks are volatile and come after it.
        system_param: Any = (
            [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
            if self.cache_prompt_prefix
            else system
        )

        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": self.max_tokens,
            "system": system_param,
            "messages": [{"role": "user", "content": blocks}],
        }
        if json_schema is not None:
            kwargs["tools"] = [
                {
                    "name": _EXTRACT_TOOL,
                    "description": "Return the extracted fields for this document.",
                    "input_schema": json_schema,
                    "strict": True,
                }
            ]
            kwargs["tool_choice"] = {"type": "tool", "name": _EXTRACT_TOOL}

        started = time.monotonic()
        last_error: Exception | None = None
        response = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.messages.create(**kwargs)
                break
            except Exception as exc:
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(2**attempt)
                    continue
                raise BackendError(f"anthropic SDK call failed: {exc}") from exc
        if response is None:  # pragma: no cover - loop either breaks or raises
            raise BackendError(f"anthropic SDK call failed: {last_error}")
        duration_ms = int((time.monotonic() - started) * 1000)

        structured: dict[str, Any] | None = None
        text_parts: list[str] = []
        for block in response.content:
            btype = getattr(block, "type", None)
            if btype == "tool_use" and getattr(block, "name", "") == _EXTRACT_TOOL:
                raw_input = getattr(block, "input", None)
                # Tool inputs may arrive with differing JSON string escaping; parse rather
                # than string-match, and accept either a dict or a JSON string.
                if isinstance(raw_input, dict):
                    structured = raw_input
                elif isinstance(raw_input, str):
                    try:
                        parsed = json.loads(raw_input)
                    except json.JSONDecodeError:
                        parsed = None
                    if isinstance(parsed, dict):
                        structured = parsed
            elif btype == "text":
                text_parts.append(getattr(block, "text", ""))

        usage = Usage.from_payload(
            {
                "input_tokens": getattr(response.usage, "input_tokens", 0),
                "output_tokens": getattr(response.usage, "output_tokens", 0),
                "cache_creation_input_tokens": getattr(
                    response.usage, "cache_creation_input_tokens", 0
                ),
                "cache_read_input_tokens": getattr(
                    response.usage, "cache_read_input_tokens", 0
                ),
            }
        )

        return BackendResult(
            structured=structured,
            text="".join(text_parts),
            usage=usage,
            cost_usd=_estimate_cost(model, usage),
            model=model,
            backend=self.name,
            duration_ms=duration_ms,
            cached=False,
            sampling_control="none",
            raw={"stop_reason": getattr(response, "stop_reason", None)},
            # The API's own statement of which model answered; a certificate is checked
            # against this, not against the id that was asked for.
            reported_model=getattr(response, "model", None) or None,
            backend_version=_sdk_version(),
        )


# USD per million tokens, first-party API rates. Used only for reporting; the authoritative
# number for the CLI backend is the cost the CLI itself reports.
_PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-haiku-4-5": (1.00, 5.00),
}


def _estimate_cost(model: str, usage: Usage) -> float:
    """Best-effort cost. Returns 0.0 for an unknown model rather than guessing a rate.

    A fabricated price is worse than a missing one: it would flow straight into the published
    cost-per-1,000-documents figure.
    """
    price = _PRICES.get(model)
    if price is None:
        return 0.0
    in_rate, out_rate = price
    billable_input = (
        usage.input_tokens
        + usage.cache_creation_input_tokens
        + usage.cache_read_input_tokens
    )
    return (billable_input / 1_000_000) * in_rate + (usage.output_tokens / 1_000_000) * out_rate


def _sdk_version() -> str | None:
    try:
        from importlib.metadata import version

        return f"anthropic {version('anthropic')}"
    except Exception:  # metadata missing in an unusual install: record nothing, not a guess
        return None
