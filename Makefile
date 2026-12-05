PYTHON ?= python3
ARGS ?=

.PHONY: run test benchmark submission

run:
	@PYTHONPATH=src $(PYTHON) -m portfolio run --dashboard portfolio-dashboard.html $(ARGS)

test:
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

benchmark:
	@PYTHONPATH=src $(PYTHON) -m portfolio.benchmark $(ARGS)

submission:
	@sha=$$(git rev-parse --verify HEAD) && report=$$(git show "$$sha:SUBMISSION.md") && \
		printf '%s\n' "$$report" | sed "s/<resolved from HEAD>/$$sha/"

.PHONY: dashboard
dashboard: run
