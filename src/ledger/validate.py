"""Validation -- rules as data, and a hard ceiling on how much they are allowed to mean.

A rules engine is seductive because its output *looks* like proof: `subtotal + tax == total`
is arithmetic, and arithmetic does not lie. But it passes perfectly happily when all three
values were read from the wrong column. The sum is self-consistent and the extraction is
entirely wrong.

So validation here is a **signal**, never a verdict:

* `MAX_VALIDATION_CONTRIBUTION` caps how far a clean rule set can push a field's confidence,
  and `ledger.confidence` enforces that a passing rule alone can never carry a field over the
  accept threshold.
* The benchmark measures and publishes the *validated-but-wrong rate* -- how often fields
  that passed every rule are still incorrect. Publishing that number is what stops a rules
  engine from being quietly presented as a correctness guarantee.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal

from ledger.normalise import ABSENT, Absent, FieldType, normalise

if TYPE_CHECKING:
    from ledger.schema import DocumentSchema, ValidationRule

__all__ = [
    "MAX_VALIDATION_CONTRIBUTION",
    "RuleOutcome",
    "ValidationReport",
    "validate",
]

# A field with every rule passing gets at most this much of its confidence from validation.
# Deliberately well under 1.0: rules cannot see the wrong-column failure at all.
MAX_VALIDATION_CONTRIBUTION = 0.25

Status = Literal["pass", "fail", "skipped"]


@dataclass(frozen=True)
class RuleOutcome:
    rule_name: str
    status: Status
    fields: tuple[str, ...]
    severity: Literal["error", "warning"] = "warning"
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule_name,
            "status": self.status,
            "fields": list(self.fields),
            "severity": self.severity,
            "detail": self.detail,
        }


@dataclass
class ValidationReport:
    outcomes: list[RuleOutcome] = field(default_factory=list)

    def for_field(self, name: str) -> list[RuleOutcome]:
        return [o for o in self.outcomes if name in o.fields]

    def field_status(self, name: str) -> bool | None:
        """True = every covering rule passed, False = at least one failed, None = uncovered.

        `None` is a distinct answer on purpose. A field no rule touches is *unvalidated*, not
        *validated*, and counting it as validated would inflate the validated-but-wrong
        denominator with fields that were never checked.
        """
        relevant = [o for o in self.for_field(name) if o.status != "skipped"]
        if not relevant:
            return None
        return all(o.status == "pass" for o in relevant)

    def field_signal(self, name: str) -> float:
        """Validation's contribution for one field, in [0, MAX_VALIDATION_CONTRIBUTION].

        An uncovered field scores the midpoint rather than zero: having no rule is not
        evidence of being wrong, and penalising it would push every unrule-covered field
        towards review for no reason.
        """
        status = self.field_status(name)
        if status is None:
            return MAX_VALIDATION_CONTRIBUTION / 2
        if status is False:
            return 0.0

        # Scale gently with how many independent rules agree, so the signal stays continuous
        # rather than collapsing onto two values (which would tie the score distribution).
        n = len([o for o in self.for_field(name) if o.status == "pass"])
        return MAX_VALIDATION_CONTRIBUTION * min(1.0, 0.6 + 0.2 * n)

    @property
    def n_failed(self) -> int:
        return sum(o.status == "fail" for o in self.outcomes)

    @property
    def has_errors(self) -> bool:
        return any(o.status == "fail" and o.severity == "error" for o in self.outcomes)

    def as_dict(self) -> dict[str, Any]:
        return {
            "outcomes": [o.as_dict() for o in self.outcomes],
            "n_failed": self.n_failed,
            "has_errors": self.has_errors,
        }


# --- evaluation -------------------------------------------------------------------------


def validate(values: dict[str, Any], schema: DocumentSchema) -> ValidationReport:
    """Run every rule in the schema against one extracted record."""
    report = ValidationReport()
    for rule in schema.rules:
        report.outcomes.append(_evaluate(rule, values, schema))
    report.outcomes.extend(_intrinsic_checks(values, schema))
    return report


def _num(values: dict[str, Any], name: str, schema: DocumentSchema) -> Decimal | Absent:
    raw = values.get(name)
    spec_type = FieldType.MONEY
    with contextlib.suppress(KeyError):
        spec_type = schema.field(name).type
    out = normalise(raw, spec_type, locale=schema.field_locale(name)
                    if name in {f.name for f in schema.fields} else schema.locale)
    return out if isinstance(out, Decimal | Absent) else ABSENT


def _evaluate(
    rule: ValidationRule, values: dict[str, Any], schema: DocumentSchema
) -> RuleOutcome:
    involved = tuple(rule.fields + ([rule.target] if rule.target else []))

    def skip(reason: str) -> RuleOutcome:
        # Skipping is not passing. A rule that could not run must never contribute
        # confidence -- that would let a missing value manufacture reassurance.
        return RuleOutcome(rule.name, "skipped", involved, rule.severity, reason)

    if rule.kind == "sum":
        parts = [_num(values, f, schema) for f in rule.fields]
        target = _num(values, rule.target, schema) if rule.target else ABSENT
        if any(isinstance(p, Absent) for p in parts) or isinstance(target, Absent):
            return skip("one or more operands absent")
        total = sum((p for p in parts if isinstance(p, Decimal)), Decimal(0))
        delta = abs(total - target)
        ok = delta <= Decimal(str(rule.tolerance))
        return RuleOutcome(
            rule.name, "pass" if ok else "fail", involved, rule.severity,
            f"sum({'+'.join(rule.fields)})={total} vs {rule.target}={target} (delta {delta})",
        )

    if rule.kind == "equals":
        if not rule.fields or rule.target is None:
            return skip("malformed rule")
        left, right = values.get(rule.fields[0]), values.get(rule.target)
        if left is None or right is None:
            return skip("operand absent")
        ok = normalise(left) == normalise(right)
        return RuleOutcome(rule.name, "pass" if ok else "fail", involved, rule.severity,
                           f"{left!r} vs {right!r}")

    if rule.kind == "regex":
        name = rule.fields[0] if rule.fields else rule.target
        if name is None:
            return skip("malformed rule")
        raw = values.get(name)
        if raw is None or str(raw).strip() == "":
            return skip("value absent")
        ok = re.fullmatch(rule.pattern or "", str(raw).strip()) is not None
        return RuleOutcome(rule.name, "pass" if ok else "fail", involved, rule.severity,
                           f"{name}={raw!r} against /{rule.pattern}/")

    if rule.kind == "range":
        name = rule.fields[0] if rule.fields else rule.target
        if name is None:
            return skip("malformed rule")
        val = _num(values, name, schema)
        if isinstance(val, Absent):
            return skip("value absent")
        low_ok = rule.minimum is None or val >= Decimal(str(rule.minimum))
        high_ok = rule.maximum is None or val <= Decimal(str(rule.maximum))
        ok = low_ok and high_ok
        return RuleOutcome(rule.name, "pass" if ok else "fail", involved, rule.severity,
                           f"{name}={val} in [{rule.minimum}, {rule.maximum}]")

    if rule.kind == "not_empty":
        name = rule.fields[0] if rule.fields else rule.target
        if name is None:
            return skip("malformed rule")
        ok = not isinstance(normalise(values.get(name)), Absent)
        return RuleOutcome(rule.name, "pass" if ok else "fail", involved, rule.severity,
                           f"{name} present={ok}")

    if rule.kind == "date_order":
        if len(rule.fields) < 2:
            return skip("date_order needs two fields")
        a = normalise(values.get(rule.fields[0]), FieldType.DATE,
                      date_order=schema.date_order)
        b = normalise(values.get(rule.fields[1]), FieldType.DATE,
                      date_order=schema.date_order)
        from datetime import date as _date

        if not isinstance(a, _date) or not isinstance(b, _date):
            return skip("one or both dates unparseable")
        ok = a <= b
        return RuleOutcome(rule.name, "pass" if ok else "fail", involved, rule.severity,
                           f"{rule.fields[0]}={a} <= {rule.fields[1]}={b}")

    # Defensive: unreachable while `kind` stays a closed Literal, but a new
    # rule kind added without a branch here must skip, never silently pass.
    return skip(f"unknown rule kind {rule.kind!r}")  # type: ignore[unreachable]


def _intrinsic_checks(values: dict[str, Any], schema: DocumentSchema) -> list[RuleOutcome]:
    """Type and format checks the schema implies without anyone writing a rule.

    A `money` field whose value does not parse as a number, or a `date` that does not parse
    as a date, is wrong regardless of what the sum rules say.
    """
    outcomes: list[RuleOutcome] = []
    for spec in schema.fields:
        raw = values.get(spec.name)
        if raw is None or str(raw).strip() == "":
            continue

        normalised = normalise(
            raw,
            spec.type,
            locale=schema.field_locale(spec.name),
            date_order=schema.field_date_order(spec.name),
            enum_values=spec.enum_values,
        )

        if spec.type in (FieldType.NUMBER, FieldType.MONEY):
            ok = isinstance(normalised, Decimal)
            outcomes.append(RuleOutcome(
                f"type:{spec.name}", "pass" if ok else "fail", (spec.name,), "error",
                f"{raw!r} parses as a number: {ok}",
            ))
        elif spec.type is FieldType.DATE:
            from datetime import date as _date

            ok = isinstance(normalised, _date)
            outcomes.append(RuleOutcome(
                f"type:{spec.name}", "pass" if ok else "fail", (spec.name,), "error",
                f"{raw!r} parses as a date: {ok}",
            ))
        elif spec.type is FieldType.ENUM and spec.enum_values:
            allowed = {v.casefold() for v in spec.enum_values}
            ok = str(normalised).casefold() in allowed
            outcomes.append(RuleOutcome(
                f"enum:{spec.name}", "pass" if ok else "fail", (spec.name,), "error",
                f"{raw!r} in {spec.enum_values}: {ok}",
            ))

        if spec.pattern:
            ok = re.fullmatch(spec.pattern, str(raw).strip()) is not None
            outcomes.append(RuleOutcome(
                f"pattern:{spec.name}", "pass" if ok else "fail", (spec.name,), "warning",
                f"{raw!r} against /{spec.pattern}/",
            ))
    return outcomes
