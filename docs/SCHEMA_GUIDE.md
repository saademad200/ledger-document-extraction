# Authoring a schema

A new document type is a schema plus a few labelled samples. No engine code changes. This is
the whole delivery moat, so it is worth getting the schema right — most of the accuracy on a
new job comes from this file, not from the pipeline.

```bash
ledger validate-schema configs/my_schema.json   # checks it and prints the JSON Schema
```

---

## The shape

```json
{
  "id": "purchase_order.v1",
  "name": "Purchase order",
  "description": "A purchase order issued by a buyer to a supplier.",
  "locale": "en",
  "date_order": "DMY",
  "fields": [ ... ],
  "tables": [ ... ],
  "rules":  [ ... ]
}
```

`tables` is optional; a schema with only scalar fields omits it. Table columns are field
specs (see "Fields" below) and a table may carry `row_rules` (see "Rules").

`id` and the content together produce a **version hash**. Every extraction records it, so a
decision can be traced back to the exact schema that produced it. Edit the schema and the
version changes automatically — you never bump it by hand, and you cannot forget to.

---

## Fields

```json
{
  "name": "total_amount",
  "type": "money",
  "required": true,
  "nullable": false,
  "description": "The final amount payable, exactly as printed.",
  "aliases": ["TOTAL DUE", "Balance Payable", "Amount Due"],
  "pii": false
}
```

### `description` is prompt text — treat it as such

This is the single highest-leverage field in the file. It goes straight into the model's
instructions. Write it the way you would explain the field to a new analyst.

| Weak | Strong |
|---|---|
| `"the total"` | `"The final amount payable including tax, exactly as printed. Not the subtotal and not any per-line amount."` |
| `"date"` | `"The date the invoice was issued, not the due date and not the delivery date."` |
| `"supplier"` | `"The company that issued the invoice. Not the buyer, whose name also appears on the page."` |

The pattern that pays: **say what the field is not.** Most extraction errors are the model
picking a nearby plausible value, and one clause naming the confusable neighbour prevents it.

### `aliases` do two jobs

They tell the model what the field is printed as, **and** they let the engine verify an
absence. When the model returns nothing, the anchor looks for these labels on the page: no
label found means the null is corroborated; a label found with a value beside it means the
model probably missed something, and the field goes to review.

**Consequence: a field with no aliases cannot have its absence checked.** List every label
you have actually seen on a real document.

### `required` drives document straight-through

A document goes straight through only when **every** required field is auto-accepted and
correct. Marking everything required will drive that number to near zero; marking nothing
required makes it meaningless.

Rule of thumb: required = the fields that must be right before the document can be posted
without a human. Usually 3–6 of them.

### `nullable` — keep it `true` unless you are certain

`nullable: true` gives the model an explicit way to say "not present". Take that away and it
invents, because you have left it no representable alternative. Set `false` only for fields
that genuinely appear on every single document of this type.

### `pii` marks a field for redacted export

`"pii": true` on a field (or on a table column) hides its value in redacted-export mode:
`ledger extract --redact-pii` replaces the value with `[REDACTED]` in the JSON output and the
saved file, and table columns are reported as `<table>.<column>`. The flag changes nothing
about extraction or scoring; it only governs what leaves the machine in an export.

### Types

| Type | Use for | Notes |
|---|---|---|
| `string` | references, names, free text | compared casefolded, terminal punctuation stripped |
| `money` | amounts | extracted as a **string** so the raw glyphs survive to the locale-aware parser |
| `number` | quantities, percentages | same parsing as money, without currency stripping |
| `date` | dates | parsed to ISO via `date_order`; two-digit years are never given a century |
| `enum` | fixed value sets | requires `enum_values` |
| `bool` | yes/no flags | |

### Locale is a correctness issue, not a formatting one

`1.234` is **1234** in `de` and **1.234** in `en`. Guessing corrupts money by 1000×.

Set `locale` and `date_order` at document level, and override per field where a document
mixes conventions:

```json
{"name": "eu_total", "type": "money", "locale": "de", "description": "..."}
```

---

## Rules

Rules are declarative data, so a new job stays a config change.

```json
{"name": "totals_add_up", "kind": "sum",
 "fields": ["subtotal", "tax_amount"], "target": "total_amount",
 "tolerance": 0.02, "severity": "warning"}
```

| `kind` | Checks |
|---|---|
| `sum` | `sum(fields) == target` within `tolerance` |
| `equals` | two fields match after normalisation |
| `regex` | a field matches `pattern` |
| `range` | a numeric field falls within `minimum`/`maximum` |
| `not_empty` | a field is present |
| `date_order` | `fields[0] <= fields[1]` |
| `product` | `fields[0] * fields[1] * ... == target` within `tolerance` |

### What rules are for — and what they are not

A rule is a **confidence signal, capped at 0.25 of a field's score**. It can never carry a
field over the accept threshold on its own.

