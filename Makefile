.PHONY: check lint format test typecheck integration

check: lint typecheck test

lint:
	uv run ruff check src tests scripts
	uv run ruff format --check src tests scripts

format:
	uv run ruff format src tests scripts
	uv run ruff check --fix src tests scripts

typecheck:
	uv run mypy

test:
	uv run pytest

# Needs Conch binaries: make integration CONCH_BIN_DIR=/path/to/bin
integration:
	CONCH_BIN_DIR=$(CONCH_BIN_DIR) scripts/integration/run.sh
