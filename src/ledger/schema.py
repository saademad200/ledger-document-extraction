"""Schema layer -- the only thing that changes per client job.

A new document type is a new `DocumentSchema` (YAML/JSON) plus a few labelled samples. No
engine code changes. That is the delivery moat, so this module carries the constraints that
make it hold:

* **Absence is first-class.** Every optional field can legitimately be missing, and the JSON
  Schema says so with an explicit null. If the model has no way to say "not present", it
  invents -- which is the deadliest failure mode in this product (BRAINSTORM §D1).
* **Schemas are versioned by content hash.** A decision is only defensible if you can say
  which schema produced it; an edited schema that keeps its version number makes the audit
  record a lie.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ledger.normalise import FieldType

__all__ = [
    "DocumentSchema",
    "FieldSpec",
    "TableSpec",
    "ValidationRule",
    "load_schema",
]


class FieldSpec(BaseModel):
    """One scalar field the client wants extracted."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(description="machine name; becomes the JSON key")
    type: FieldType = FieldType.STRING
    description: str = Field(
        description="what the field means, in the client's words. This is prompt text: it is "
        "the single highest-leverage thing in the schema for accuracy."
    )
    required: bool = Field(
        default=False,
        description="required for straight-through processing. A document is auto-postable "
        "only if every required field is auto-accepted -- this drives document STP.",
    )
    nullable: bool = Field(
        default=True,
        description="may legitimately be absent from the document. Keep True unless the "
        "field is genuinely always present; False invites invention.",
    )
    enum_values: list[str] | None = None
    pattern: str | None = Field(default=None, description="regex the value must match")
    locale: str | None = None
    date_order: Literal["DMY", "MDY", "YMD"] | None = None
    pii: bool = Field(default=False, description="redacted in redacted-export mode")
    aliases: list[str] = Field(
        default_factory=list,
        description="other labels this field appears under on real documents; used to help "
        "the anchor locate the value, never to score it",
    )

    @model_validator(mode="after")
    def _check_enum(self) -> Self:
        if self.type is FieldType.ENUM and not self.enum_values:
            raise ValueError(f"field {self.name!r}: type 'enum' requires enum_values")
        if self.required and self.nullable is False and self.type is FieldType.ENUM:
            pass  # legal, just noting the strictest combination is allowed
        return self

    def json_schema_property(self) -> dict[str, Any]:
        """JSON Schema fragment for this field.

        Absent fields are expressed as an explicit union with null so that "not present" is a
        representable answer rather than something the model has to route around.
        """
        base: dict[str, Any]
        if self.type in (FieldType.NUMBER, FieldType.MONEY):
            # Extracted as a *string*, deliberately: the raw glyphs on the page are what the
            # anchor must locate, and `1.234` must reach our locale-aware parser intact
            # rather than being coerced by the model's own JSON number handling.
            base = {"type": "string"}
        elif self.type is FieldType.BOOL:
            base = {"type": "boolean"}
        elif self.type is FieldType.ENUM:
            base = {"type": "string", "enum": list(self.enum_values or [])}
        else:
            base = {"type": "string"}

        base["description"] = self.description
        if self.nullable:
            if "enum" in base:
                base = {"anyOf": [base, {"type": "null"}], "description": self.description}
            else:
                base["type"] = [base["type"], "null"]
        return base


class ValidationRule(BaseModel):
    """A declarative check. Rules are data so a new client job stays a config change.

    A rule is a *confidence signal*, never proof of correctness: `subtotal + tax == total`
    passes happily when all three were read from the wrong column (BRAINSTORM §D3). The
    scorer caps how much any rule can contribute.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    kind: Literal["sum", "equals", "regex", "range", "not_empty", "date_order", "product"]
    fields: list[str] = Field(default_factory=list)
    target: str | None = None
    tolerance: float = Field(default=0.01, description="absolute tolerance for numeric checks")
    pattern: str | None = None
    minimum: float | None = None
    maximum: float | None = None
    severity: Literal["error", "warning"] = "warning"

    @model_validator(mode="after")
    def _check_shape(self) -> Self:
        if self.kind == "sum" and (not self.fields or self.target is None):
            raise ValueError(f"rule {self.name!r}: 'sum' needs fields and target")
        if self.kind == "product" and (len(self.fields) < 2 or self.target is None):
            raise ValueError(
                f"rule {self.name!r}: 'product' needs at least two fields and a target"
            )
        if self.kind == "regex" and self.pattern is None:
            raise ValueError(f"rule {self.name!r}: 'regex' needs a pattern")
        if self.kind == "range" and self.minimum is None and self.maximum is None:
            raise ValueError(f"rule {self.name!r}: 'range' needs minimum or maximum")
        return self


class TableSpec(BaseModel):
    """A repeating structure (line items).

    Scored as its own field class: row misalignment shifts values between columns while the
    totals still validate, so table accuracy must never be averaged into scalar accuracy.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    description: str
    columns: list[FieldSpec]
    required: bool = False
    row_rules: list[ValidationRule] = Field(
        default_factory=list,
        description="checks evaluated PER ROW, against that row's columns. The reason they "
        "exist: every cell in a table currently shares one per-document confidence, which "
        "cannot be calibrated into a per-cell bound. A per-row check is the first signal "
        "that varies row by row, and therefore the first step towards certifiable tables.",
    )

    @model_validator(mode="after")
    def _check_row_rules(self) -> Self:
        known = {c.name for c in self.columns}
        for rule in self.row_rules:
            referenced = set(rule.fields) | ({rule.target} if rule.target else set())
            if unknown := referenced - known:
                raise ValueError(
                    f"table {self.name!r} row rule {rule.name!r} references unknown "
                    f"columns: {sorted(unknown)}"
                )
        return self

    def json_schema_property(self) -> dict[str, Any]:
        return {
            "type": "array",
            "description": self.description,
            "items": {
                "type": "object",
                "properties": {c.name: c.json_schema_property() for c in self.columns},
                "required": [c.name for c in self.columns],
                "additionalProperties": False,
            },
        }


