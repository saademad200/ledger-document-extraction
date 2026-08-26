# RESEARCH.md

## The Landscape of Document Extraction

The state of the art (SOTA) in document extraction has evolved rapidly through three distinct eras:
1. **Heuristics + Traditional OCR:** Tesseract/Abbyy OCR followed by regex or template-based coordinate extraction. Highly rigid, fails on new layouts.
2. **Layout-Aware Deep Learning:** LayoutLMv3, Donut, and specialized models (Textract, Rossum, Docsumo). These models fuse spatial (bounding box) and textual features. They are robust but require training/fine-tuning for new document types or languages, and proprietary APIs can be expensive.
3. **Vision-Language Models (VLMs):** Claude 3/3.5 Vision, GPT-4o. These models treat the document image directly, possessing incredible zero-shot reasoning, handwriting recognition, and layout comprehension. They require zero training data for new schemas.

## Chosen Approach: Claude Vision Core

**Why Claude?**
We will build the core engine around Claude API (specifically Claude 3.5 Sonnet for optimal cost/intelligence ratio).
- **Zero Added Infra Cost:** No specialized GPU servers for LayoutLM or Donut. No proprietary OCR API costs (like Textract or Azure Document Intelligence).
- **Flexibility:** A single API can extract invoices, driver's licenses, handwritten medical forms, and dense tables simply by changing the Pydantic schema definition.
- **Superior Handwriting & Layout Reasoning:** Claude has shown exceptional capability in reading photographed handwriting and understanding implied table structures without explicit grid lines.

## Hard Cases and Countermeasures

1. **Skew/Rotation & Low-Res Photos:**
   - *Traditional OCR:* Fails catastrophically without heavy OpenCV preprocessing (deskew, binarization).
   - *Claude Vision:* Handles moderate skew and poor lighting natively. We will use standard image optimization (resizing to fit Claude's max token dimensions without exceeding them) but avoid destructive binarization.
2. **Handwriting:**
   - Claude heavily outperforms open-source Tesseract on cursive and messy handwriting.
3. **Dense Tables / Line Items:**
   - *Failure Mode:* LLMs tend to skip rows or misalign columns in highly dense, multi-page tables.
   - *Countermeasure:* We will use `pdfplumber` for PDF-native text and `Camelot` for native table structures as a fast-path fallback. For vision, we will prompt Claude to extract tables row-by-row and output them in a structured JSON list, requiring a row-count anchor.
4. **Multi-Doc Pages (e.g., several receipts scanned on one page):**
   - *Countermeasure:* The system will have a `pre-segmentation` prompt or heuristic that identifies independent document bounding regions before structured extraction, or a schema that explicitly supports `List[Document]`.

## Proving Accuracy

To objectively prove quality (avoiding the "looks right" trap):
- **Metric:** Field-level Exact Match (EM) and Normalized Exact Match (e.g., standardizing dates, float parsing) against a ground-truth dataset.
- **Precision/Recall:** Measured per field across the corpus.
- **Cost Efficiency:** Measure token usage per document to benchmark cost against Textract.
