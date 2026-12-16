"""Extraction -- two structurally asymmetric readings of the same document.

Sampling one model twice gives correlated draws: the errors are shared, so agreement measures
prompt stability rather than correctness. The literature is explicit that self-consistency
fails as a confidence signal for exactly this reason.

So the two readings differ in **output structure**, which makes their biases point in
opposite directions:

* **Hunter** is field-guided -- it is handed a list of fields and told to go find each one.
  Its characteristic failure is *inventing* a plausible value for a field the document does
  not contain.
* **Mapper** is document-guided -- it transcribes what the document actually says first, then
  maps that onto the schema. Its characteristic failure is *missing* a field that is present
  but not salient.

`Hunter = value, Mapper = null` is therefore the highest-signal disagreement available to us,
because it is the exact fingerprint of invention-on-absence. That pattern is unreachable by
sampling one strategy twice.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from ledger.backends import (
    Backend,
    BackendError,
    ContentBlock,
    document_block,
    image_block,
    text_block,
)
from ledger.corpus import assert_promptable

if TYPE_CHECKING:
    from ledger.corpus import Document
    from ledger.ingest import IngestResult
    from ledger.schema import DocumentSchema

__all__ = [
    "MAX_PAGES_SENT",
    "PREFER_NATIVE_PDF",
    "Extraction",
    "Strategy",
    "build_blocks",
    "extract",
    "render_few_shot",
]


class Strategy(StrEnum):
    HUNTER = "hunter"
    MAPPER = "mapper"


# --- prompts ----------------------------------------------------------------------------

_SHARED_RULES = """
Rules that apply to every field:
- Report ONLY what the document actually shows. Never infer, compute, or complete a value \
that is not printed on the page.
- If a field is not present in this document, return null for it. Returning null is a \
correct and expected answer, not a failure. A guessed value is worse than no value.
- Copy values exactly as they appear, including their original formatting. Do not reformat \
numbers, strip separators, or convert dates.
- If the same field appears more than once, prefer the value in the document's summary or \
totals area.
""".strip()

HUNTER_SYSTEM = f"""
You extract specific named fields from a business document.

You will be given a document and a list of fields. Work through the fields one at a time. \
For each one, locate it on the page and copy its value.

{_SHARED_RULES}

Because you are searching for named fields, you will sometimes be asked for a field this \
particular document simply does not have. When that happens, return null. Do not substitute \
a similar-looking value from elsewhere on the page.
""".strip()

MAPPER_SYSTEM = f"""
You read a business document as a whole and then map its contents onto a target structure.

First read the entire document and understand what it contains: who issued it, what it is \
for, and which labelled values appear on it. Only then decide which of those values \
correspond to the requested fields.

{_SHARED_RULES}

