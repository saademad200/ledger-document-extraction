# ARCHITECTURE.md

## High-Level Flow

```mermaid
graph TD
    A[Input Document: PDF, Image] --> B[Ingestion & Router]
    B --> C{Is Native Text PDF?}
    C -->|Yes| D[pdfplumber Fast Path]
    C -->|No| E[pdf2image + Vision Router]
    D --> F[LLM Config Builder]
    E --> F
    F --> G[Claude API]
    G --> H[Raw JSON Output]
    H --> I[Validation Engine]
    I --> J{Validation Pass?}
    J -->|Yes| K[Confidence Check]
    J -->|No| L[Review Queue Store]
    K --> M{Confidence > Threshold?}
    M -->|Yes| N[Final Output: JSON/Parquet]
    M -->|No| L
    L --> O[Human Review UI/API]
    O --> P[Update Few-Shot DB]
    P --> N
```

## Core Components

### 1. Ingestion & Pre-processing
- **Native Text Detector:** Checks if a PDF contains a minimum threshold of selectable text.
- **Render Engine:** Converts image-based PDFs to images using `pdf2image` for Claude Vision. Resizes images to fit Claude max limits while preserving aspect ratio.

### 2. Schema Layer (Config)
- Driven purely by `pydantic`.
- Users define extraction targets as Pydantic models with `Field(description="...")`.
- The engine dynamically generates JSON schema from these models to enforce Claude's output structure.

### 3. Extraction Engine (Claude Client)
- Wraps `anthropic` client.
- Injects dynamic few-shot examples (pulled from SQLite based on the active schema).
- Prompts Claude for both the data and reasoning/confidence per field.

### 4. Validation Engine
- Runs `model_validate` via Pydantic.
- Executes custom rules (e.g., cross-field mathematical anchors like `Subtotal + Tax == Total`).
- Flags specific fields that fail validation, setting their confidence to 0.

### 5. Review Queue Store (SQLite)
- Persists failed or low-confidence extractions.
- Stores the document path, schema name, raw output, and validation errors.
- Exposes functions to mark fields as corrected by a human.

### 6. Accuracy Benchmark Harness
- A standalone CI tool.
- Takes a folder of ground-truth JSONs and test documents.
- Runs the engine, computes field-level exact match, precision, and recall.
- Outputs `reports/accuracy.json` and fails CI if precision < target (e.g., 90%).

## Data Models

**Extraction Request**
```python
class ExtractionRequest(BaseModel):
    document_path: str
    schema_name: str
    target_model: type[BaseModel]
```

**Extraction Response**
```python
class ExtractionResponse(BaseModel):
    data: BaseModel # The user's requested model
    confidence_scores: dict[str, float]
    needs_review: bool
    validation_errors: list[str]
```
