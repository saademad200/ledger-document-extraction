.DEFAULT_GOAL := help
PY ?= .venv/bin/python
LEDGER ?= .venv/bin/ledger
CORPUS ?= data/corpora/synthetic-invoices/manifest.json
SCHEMA ?= configs/invoice.json

.PHONY: help setup lint types test check bench bench-fast corpus demo probe clean

help:  ## show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

setup:  ## create the venv and install with dev extras
	uv venv .venv
	uv pip install --python .venv/bin/python -e ".[dev]"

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

demo:  ## extract one real document and show the decisions
	$(LEDGER) extract $(shell $(PY) -c "import json,pathlib;m=json.loads(pathlib.Path('$(CORPUS)').read_text());print(pathlib.Path('$(CORPUS)').parent/[d for d in m['documents'] if d['split']=='test'][0]['path'])") \
		--schema $(SCHEMA) --hunter-model claude-haiku-4-5 --mapper-model claude-haiku-4-5

clean:  ## remove caches and build artifacts
	rm -rf .pytest_cache .mypy_cache .ruff_cache **/__pycache__ dist build *.egg-info
