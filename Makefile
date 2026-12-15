.DEFAULT_GOAL := help
PY ?= .venv/bin/python
LEDGER ?= .venv/bin/ledger
CORPUS ?= data/corpora/hard-photos/manifest.json
SCHEMA ?= configs/invoice.json

.PHONY: help setup lint types test check bench bench-fast bench-cord corpus \
        corpus-hard corpus-cord demo demo-cord serve probe clean

help:  ## show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

setup:  ## create the venv from uv.lock with the dev and api extras (what CI installs)
	uv sync --locked --inexact --extra dev --extra api

lint:  ## ruff
	$(PY) -m ruff check src tests scripts

types:  ## mypy (strict)
	$(PY) -m mypy

test:  ## unit tests (no model calls)
	$(PY) -m pytest -q

check: lint types test  ## everything CI runs except the benchmark

corpus:  ## regenerate the synthetic corpus (deterministic)
	$(PY) scripts/make_corpus.py -n 380 --out data/corpora/synthetic-invoices

corpus-hard:  ## generate the degraded-photograph corpus for the OCR head-to-head
	$(PY) scripts/make_corpus.py -n 60 --hard --out data/corpora/hard-photos

probe:  ## re-verify what the zero-cost backend can actually do (costs a little quota)
	$(PY) scripts/probe_backend.py --json docs/evidence/probe_results.json

bench:  ## full benchmark: calibrate on held-out data, measure test (COSTS QUOTA)
	$(LEDGER) bench --corpus $(CORPUS) --schema $(SCHEMA) --concurrency 6

bench-fast:  ## same, on the cheap model
	$(LEDGER) bench --corpus $(CORPUS) --schema $(SCHEMA) \
		--hunter-model claude-haiku-4-5 --mapper-model claude-haiku-4-5 --concurrency 6

demo:  ## extract one real document and explain every decision (COSTS A LITTLE QUOTA)
	$(PY) scripts/demo.py --corpus $(CORPUS) --schema $(SCHEMA) \
		--certificate reports/BASELINE_CERT.json

demo-cord:  ## same, on a real CORD receipt with line items
	$(PY) scripts/demo.py --corpus data/corpora/cord/manifest.json \
		--schema configs/cord_receipt.json

serve:  ## run the HTTP service (needs the [api] extra)
	.venv/bin/uvicorn ledger.api:create_app --factory --host 127.0.0.1 --port 8000

corpus-cord:  ## build the CORD-v2 corpus (CC BY-SA 4.0, images not committed)
	$(PY) scripts/build_cord_corpus.py --out data/corpora/cord

bench-cord:  ## benchmark on CORD — the corpus with a published comparable baseline
	$(LEDGER) bench --corpus data/corpora/cord/manifest.json \
		--schema configs/cord_receipt.json --concurrency 6 --allow-tier1

clean:  ## remove caches and build artifacts
	rm -rf .pytest_cache .mypy_cache .ruff_cache **/__pycache__ dist build *.egg-info