That is deliberate, and it is worth internalising before you write a rule set you trust too
much: `subtotal + tax = total` passes perfectly happily when all three values were read from
the **wrong column**. The arithmetic is self-consistent and the extraction is entirely wrong.
The benchmark measures and publishes the **validated-but-wrong rate** precisely so this is
visible rather than assumed away.

A rule that cannot run — because an operand is missing — is recorded as `skipped`, never as
`passed`. A missing value must not be able to manufacture reassurance.

### `row_rules` — the same rules, evaluated per row

A table may carry `row_rules`, which run against **one row's columns** rather than the
document's top-level fields:

```json
{"name": "line_items", "description": "...",
 "columns": [
   {"name": "description", "type": "string", "description": "..."},
   {"name": "quantity",    "type": "number", "description": "..."},
   {"name": "unit_price",  "type": "money",  "description": "..."},
   {"name": "line_total",  "type": "money",  "description": "..."}],
 "row_rules": [
   {"name": "row_math", "kind": "product",
    "fields": ["quantity", "unit_price"], "target": "line_total",
    "tolerance": 0.02, "severity": "warning"}]}
```

Every `kind` above is available, evaluated by the *same* code as document rules — there is
not a second implementation of `sum` that can drift apart from the first. A rule referencing
a column the table does not declare is rejected at load time rather than skipping silently
forever, which is what a typo used to buy you.

The reason `row_rules` exist is not that they catch errors a document-level rule misses.
Often they catch the same arithmetic. It is that their answer **varies from row to row**, and
a per-row signal is what makes line items certifiable at all — a score that takes one value
per document has no order statistics for a conformal bound to use. See D-23.

Two honest limits, both worth stating to a client before they over-trust a row rule:

* On a receipt where quantity is almost always 1, `quantity × unit_price == line_total` passes
  trivially and tells you nothing.
* It passes just as happily when all three numbers were read off the **wrong line**.

Note also that a rule operand must parse as a number under its **declared column type**. A
`quantity` column typed `string` because the corpus writes `"1 x"` and `"x1"` will make every
`product` rule `skipped`, not `failed` — correct behaviour, but it means the rule buys nothing
on that schema.

---

## The workflow for a new client job

1. **Collect 10–20 real documents** covering the layouts you expect. Variety matters more
   than volume at this stage.
2. **Write the schema.** Descriptions first, aliases from the actual documents in front of you.
3. `ledger validate-schema` — catches duplicate names, rules pointing at fields that do not
   exist (which would silently never fire and look exactly like rules that always pass), and
   malformed rule shapes.
4. **Run one document** and read the per-field output: value, confidence, anchor kind, page.
   Fix descriptions where the anchor is `absent` or the value is wrong.
5. **Label a calibration corpus.** This is the part clients underestimate — see below.
6. `ledger bench` → certificate → `ledger extract --certificate ...`.

## How much labelled data before anything is certified

**Measured, not estimated.** `scripts/calibration_size_study.py` draws random subsets of
increasing size (by document, never by field) and asks whether each certifies:

| Calibration documents | P(certifies) | Median coverage | What blocks it |
|---|---|---|---|
| 10–25 | 0.00 | — | too few documents |
| 30 | 0.47 | 0.27 | too few accepted fields |
| **40** | **0.95** | 0.24 | — |
| 60 | 1.00 | 0.24 | — |

**~40 calibration documents certify reliably at α=0.05, which is ~200 labelled documents
overall** at the 60/20/20 split.

An earlier version of this guide said ~150, derived from the code's own gate constants rather
than from evidence. The measurement says 150 is not enough: at 30 calibration documents only
47% of draws certify. The number here is the measured one.

The gates themselves:

| Gate | Requirement |
|---|---|
| Calibration documents | ≥ 30 in the threshold half (necessary, and per the study not sufficient) |
| Accepted fields at the chosen threshold | ≥ 50 |
| Distinct confidence values | ≥ half the sample, floor 50, ceiling 200 |

Below that, the schema stays **`UNCALIBRATED`**: the engine still extracts, still anchors and
still scores, but **nothing is auto-accepted** and every output says so. That is not a
degraded mode hidden in a footnote — it is printed on every result.

There is also a counter-intuitive constraint worth knowing up front: **if the extractor is
perfect on your calibration set, it cannot be calibrated.** With zero errors there is nothing
for the confidence model to learn from, the score distribution collapses, and the tie-mass
gate refuses to issue a threshold. Calibration data needs to contain mistakes to be useful.

---

## A worked example

`configs/invoice.json` is a complete, benchmarked schema: seven fields, four required
(`invoice_number`, `invoice_date`, `supplier_name`, `total_amount`), two rules, aliases drawn
from four real layouts, and a deliberately optional `purchase_order_number` so that invention
has something to be measured against. `configs/cord_receipt.json` is the worked example with a
table (`line_items`) and `row_rules`.

Copy it and change the descriptions first.
