# WBS.md (Work Breakdown Structure)

## Phase 1: Core Engine & Accuracy Baseline
- [ ] Initialize Python project (uv/poetry).
- [ ] Create basic Pydantic schema structure for dynamic extraction.
- [ ] Implement Claude API client wrapper (Text & Vision).
- [ ] Build basic ingestion routing (PDF vs Image).
- [ ] **CRITICAL:** Build the Accuracy Benchmark Harness.
- [ ] Create a small local dataset of 5-10 invoices/receipts with ground truth JSONs.
- [ ] **Exit Criteria:** Core engine runs on test set and outputs an objective accuracy score.

## Phase 2: Validation & Hard Cases
- [ ] Implement Validation Engine (Pydantic rule checking, cross-field anchors).
- [ ] Implement confidence scoring parsing from Claude output.
- [ ] Refine prompts for handling multi-page tables and skew.
- [ ] **Exit Criteria:** Accuracy score improves on complex layouts; invalid totals automatically flag as `needs_review`.

## Phase 3: Review Loop & Continuous Learning
- [ ] Create SQLite schema for Review Queue.
- [ ] Implement functions to insert failed extractions into Queue.
- [ ] Implement functions to "correct" fields in Queue.
- [ ] Wire corrected examples back into the Claude prompt as dynamic few-shot.
- [ ] **Exit Criteria:** A failed extraction corrected by a human prevents the same mistake on a similar document.

## Phase 4: CI/CD & Adversarial Verification
- [ ] Set up GitHub Actions workflow.
- [ ] Integrate Benchmark Harness into CI (fails on regression).
- [ ] Write adversarial test scripts aiming to produce "confident wrong" outputs.
- [ ] Update engine to patch adversarial findings.
- [ ] **Exit Criteria:** CI passes only when accuracy is above threshold (e.g. >95% on clean, >85% on messy).

## Phase 5: Packaging & Productization
- [ ] Finalize `README.md` with polished setup and usage instructions.
- [ ] Create schema authoring guide.
- [ ] Polish `PRODUCT.md` for Upwork portfolio and project catalog.
- [ ] Ensure Dockerfile and Makefile are fully functional.
- [ ] **Exit Criteria:** The repo looks and functions like an elite, funded product.
