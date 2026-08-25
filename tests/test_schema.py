"""Tests for the schema layer -- the thing that makes a new client job a config change."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from ledger.normalise import FieldType
from ledger.schema import DocumentSchema, load_schema

MINIMAL = {
    "id": "x.v1",
    "name": "X",
    "fields": [{"name": "a", "type": "string", "description": "field a"}],
}


class TestValidation:
    def test_duplicate_field_names_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="duplicate"):
            DocumentSchema.model_validate({
                "id": "x", "name": "X",
                "fields": [
                    {"name": "a", "type": "string", "description": "one"},
                    {"name": "a", "type": "money", "description": "two"},
                ],
            })

    def test_a_rule_referencing_an_unknown_field_is_rejected(self) -> None:
        """A rule pointing at a field that does not exist never fires.

        Which looks exactly like a rule that always passes -- a silent source of unearned
        confidence.
        """
        with pytest.raises(ValidationError, match="unknown fields"):
            DocumentSchema.model_validate({
                "id": "x", "name": "X",
                "fields": [{"name": "a", "type": "money", "description": "a"}],
                "rules": [{"name": "r", "kind": "sum", "fields": ["a"], "target": "ghost"}],
            })

    def test_enum_without_values_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="enum_values"):
            DocumentSchema.model_validate({
                "id": "x", "name": "X",
                "fields": [{"name": "s", "type": "enum", "description": "s"}],
            })

    def test_malformed_rules_are_rejected(self) -> None:
        for rule in (
            {"name": "r", "kind": "sum", "fields": ["a"]},               # no target
            {"name": "r", "kind": "regex", "fields": ["a"]},             # no pattern
            {"name": "r", "kind": "range", "fields": ["a"]},             # no bounds
        ):
            with pytest.raises(ValidationError):
                DocumentSchema.model_validate({
                    "id": "x", "name": "X",
                    "fields": [{"name": "a", "type": "money", "description": "a"}],
                    "rules": [rule],
                })

    def test_unknown_keys_are_rejected(self) -> None:
        """A typo in a client's schema must fail loudly, not be silently ignored."""
        with pytest.raises(ValidationError):
            DocumentSchema.model_validate(MINIMAL | {"unexpected": True})


class TestJsonSchema:
    def test_absence_is_representable(self) -> None:
        """If the model has no way to say "not present", it invents. Nullable types are the
        mechanism that makes returning nothing a first-class answer."""
        schema = DocumentSchema.model_validate({
            "id": "x", "name": "X",
            "fields": [{"name": "po", "type": "string", "description": "po",
                        "nullable": True}],
        })
        prop = schema.to_json_schema()["properties"]["po"]
        assert "null" in prop["type"]

    def test_non_nullable_field_is_not_unioned_with_null(self) -> None:
        schema = DocumentSchema.model_validate({
            "id": "x", "name": "X",
            "fields": [{"name": "n", "type": "string", "description": "n",
                        "nullable": False}],
        })
        assert schema.to_json_schema()["properties"]["n"]["type"] == "string"

    def test_every_key_is_required(self) -> None:
        """Nullability carries absence; omission would be indistinguishable from 'forgot'."""
        schema = DocumentSchema.model_validate({
            "id": "x", "name": "X",
            "fields": [
                {"name": "a", "type": "string", "description": "a"},
                {"name": "b", "type": "money", "description": "b"},
            ],
        })
        js = schema.to_json_schema()
        assert set(js["required"]) == {"a", "b"}
        assert js["additionalProperties"] is False

    def test_money_is_extracted_as_a_string(self) -> None:
        """The raw glyphs must survive to our locale-aware parser.

        Letting the model emit a JSON number means `1.234` has already been interpreted --
        by something that does not know the document's locale -- before we can anchor it.
        """
        schema = DocumentSchema.model_validate({
            "id": "x", "name": "X",
            "fields": [{"name": "total", "type": "money", "description": "t",
                        "nullable": False}],
        })
        assert schema.to_json_schema()["properties"]["total"]["type"] == "string"

    def test_enum_values_reach_the_json_schema(self) -> None:
        schema = DocumentSchema.model_validate({
            "id": "x", "name": "X",
            "fields": [{"name": "s", "type": "enum", "description": "s",
                        "enum_values": ["paid", "unpaid"], "nullable": False}],
        })
        assert schema.to_json_schema()["properties"]["s"]["enum"] == ["paid", "unpaid"]

    def test_tables_produce_an_array_of_objects(self) -> None:
        schema = DocumentSchema.model_validate({
            "id": "x", "name": "X",
            "fields": [{"name": "a", "type": "string", "description": "a"}],
            "tables": [{
                "name": "lines", "description": "line items",
                "columns": [
                    {"name": "desc", "type": "string", "description": "d"},
                    {"name": "amount", "type": "money", "description": "a"},
                ],
            }],
        })
        prop = schema.to_json_schema()["properties"]["lines"]
        assert prop["type"] == "array"
        assert set(prop["items"]["properties"]) == {"desc", "amount"}


class TestVersioning:
    def test_content_change_changes_the_version(self) -> None:
        """Two schemas that extract differently must never share a version.

        An edited schema keeping its version number makes every audit record that cites it
        a lie.
        """
        a = DocumentSchema.model_validate(MINIMAL)
        b = DocumentSchema.model_validate(
            MINIMAL | {"fields": [{"name": "a", "type": "money", "description": "field a"}]}
        )
        assert a.version_hash() != b.version_hash()

    def test_version_is_stable_across_loads(self) -> None:
        a = DocumentSchema.model_validate(MINIMAL)
        b = DocumentSchema.model_validate(MINIMAL)
        assert a.version_hash() == b.version_hash()

    def test_description_change_changes_the_version(self) -> None:
        """Descriptions are prompt text: changing one changes what gets extracted."""
        a = DocumentSchema.model_validate(MINIMAL)
        b = DocumentSchema.model_validate(
            MINIMAL | {"fields": [{"name": "a", "type": "string", "description": "REWORDED"}]}
        )
        assert a.version_hash() != b.version_hash()


class TestAccessors:
    def test_required_field_names(self) -> None:
        schema = DocumentSchema.model_validate({
            "id": "x", "name": "X",
            "fields": [
                {"name": "a", "type": "string", "description": "a", "required": True},
                {"name": "b", "type": "string", "description": "b"},
            ],
        })
        assert schema.required_field_names() == ["a"]

    def test_field_level_locale_overrides_the_document_default(self) -> None:
        schema = DocumentSchema.model_validate({
            "id": "x", "name": "X", "locale": "en",
            "fields": [
                {"name": "a", "type": "money", "description": "a", "locale": "de"},
                {"name": "b", "type": "money", "description": "b"},
            ],
        })
        assert schema.field_locale("a") == "de"
        assert schema.field_locale("b") == "en"


class TestLoading:
    def test_loads_json(self, tmp_path: Path) -> None:
        path = tmp_path / "s.json"
        path.write_text(json.dumps(MINIMAL))
        assert load_schema(path).id == "x.v1"

    def test_the_shipped_invoice_schema_is_valid(self) -> None:
        """The config we actually benchmark with must stay loadable."""
        repo_schema = Path(__file__).resolve().parents[1] / "configs" / "invoice.json"
        if not repo_schema.exists():
            pytest.skip("configs/invoice.json not present")
        schema = load_schema(repo_schema)
        assert schema.required_field_names()
        assert schema.to_json_schema()["additionalProperties"] is False
        assert any(f.type is FieldType.MONEY for f in schema.fields)