Because you are working from what the document contains rather than from a checklist, only \
fill a field when the document genuinely carries that information. Leave the rest null.
""".strip()


def system_prompt(strategy: Strategy) -> str:
    return HUNTER_SYSTEM if strategy is Strategy.HUNTER else MAPPER_SYSTEM


def user_instruction(schema: DocumentSchema, strategy: Strategy) -> str:
    lines = [f"Document type: {schema.name}."]
    if schema.description:
        lines.append(schema.description)

    if strategy is Strategy.HUNTER:
        lines.append("\nFind each of these fields in the document:\n")
        for f in schema.fields:
            hint = f" (also labelled: {', '.join(f.aliases)})" if f.aliases else ""
            lines.append(f"- {f.name} [{f.type}]: {f.description}{hint}")
        for t in schema.tables:
            lines.append(f"- {t.name} [table]: {t.description}")
        lines.append(
            "\nFor each field above, return the value exactly as printed, or null if this "
            "document does not contain it."
        )
    else:
        lines.append(
            "\nRead the whole document first. Then map what it contains onto these fields:\n"
        )
        for f in schema.fields:
            lines.append(f"- {f.name} [{f.type}]: {f.description}")
        for t in schema.tables:
            lines.append(f"- {t.name} [table]: {t.description}")
        lines.append(
            "\nFill only the fields the document genuinely provides. Leave the others null."
        )

    lines.append(f"\nLocale: {schema.locale}. Date order on this document: {schema.date_order}.")
    return "\n".join(lines)


# --- content assembly -------------------------------------------------------------------

# How a document becomes content blocks. Named constants rather than bare defaults because a
# certificate is bound to them (`ledger.binding.prompt_hash`): sending a native PDF as
# rasterised pages, or capping a long document at a different page count, changes what the
# model reads, and so the scores a threshold was chosen against.
PREFER_NATIVE_PDF = True
MAX_PAGES_SENT = 20


def build_blocks(
    ingested: IngestResult,
    schema: DocumentSchema,
    strategy: Strategy,
    *,
    few_shot: list[Document] | None = None,
    prefer_native_pdf: bool = PREFER_NATIVE_PDF,
    max_pages: int = MAX_PAGES_SENT,
) -> list[ContentBlock]:
    """Assemble the content blocks for one extraction call.

    A native PDF is sent as a `document` block rather than rasterised: the model reads the
    text layer directly, which is both cheaper and more accurate than looking at a picture of
    text. Scans and images are sent as `image` blocks because there is nothing else to send.
    """
    blocks: list[ContentBlock] = []

    if few_shot:
        # Guard at the exact boundary where a document becomes prompt text. Held-out data
        # reaching a prompt invalidates every number produced afterwards.
        assert_promptable(few_shot)
        blocks.append(text_block(render_few_shot(few_shot, schema)))

    if (
        prefer_native_pdf
        and ingested.kind == "pdf"
        and ingested.native_text_available
        and ingested.path.suffix.lower() == ".pdf"
    ):
        blocks.append(document_block(ingested.path, title=ingested.path.name))
    else:
        images = [p.image_path for p in ingested.pages if p.image_path is not None]
        if not images:
            raise BackendError(
                f"{ingested.path.name}: no text layer and no rendered pages -- nothing to "
                f"send to the model. Check that poppler (pdftoppm) is installed."
            )
        for img in images[:max_pages]:
            blocks.append(image_block(img))

    blocks.append(text_block(user_instruction(schema, strategy)))
    return blocks


def render_few_shot(examples: list[Document], schema: DocumentSchema) -> str:
    """Render worked examples as text.

    Callers must pass train-split documents only; `build_blocks` asserts this. Examples show
    the *shape* of a correct answer -- including nulls for absent fields, which is the whole
    point: an example set where every field is filled teaches the model that every field is
    always fillable.
    """
    assert_promptable(examples)
    parts = ["Worked examples from documents of this type:\n"]
    for i, doc in enumerate(examples, start=1):
        parts.append(f"Example {i} -> {json.dumps(doc.gold, indent=2, default=str)}")
    parts.append(
        "\nNote how absent fields are null rather than guessed. Apply the same discipline."
    )
    return "\n".join(parts)


# --- result -----------------------------------------------------------------------------


@dataclass
class Extraction:
    """One strategy's reading of one document.

    `model` is the id that was REQUESTED; `reported_model` is the id the backend says served
    the call (None when it did not say). A certificate is checked against the reported one.
    """

    strategy: Strategy
    values: dict[str, Any]
    model: str
    backend: str
    cost_usd: float = 0.0
    tokens: int = 0
    duration_ms: int = 0
    cached: bool = False
    failed: bool = False
    error: str | None = None
    raw_text: str = ""
    reported_model: str | None = None
    backend_version: str | None = None

    def get(self, field_name: str) -> Any:
        return self.values.get(field_name)

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy": str(self.strategy),
            "values": self.values,
            "model": self.model,
            "backend": self.backend,
            "cost_usd": self.cost_usd,
            "tokens": self.tokens,
            "duration_ms": self.duration_ms,
            "cached": self.cached,
            "failed": self.failed,
            "error": self.error,
            "reported_model": self.reported_model,
            "backend_version": self.backend_version,
        }


@dataclass
class ExtractionPair:
    """Both readings, plus whichever bookkeeping the pipeline needs downstream."""

    hunter: Extraction
    mapper: Extraction | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def total_cost_usd(self) -> float:
        return self.hunter.cost_usd + (self.mapper.cost_usd if self.mapper else 0.0)

    @property
    def total_tokens(self) -> int:
        return self.hunter.tokens + (self.mapper.tokens if self.mapper else 0)


def extract(
    ingested: IngestResult,
    schema: DocumentSchema,
    backend: Backend,
    *,
    strategy: Strategy = Strategy.HUNTER,
    model: str = "claude-sonnet-5",
    few_shot: list[Document] | None = None,
    raise_backend_errors: bool = False,
) -> Extraction:
    """Run one strategy against one document.

    A failed call returns a `failed` Extraction with empty values rather than raising. That
    distinction matters downstream: a failure must never be silently scored as "the model
    correctly found nothing", which would count a crashed run as perfect absence handling.

    With `raise_backend_errors`, a call the backend could not answer (a timeout, a refusal,
    an error the CLI or the API reported) raises instead. A benchmark sets it: a non-answer
    is not a reading of the document, and scoring it as a wrong one would put the backend's
    outage into a certificate. An answer that arrived but did not parse is still returned as
    a failed Extraction, because that is the extractor's own behaviour on the document.
    """
    blocks = build_blocks(ingested, schema, strategy, few_shot=few_shot)

    try:
        result = backend.extract(
            blocks,
            system=system_prompt(strategy),
            json_schema=schema.to_json_schema(),
            model=model,
        )
    except BackendError as exc:
        if raise_backend_errors:
            raise
        return Extraction(
            strategy=strategy, values={}, model=model, backend=getattr(backend, "name", "?"),
            failed=True, error=str(exc),
        )

    if result.structured is not None and not result.structured:
        # `{}` is not "every field absent": the model produced nothing recognisable. Treating
        # it as a document with no values would let every required field read as a confident
        # null and every absence check corroborate it.
        return Extraction(
            strategy=strategy, values={}, model=model, backend=result.backend,
            cost_usd=result.cost_usd, tokens=result.usage.total,
            duration_ms=result.duration_ms, cached=result.cached, failed=True,
            error="backend returned an empty object; treated as a failed extraction",
            raw_text=result.text, reported_model=result.reported_model,
            backend_version=result.backend_version,
        )
    if result.structured is None:
        return Extraction(
            strategy=strategy, values={}, model=model, backend=result.backend,
            cost_usd=result.cost_usd, tokens=result.usage.total,
            duration_ms=result.duration_ms, cached=result.cached, failed=True,
            error="backend returned no structured output and the text could not be parsed",
            raw_text=result.text, reported_model=result.reported_model,
            backend_version=result.backend_version,
        )

    return Extraction(
        strategy=strategy,
        values=result.structured,
        model=model,
        backend=result.backend,
        cost_usd=result.cost_usd,
        tokens=result.usage.total,
        duration_ms=result.duration_ms,
        cached=result.cached,
        raw_text=result.text,
        reported_model=result.reported_model,
        backend_version=result.backend_version,
    )
