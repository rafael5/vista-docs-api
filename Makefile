.PHONY: install test test-lf watch lint format mypy cov check push pull hooks

install:
	uv sync --extra dev
	$(MAKE) hooks

hooks:
	pre-commit install --hook-type pre-commit --hook-type pre-push

test:
	pytest

test-lf:
	pytest --lf

watch:
	ptw -- --tb=short

lint:
	ruff check src/ tests/

format:
	ruff format src/ tests/

mypy:
	mypy src/

cov:
	pytest --cov --cov-report=term-missing

check: lint mypy cov

pull:
	git pull origin main

push: check
	git push origin main
