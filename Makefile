# PokéGrade — developer targets
# Run all commands from the pokemon-grading/ directory.
# ANTHROPIC_API_KEY must be set in your environment.

.PHONY: help serve ingest eval eval-smoke gate set-baseline install

# ── Default ────────────────────────────────────────────────────────────────────

help:
	@echo ""
	@echo "  PokéGrade — available targets"
	@echo "  ──────────────────────────────────────────────────────"
	@echo "  make install        Install Python dependencies"
	@echo "  make ingest         Build / rebuild the RAG index from rag/corpus/"
	@echo "  make degrade        Regenerate deliberately degraded eval images"
	@echo "  make serve          Start the local web server on :7777"
	@echo "  make eval           Full 35-card eval run + gate check"
	@echo "  make eval-smoke     Quick 5-card smoke test (no gate)"
	@echo "  make eval-degraded  Run degraded cards only (hallucination check)"
	@echo "  make gate           Gate-check the latest eval run vs baseline"
	@echo "  make set-baseline   Pin the latest eval run as the new baseline"
	@echo "  ──────────────────────────────────────────────────────"
	@echo "  Required env: ANTHROPIC_API_KEY"
	@echo ""

# ── Setup ──────────────────────────────────────────────────────────────────────

install:
	pip install -r requirements.txt

# ── RAG ────────────────────────────────────────────────────────────────────────

ingest:
	python scripts/ingest_rubric.py

# ── Degraded images ────────────────────────────────────────────────────────────

degrade:
	python scripts/degrade_images.py

# ── Server ─────────────────────────────────────────────────────────────────────

serve:
	uvicorn app.server:app --port 7777 --reload

# ── Eval ───────────────────────────────────────────────────────────────────────

eval:
	python eval/run.py
	@$(MAKE) --no-print-directory gate

eval-smoke:
	python eval/run.py --limit 5

eval-degraded:
	python eval/run.py --filter degraded

# ── Gating ─────────────────────────────────────────────────────────────────────

gate:
	@python scripts/gate.py; \
	EXIT=$$?; \
	if [ $$EXIT -eq 1 ]; then \
	  echo "Hint: check eval/reports/ for the latest HTML report."; \
	fi; \
	exit $$EXIT

set-baseline:
	python scripts/gate.py --set-baseline
