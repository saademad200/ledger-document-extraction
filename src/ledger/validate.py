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

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Literal

from ledger.normalise import ABSENT, Absent, FieldType, normalise

if TYPE_CHECKING:
    from ledger.schema import DocumentSchema, FieldSpec, TableSpec, ValidationRule

__all__ = [
    "MAX_VALIDATION_CONTRIBUTION",
    "RuleOutcome",
    "ValidationReport",
    "validate",
    "validate_row",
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


@dataclass(frozen=True)
class _Scope:
    """The set of field specs a rule is allowed to talk about.

    Rules were originally written against `DocumentSchema` directly, which quietly assumed
    every rule operates on top-level fields. Row rules operate on a table's *columns*, which
    are `FieldSpec`s too but live somewhere else entirely. Rather than write a second rule
    evaluator for rows -- two implementations of `sum` that drift apart is exactly how a
    table check ends up using different tolerance semantics from the document check -- the
    evaluator was narrowed to depend only on this: a list of specs and the locale defaults
    they inherit. Document rules and row rules then run through identical code.
    """

    specs: tuple[FieldSpec, ...]
    locale: str
    date_order: str

    def spec(self, name: str) -> FieldSpec | None:
        return next((s for s in self.specs if s.name == name), None)

    def type_of(self, name: str) -> FieldType:
        spec = self.spec(name)
        return spec.type if spec else FieldType.MONEY

    def locale_of(self, name: str) -> str:
        spec = self.spec(name)
        return (spec.locale if spec and spec.locale else None) or self.locale

    def date_order_of(self, name: str) -> str:
        spec = self.spec(name)
        return (spec.date_order if spec and spec.date_order else None) or self.date_order


def _document_scope(schema: DocumentSchema) -> _Scope:
    return _Scope(tuple(schema.fields), schema.locale, schema.date_order)


def validate(values: dict[str, Any], schema: DocumentSchema) -> ValidationReport:
    """Run every rule in the schema against one extracted record."""
    scope = _document_scope(schema)
    report = ValidationReport()
    for rule in schema.rules:
        report.outcomes.append(_evaluate(rule, values, scope))
    report.outcomes.extend(_intrinsic_checks(values, scope))
    return report


def validate_row(
    row: dict[str, Any], table: TableSpec, schema: DocumentSchema
) -> ValidationReport:
    """Run a table's `row_rules` against ONE row of that table.

    The point of a per-row check is not that it catches more errors than a document-level
    one -- often it catches the same arithmetic. The point is that its answer *varies from
    row to row*. Every cell in a table currently inherits a single per-document confidence,
    which is why line items cannot be certified: a bound needs a score that discriminates,
    and a constant discriminates nothing.

    A row check is still only a signal, and a weaker one than it looks. `qty x unit == total`
    passes when all three numbers were read off the wrong line, and it passes trivially on
    the very common receipt row where qty is 1.
    """
    scope = _Scope(tuple(table.columns), schema.locale, schema.date_order)
    report = ValidationReport()
    for rule in table.row_rules:
        report.outcomes.append(_evaluate(rule, row, scope))
    report.outcomes.extend(_intrinsic_checks(row, scope))
    return report


def _num(values: dict[str, Any], name: str, scope: _Scope) -> Decimal | Absent:
    out = normalise(values.get(name), scope.type_of(name), locale=scope.locale_of(name))
    return out if isinstance(out, Decimal | Absent) else ABSENT


def _evaluate(rule: ValidationRule, values: dict[str, Any], scope: _Scope) -> RuleOutcome:
    involved = tuple(rule.fields + ([rule.target] if rule.target else []))

    def skip(reason: str) -> RuleOutcome:
        # Skipping is not passing. A rule that could not run must never contribute
        # confidence -- that would let a missing value manufacture reassurance.
        return RuleOutcome(rule.name, "skipped", involved, rule.severity, reason)

    if rule.kind in ("sum", "product"):
        parts = [_num(values, f, scope) for f in rule.fields]
        target = _num(values, rule.target, scope) if rule.target else ABSENT
        if any(isinstance(p, Absent) for p in parts) or isinstance(target, Absent):
            return skip("one or more operands absent")
        operands = [p for p in parts if isinstance(p, Decimal)]
        if rule.kind == "sum":
            computed = sum(operands, Decimal(0))
            shown = "+".join(rule.fields)
        else:
            computed = Decimal(1)
            for p in operands:
                computed *= p
            shown = "*".join(rule.fields)
        delta = abs(computed - target)
        ok = delta <= Decimal(str(rule.tolerance))
        return RuleOutcome(
            rule.name, "pass" if ok else "fail", involved, rule.severity,
            f"{rule.kind}({shown})={computed} vs {rule.target}={target} (delta {delta})",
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
        val = _num(values, name, scope)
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
                      date_order=scope.date_order_of(rule.fields[0]))
        b = normalise(values.get(rule.fields[1]), FieldType.DATE,
                      date_order=scope.date_order_of(rule.fields[1]))
        from datetime import date as _date

        if not isinstance(a, _date) or not isinstance(b, _date):
            return skip("one or both dates unparseable")
        ok = a <= b
        return RuleOutcome(rule.name, "pass" if ok else "fail", involved, rule.severity,
                           f"{rule.fields[0]}={a} <= {rule.fields[1]}={b}")

    # Defensive: unreachable while `kind` stays a closed Literal, but a new
    # rule kind added without a branch here must skip, never silently pass.
    return skip(f"unknown rule kind {rule.kind!r}")


def _intrinsic_checks(values: dict[str, Any], scope: _Scope) -> list[RuleOutcome]:
    """Type and format checks the schema implies without anyone writing a rule.

    A `money` field whose value does not parse as a number, or a `date` that does not parse
    as a date, is wrong regardless of what the sum rules say.
    """
    outcomes: list[RuleOutcome] = []
    for spec in scope.specs:
        raw = values.get(spec.name)
        if raw is None or str(raw).strip() == "":
            continue

        normalised = normalise(
            raw,
            spec.type,
            locale=scope.locale_of(spec.name),
            date_order=scope.date_order_of(spec.name),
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
