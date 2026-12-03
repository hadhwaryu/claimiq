PYTHON ?= python3.12
PY := .venv/bin/python
.DEFAULT_GOAL := doctor
.PHONY: bootstrap seed doctor start stop reset test eval eval-live demo docs
bootstrap:
	$(PYTHON) -m venv .venv
	$(PY) -m pip install -c constraints.txt -e '.[test]'
	test -f .env || cp .env.example .env
	$(MAKE) seed
seed:
	$(PY) -m scripts.manage seed
doctor:
	$(PY) -m scripts.manage doctor
start:
	$(PY) -m scripts.manage start
stop:
	$(PY) -m scripts.manage stop
reset:
	$(PY) -m scripts.manage reset
test:
	$(PY) -m pytest
eval:
	$(PY) -m evaluations.run
eval-live:
	$(PY) -m evaluations.run --live --limit 2
demo: start
docs:
	$(PY) -m scripts.build_pdf
