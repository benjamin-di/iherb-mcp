.PHONY: bootstrap check lock

TEST_ARGS ?=
bootstrap:
	uv sync --locked

check:
	uv sync --locked
	.venv/bin/ruff check src tests
	.venv/bin/ruff format --check src tests
	uv export --frozen --no-dev --no-emit-project --no-header --quiet -o /tmp/iherb-requirements-runtime.lock
	diff -u requirements-runtime.lock /tmp/iherb-requirements-runtime.lock && rm -f /tmp/iherb-requirements-runtime.lock
	.venv/bin/python -m pytest $(TEST_ARGS)

lock:
	uv lock
	uv export --frozen --no-dev --no-emit-project --no-header --quiet -o requirements-runtime.lock
