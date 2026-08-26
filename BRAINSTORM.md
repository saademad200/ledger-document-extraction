# BRAINSTORM.md

## The "Elite" Standard

An elite document extraction system is not just a wrapper around an LLM API. It is an engine designed for production robustness.

**Elite Differentiators:**
1. **Any-Schema Config:** A new client use-case takes 5 minutes to deploy. Write a Pydantic class, provide 3 reference examples. Zero code changes required.
2. **Confidence + Review Loop:** The system knows when it doesn't know. It routes uncertain fields to a human.
3. **Objective Accuracy Harness:** Every commit runs against a golden dataset. If precision drops, the build fails.
4. **Self-Checking via Anchors:** It doesn't just extract "Total: $100". It extracts "Subtotal: $90", "Tax: $10", and the engine asserts `Subtotal + Tax == Total`.
5. **Cost-Aware Fast Paths:** If a document is a native PDF (selectable text), the system extracts the text using `pdfplumber` and passes text to Claude, avoiding expensive Vision tokens.

## Adversarial Analysis: How this Product Dies

| Failure Mode | Impact | Design Answer |
| :--- | :--- | :--- |
| **Silent Wrong Values (Confident Wrong)** | **FATAL.** If the system hallucinates an invoice amount and passes it with high confidence, trust is broken immediately. | **Multi-layer Validation:** Hard rule validation (regex, type checks), cross-field mathematical anchors (sums must match totals), and prompt-engineered confidence scores. If validation fails, confidence is forced to 0, routing to human review. |
| **Overconfidence** | High. LLMs are notoriously sycophantic and overconfident. Prompting for "confidence: 1-10" often yields 10s even when wrong. | **Calibrated Confidence:** We will prompt for reasoning *before* confidence, require self-reflection, and calibrate against the validation engine. E.g., if a date field cannot be parsed as a real date, the LLM confidence is ignored. |
| **Table Mangling** | High. Missing rows in an invoice means lost money. | **Pagination & Line-Item Anchors:** Force the model to extract `total_line_items_count` independently, then assert `len(items) == count`. Use `pdfplumber` for native PDFs. |
| **Cost Blowup** | Medium. Vision tokens are expensive at scale. | **Native-Text Fast Path:** Always try `pdfminer/pdfplumber` first. If text density > threshold, use text-only Claude. Only use Vision for images/scans. |
| **Un-provable Accuracy** | Medium. "It works on my demo receipt" doesn't sell enterprise software. | **Accuracy Benchmark CI:** The CI pipeline runs a script against a local golden dataset of 20 annotated receipts/invoices. Emits a markdown table of precision/recall. |