class DocumentSchema(BaseModel):
    """A complete extraction target: what to pull out of one class of document."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    description: str = ""
    locale: str = "en"
    date_order: Literal["DMY", "MDY", "YMD"] = "DMY"
    fields: list[FieldSpec]
    tables: list[TableSpec] = Field(default_factory=list)
    rules: list[ValidationRule] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_unique_and_referential(self) -> Self:
        names = [f.name for f in self.fields] + [t.name for t in self.tables]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"duplicate field names: {sorted(dupes)}")

        known = set(names)
        for rule in self.rules:
            referenced = set(rule.fields) | ({rule.target} if rule.target else set())
            # A rule pointing at a field that does not exist would silently never fire,
            # which looks exactly like a rule that always passes.
            if unknown := referenced - known:
                raise ValueError(f"rule {rule.name!r} references unknown fields: {sorted(unknown)}")
        return self

    # --- derived ------------------------------------------------------------------------

    def field(self, name: str) -> FieldSpec:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(name)

    def required_field_names(self) -> list[str]:
        """Fields that must all be auto-accepted for a document to go straight through."""
        return [f.name for f in self.fields if f.required] + [
            t.name for t in self.tables if t.required
        ]

    def pii_field_names(self) -> list[str]:
        """Fields flagged `pii`, whose values are hidden in redacted-export mode.

        Includes table columns marked `pii`, reported as `<table>.<column>` so a caller
        redacting an export can reach line-item cells too, not only scalar fields.
        """
        names = [f.name for f in self.fields if f.pii]
        names += [
            f"{t.name}.{c.name}" for t in self.tables for c in t.columns if c.pii
        ]
        return names

    def field_locale(self, name: str) -> str:
        return self.field(name).locale or self.locale

    def field_date_order(self, name: str) -> str:
        return self.field(name).date_order or self.date_order

    def to_json_schema(self) -> dict[str, Any]:
        """JSON Schema for schema-enforced extraction (`--json-schema` / structured outputs).

        `additionalProperties: false` and a full `required` list: without both, the model may
        omit keys and downstream code cannot distinguish "absent from the document" from
        "the model forgot". Every key is required; nullability carries the absence.
        """
        properties = {f.name: f.json_schema_property() for f in self.fields}
        properties.update({t.name: t.json_schema_property() for t in self.tables})
        return {
            "type": "object",
            "properties": properties,
            "required": sorted(properties),
            "additionalProperties": False,
        }

    def version_hash(self) -> str:
        """Content hash. Two schemas that extract differently can never share a version."""
        payload = self.model_dump_json(exclude_none=False)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    # --- io -----------------------------------------------------------------------------

    @classmethod
    def from_file(cls, path: str | Path) -> DocumentSchema:
        return load_schema(path)


def load_schema(path: str | Path) -> DocumentSchema:
    """Load a schema from JSON or YAML.

    YAML support is optional: the parser is only imported when a YAML file is actually
    presented, so `pyyaml` stays out of the base dependency set.
    """
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if p.suffix.lower() in {".yaml", ".yml"}:
        try:
            import yaml
        except ImportError as exc:  # pragma: no cover - environment-dependent
            raise ImportError(
                "YAML schemas need pyyaml: pip install 'ledger-extract[yaml]' "
                "(or use a .json schema)"
            ) from exc
        data = yaml.safe_load(text)
    else:
        data = json.loads(text)
    return DocumentSchema.model_validate(data)
