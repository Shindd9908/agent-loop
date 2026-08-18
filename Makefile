PYTHON ?= python
PIP ?= $(PYTHON) -m pip

.PHONY: install-dev test lint typecheck check build clean

install-dev:
	$(PIP) install -e ".[dev]"

test:
	$(PYTHON) -m pytest -q

lint:
	$(PYTHON) -m ruff check src tests

typecheck:
	$(PYTHON) -m mypy src

check: lint typecheck test

build:
	$(PYTHON) -m build

clean:
	$(PYTHON) -c "import shutil; [shutil.rmtree(p, ignore_errors=True) for p in ('build', 'dist')];"
