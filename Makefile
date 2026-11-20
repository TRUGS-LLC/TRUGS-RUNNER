# The one command CI runs, so a green terminal here means a green gate there.
# ruff is invoked through the interpreter so the version pinned in
# pyproject's dev extra is used, not whichever one happens to be on PATH.
PYTHON ?= python3
GRAPH := examples/letter-classification/letter-classification.trug.json
DEVELOPMENT_ORCHESTRATION := examples/development-orchestration
DEVELOPMENT_GRAPHS := $(sort $(wildcard $(DEVELOPMENT_ORCHESTRATION)/*.trug.json))
DEVELOPMENT_LADDER := examples/development-ladder
LADDER_GRAPHS := $(DEVELOPMENT_LADDER)/ladder.trug.json
FAQ_ANSWER := examples/faq-answer
FAQ_GRAPHS := $(FAQ_ANSWER)/faq-answer.trug.json $(FAQ_ANSWER)/faq.trug.json
PATTERN_GRAPHS := patterns/approve-and-record/rail.trug.json patterns/router/rail.trug.json patterns/bounded-tool-loop/rail.trug.json patterns/evaluator-optimizer/rail.trug.json
export PYTHONPATH := $(abspath src)

.PHONY: check format lint test graph compliance run command-check

check: format lint test graph compliance

format:
	$(PYTHON) -m ruff format --extend-exclude examples/development-ladder/fixtures --check src tests $(DEVELOPMENT_ORCHESTRATION) $(FAQ_ANSWER) $(DEVELOPMENT_LADDER)

lint:
	$(PYTHON) -m ruff check --extend-exclude examples/development-ladder/fixtures src tests examples

test:
	$(PYTHON) -m pytest -q tests/

graph:
	trug validate $(GRAPH)
	@for graph in $(DEVELOPMENT_GRAPHS) $(FAQ_GRAPHS) $(LADDER_GRAPHS) $(PATTERN_GRAPHS); do trug validate "$$graph" || exit $$?; done

# Gates against .github/compliance-baseline.json: at or better passes, worse fails.
compliance:
	trug compliance .

# Authoring and maintenance use the same v2 parser as start/continue.
command-check:
	$(PYTHON) -m executable_trug --help

run:
	$(PYTHON) examples/letter-classification/driver.py --worker-command "$(PYTHON) $(abspath examples/letter-classification/workers/deterministic_worker.py)" \
	  --run-dir $(or $(RUN_DIR),/tmp/executable-trug-run) --word $(or $(WORD),Strawberry)

# Preparation fetches pinned prerequisites; build and tests run without network.
CONTAINER_PYTHON ?= 3.11
.PHONY: container-prepare container-build container-check
container-prepare:
	scripts/test-container prepare --python $(CONTAINER_PYTHON)
container-build:
	scripts/test-container build --python $(CONTAINER_PYTHON)
container-check:
	scripts/test-container run --python $(CONTAINER_PYTHON) -- make check
