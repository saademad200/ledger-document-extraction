"""What a certificate is a statement about: one exact extraction configuration.

A threshold is chosen against the scores that one configuration produces on a calibration
corpus. Change the model, a prompt, the worked examples or a switch such as the second
reading, and the score distribution moves underneath the threshold while every number on
the certificate still looks the same. Until 0.1.1 the engine checked only the schema, the
normalisation spec and the scoring model's weights, so a certificate calibrated on
`claude-sonnet-5` went on auto-accepting fields read by any other model -- measured: 21 of
35 fields on a relabelled transcript, under four different model ids, one of them
nonexistent.

So a certificate now carries the configuration it was calibrated under (`binding`), and the
engine compares it, key by key, with the configuration it is about to run. Any difference
refuses the certificate and every field goes to review, with the differing keys named.

What is bound, and what deliberately is not:

* bound -- the backend, the requested hunter and mapper model ids, a hash of everything
  Ledger sends to the model apart from the document itself (both system prompts, the rendered
  instructions, the worked examples, the JSON schema, how pages are assembled), and the
  switches that move scores: second reading, fast path, DPI, OCR, number of worked examples,
  field priors. Schema version, normalisation spec and scoring-model hash were already bound
  by their own fields and stay there.
* recorded per call, checked per document -- the model the backend REPORTS served each call
  (`DocumentResult.models`). See `LedgerEngine._served_by_calibrated_model`.
* recorded, not bound -- the backend's own version (`claude-code 2.1.x`). Claude Code
  updates itself every few days; voiding every certificate on each update would make the
  certificate useless rather than safe. It is kept on every result for audit, and drift
  monitoring (`ledger.drift`) is the defence against a change it causes.
* bound -- `context_isolation`, the level of isolation from the operator's own Claude Code
  context the calls ran under, as the backend declares it (`ledger.backends.CONTEXT_ISOLATION`
  for both shipped backends). From 0.1.2 the CLI backend runs with `--setting-sources ""`,
  which keeps out the user's and the working folder's CLAUDE.md files and settings notices,
  and with auto-memory off, which keeps out the memory index; a certificate calibrated before
  that is refused (D-38).
* not covered -- what the Claude CLI adds to each call and cannot be kept out on a
  subscription: the account email, the date, a line naming the model, and environment
  details. The hash is of what Ledger sends. See D-37 and D-38.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

# The module, not its names: the prompts are read at call time, exactly as
# `extract.system_prompt` reads them when it sends one, so what is hashed is always what is
# sent -- including under a patched prompt.
from ledger import extract as _extract
from ledger.extract import Strategy

if TYPE_CHECKING:
    from ledger.corpus import Document
    from ledger.schema import DocumentSchema

__all__ = [
    "BINDING_VERSION",
    "binding_differences",
    "extraction_binding",
    "prompt_hash",
]

# Bumped when the set of bound keys changes. A certificate from another binding version
# differs on this key and is refused like any other mismatch. 2: `context_isolation` added.
BINDING_VERSION = 2


def _digest(payload: Any) -> str:
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def prompt_hash(
    schema: DocumentSchema,
    *,
    few_shot: Sequence[Document] | None,
    use_mapper: bool,
) -> str:
    """Hash of everything Ledger sends to the model except the document's own pages.

    The Claude CLI adds context of its own to each call, which this does not cover (D-37).

    The mapper's prompt is included only when the mapper runs: a prompt that is never sent
    cannot move a score, and binding it would void certificates for no reason.
    """
    examples = list(few_shot) if few_shot else []
    return _digest(
        {
            "hunter_system": _extract.system_prompt(Strategy.HUNTER),
            "hunter_instruction": _extract.user_instruction(schema, Strategy.HUNTER),
            "mapper_system": _extract.system_prompt(Strategy.MAPPER) if use_mapper else None,
            "mapper_instruction": (
                _extract.user_instruction(schema, Strategy.MAPPER) if use_mapper else None
            ),
            "few_shot": _extract.render_few_shot(examples, schema) if examples else None,
            "json_schema": schema.to_json_schema(),
            "content_assembly": {
                "prefer_native_pdf": _extract.PREFER_NATIVE_PDF,
                "max_pages": _extract.MAX_PAGES_SENT,
            },
        }
    )


def extraction_binding(
    schema: DocumentSchema,
    *,
    backend: str,
    hunter_model: str,
    mapper_model: str,
    few_shot: Sequence[Document] | None,
    use_mapper: bool,
    fast_path: bool,
    dpi: int,
    ocr: bool,
    field_priors: Mapping[str, float] | None,
    context_isolation: int,
) -> dict[str, Any]:
    """The configuration as a certificate records it. Flat, JSON-serialisable, comparable.

    `context_isolation` is the backend's own (`backend.context_isolation`, 0 for a backend
    that declares none), so a certificate never claims an isolation its calls did not have.

    Settings that have no effect are normalised to None -- the mapper model and the fast
    path when the mapper does not run -- so two configurations that behave identically bind
    identically.
    """
    return {
        "binding_version": BINDING_VERSION,
        "backend": backend,
        "context_isolation": context_isolation,
        "hunter_model": hunter_model,
        "mapper_model": mapper_model if use_mapper else None,
        "prompt_hash": prompt_hash(schema, few_shot=few_shot, use_mapper=use_mapper),
        "use_mapper": use_mapper,
        "fast_path": fast_path if use_mapper else None,
        "n_few_shot": len(few_shot) if few_shot else 0,
        "dpi": dpi,
        "ocr": ocr,
        "field_priors_hash": _digest(dict(field_priors)) if field_priors else None,
    }


def binding_differences(
    certified: Mapping[str, Any], running: Mapping[str, Any]
) -> list[str]:
    """Every key on which the two configurations differ, as readable `key: a -> b` lines.

    A key missing on either side is a difference: a configuration the certificate does not
    describe is one it cannot vouch for.
    """
    out = []
    for key in sorted(set(certified) | set(running)):
        if certified.get(key) != running.get(key):
            out.append(
                f"{key}: calibrated {certified.get(key)!r}, running {running.get(key)!r}"
            )
    return out
