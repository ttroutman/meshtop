PYTHON ?= python3
export PYTHONDONTWRITEBYTECODE = 1
export PYTHONPATH = src

.PHONY: test demo run bundle smoke
test:
	$(PYTHON) -m unittest discover -s tests -v

demo:
	$(PYTHON) -m meshtop --demo

run:
	$(PYTHON) -m meshtop

bundle:
	$(PYTHON) tools/bundle.py

smoke: bundle
	$(PYTHON) tools/smoke.py
	$(PYTHON) tools/terminal_smoke.py
