"""Is a measured "invention" the model's fault, or the ground truth's?

Written after finding one CORD receipt where the model emitted an extra line the annotation
had omitted, and the arithmetic proved the model right: gold's single item was 100,000, the
extra row was 909, and the receipt's own printed subtotal was 100,909.

The tempting move at that point is to conclude that the invention rate is inflated by
annotation gaps. This script exists to check that instead of assuming it -- and the answer
was NO. Across the CORD test split only **1 of 28 extra rows** is corroborated by arithmetic;
two documents show the model plainly wrong. The one clean case was the exception, and
generalising from it would have been exactly the kind of comfortable conclusion this whole
project is built to distrust.

Method: if the predicted line totals sum to the receipt's own printed subtotal and the gold
rows do not, the document itself corroborates the extra rows. Cache-warm; no model calls.

Known limit: the sum comparison inherits the schema's locale, and CORD mixes conventions, so
a handful of documents land in "neither sum matches". Those are reported, not silently
dropped -- it is a diagnostic, not a published metric.
"""
from decimal import Decimal

from ledger.backends import ClaudeCLIBackend, TranscriptCache
from ledger.corpus import Corpus
from ledger.engine import LedgerEngine
from ledger.normalise import FieldType, normalise
from ledger.schema import load_schema

schema = load_schema("configs/cord_receipt.json")
corpus = Corpus.from_manifest("data/corpora/cord/manifest.json")
engine = LedgerEngine(schema, ClaudeCLIBackend(cache=TranscriptCache()), certificate=None,
                      hunter_model="claude-sonnet-5", mapper_model="claude-haiku-4-5")

def total_of(rows):
    s, n = Decimal(0), 0
    for r in rows or []:
        v = normalise((r or {}).get("line_total"), FieldType.MONEY, locale="de")
        if isinstance(v, Decimal):
            s += v
            n += 1
    return s, n

pred_wins = gold_wins = neither = both = 0
extra_rows_corroborated = extra_rows_total = 0

for doc in corpus.split("test"):
    r = engine.process(doc.path, doc_id=doc.doc_id)
    pred = (r.tables.get("line_items") or {}).get("rows", [])
    gold = doc.gold.get("line_items", [])
    delta = len(pred) - len(gold)
    if delta <= 0:
        continue
    extra_rows_total += delta

    anchor_val = normalise(doc.gold.get("subtotal_price"), FieldType.MONEY, locale="de")
    if not isinstance(anchor_val, Decimal):
        anchor_val = normalise(doc.gold.get("total_price"), FieldType.MONEY, locale="de")
    if not isinstance(anchor_val, Decimal):
        neither += 1
        continue

    ps, _ = total_of(pred)
    gs, _ = total_of(gold)
    p_ok = abs(ps - anchor_val) <= Decimal("1")
    g_ok = abs(gs - anchor_val) <= Decimal("1")
    if p_ok and not g_ok:
        pred_wins += 1
        extra_rows_corroborated += delta
        print(f"  GOLD INCOMPLETE {doc.doc_id}: pred sum {ps} == printed {anchor_val}, "
              f"gold sum {gs} (+{delta} row(s))")
    elif g_ok and not p_ok:
        gold_wins += 1
        print(f"  MODEL WRONG     {doc.doc_id}: gold sum {gs} == printed {anchor_val}, "
              f"pred sum {ps} (+{delta} row(s))")
    elif p_ok and g_ok:
        both += 1
    else:
        neither += 1

print()
print(f"documents where the model added rows : {pred_wins + gold_wins + both + neither}")
print(f"  arithmetic backs the MODEL (gold incomplete) : {pred_wins}")
print(f"  arithmetic backs the GOLD  (model invented)  : {gold_wins}")
print(f"  both sums match / neither does               : {both} / {neither}")
print(f"extra rows total {extra_rows_total}, of which arithmetic-corroborated "
      f"{extra_rows_corroborated}")
