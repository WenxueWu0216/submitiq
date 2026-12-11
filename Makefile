# SubmitIQ developer commands. `make setup && make eval && make demo` runs fully offline.
VENV ?= .venv
PY ?= $(VENV)/bin/python
PIPELINE ?= final
SPLIT ?= test
BACKEND ?= replay

.PHONY: setup data test eval eval-dev eval-all gate demo seed serve synth eval-smoke eval-live-cheap eval-live eval-live-all export-reviewed clean \
	parity eval-agent eval-agent-dev-haiku eval-agent-live integration-eval integration-eval-llm order-service up up-tracing down agent-results

setup:
	python3 -m venv $(VENV)
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -r requirements-dev.txt
	@command -v tesseract >/dev/null || echo "WARNING: tesseract not found (brew install tesseract / apt-get install tesseract-ocr). Scanned pages will not be read."
	@echo "setup complete"

data:            ## regenerate the synthetic dataset (deterministic)
	$(PY) data/generate.py

test:
	$(PY) -m pytest

eval:            ## headline eval: final pipeline, test split, replay backend
	$(PY) -m evals.run --pipeline $(PIPELINE) --split $(SPLIT) --backend $(BACKEND)

eval-dev:
	$(PY) -m evals.run --pipeline $(PIPELINE) --split dev --backend $(BACKEND)

eval-all:        ## every pipeline variant on both splits (feeds docs/experiment_log.md)
	$(PY) scripts/run_all_evals.py --backend $(BACKEND)

gate:            ## what CI runs: eval on all 120 and compare with evals/baseline.json
	$(PY) -m evals.run --pipeline $(PIPELINE) --split all --backend replay --out evals/results/scratch --quiet
	$(PY) -m evals.gate $$(ls -t evals/results/scratch/*_$(PIPELINE)_all_replay.json | head -1)

demo:            ## run one submission end-to-end and print the triage summary
	$(PY) -m submitiq.demo

seed:            ## load 12 demo packages into the service database
	$(PY) scripts/seed_demo.py

export-reviewed: ## approved reviews -> data/reviewed/ eval cases (then: make eval SPLIT=reviewed)
	$(PY) scripts/export_corrections.py

serve:           ## review UI on http://localhost:8000
	$(PY) -m uvicorn service.app:app --reload --port 8000

synth:           ## CDK synth (no AWS account needed)
	cd infra && npx --yes aws-cdk@2 synth --quiet --app "$(abspath $(PY)) app.py"

LIVE_BACKEND = $(if $(filter replay,$(BACKEND)),anthropic,$(BACKEND))
SPLITS ?= dev,test
LIMIT_ARG = $(if $(LIMIT),--limit $(LIMIT),)
CHEAP_MODELS ?= baseline=claude-haiku-5-5,final=claude-sonnet-5-5

eval-smoke:      ## real model, 5 test submissions on Haiku, nothing recorded: checks key + setup for cents
	SUBMITIQ_MODEL=claude-haiku-5-5 $(PY) scripts/run_all_evals.py --backend $(LIVE_BACKEND) --pipelines final --splits test --limit 5 --tag smoke

eval-live-cheap: ## real model, test split only: baseline on Haiku, final on Sonnet (~160 calls, a few USD)
	SUBMITIQ_RECORD=1 $(PY) scripts/run_all_evals.py --backend $(LIVE_BACKEND) --pipelines baseline,final --splits test --models $(CHEAP_MODELS) $(LIMIT_ARG)

eval-live:       ## real model: baseline + final on dev and test, recording replay fixtures (~480 calls)
	SUBMITIQ_RECORD=1 $(PY) scripts/run_all_evals.py --backend $(LIVE_BACKEND) --pipelines baseline,final --splits $(SPLITS) $(LIMIT_ARG)

eval-live-all:   ## real model: every variant (shared calls are reused from the recordings)
	SUBMITIQ_RECORD=1 $(PY) scripts/run_all_evals.py --backend $(LIVE_BACKEND)

# ------------------------------------------------------------------ LangGraph agent + order-service
PROD_MODEL ?= claude-sonnet-5-5
AGENT_MODEL ?= claude-haiku-5-5

parity:          ## fixed pipeline vs LangGraph agent (policy planner) on all 120: must be identical
	$(PY) scripts/parity_check.py --split all

eval-agent:      ## LangGraph agent on all 120, replay backend (offline)
	$(PY) -m evals.run --pipeline langgraph --split all --backend replay --tag agent

eval-agent-dev-haiku: ## development run: agent on dev with Haiku everywhere, nothing recorded (LIMIT=n to cap)
	SUBMITIQ_MODEL=$(AGENT_MODEL) SUBMITIQ_AGENT_MODEL=$(AGENT_MODEL) $(PY) -m evals.run --pipeline langgraph \
		--split dev --backend anthropic --tag dev_haiku $(LIMIT_ARG)

# The production run, once: agent on all 120 (extraction on PROD_MODEL, planner on AGENT_MODEL), recorded.
# Then the fixed pipeline on the same 120: it reuses every recorded answer and pays only for calls the agent skipped.
eval-agent-live:
	SUBMITIQ_RECORD=1 SUBMITIQ_MODEL=$(PROD_MODEL) SUBMITIQ_AGENT_MODEL=$(AGENT_MODEL) $(PY) -m evals.run \
		--pipeline langgraph --split all --backend anthropic --tag prod
	SUBMITIQ_RECORD=1 SUBMITIQ_MODEL=$(PROD_MODEL) $(PY) -m evals.run --pipeline final --split all \
		--backend anthropic --tag prod

ORDER_URL ?= http://localhost:8081
integration-eval: ## 20 cases into a running order-service (empty DB, FAULT_INJECTION_ENABLED=true); deterministic writer
	$(PY) -m evals.integration --writer deterministic --url $(ORDER_URL)

integration-eval-llm: ## same, but the model writes through the typed tools (AGENT_MODEL), recorded
	SUBMITIQ_RECORD=1 SUBMITIQ_AGENT_MODEL=$(AGENT_MODEL) $(PY) -m evals.integration --writer llm \
		--backend $(LIVE_BACKEND) --url $(ORDER_URL)

order-service:   ## run order-service locally on :8081 (H2 in memory, fault injection on)
	cd order-service && FAULT_INJECTION_ENABLED=true mvn -q spring-boot:run

up:              ## order-service + PostgreSQL + agent API (:8000)
	docker compose up --build -d

up-tracing:      ## ... plus self-hosted Langfuse on :3000 (login admin@submitiq.local / submitiq-local)
	LANGFUSE_PUBLIC_KEY=pk-lf-submitiq-local LANGFUSE_SECRET_KEY=sk-lf-submitiq-local \
		docker compose --profile tracing up --build -d

down:
	docker compose --profile tracing down

agent-results:   ## regenerate the RESULTS.md agent section from evals/results/
	$(PY) scripts/agent_results.py

clean:
	rm -rf .cache evals/results/scratch infra/cdk.out
