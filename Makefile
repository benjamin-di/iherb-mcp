.PHONY: bootstrap check lock

TEST_ARGS ?=
bootstrap:
	uv sync --locked

check:
	uv sync --locked
	.venv/bin/ruff check src tests
	.venv/bin/ruff format --check src tests
	.venv/bin/mcp-kit-lint --package-dir src/iherb_mcp --network-module site.py --network-module cli.py --forbid-import iherb_login --forbid-import patchright --allow-import-file cli.py --login-dir src/iherb_login
	uv export --frozen --no-dev --no-emit-project --no-header --quiet -o /tmp/iherb-requirements-runtime.lock
	diff -u requirements-runtime.lock /tmp/iherb-requirements-runtime.lock && rm -f /tmp/iherb-requirements-runtime.lock
	uv export --frozen --no-dev --extra login --no-emit-project --no-header --quiet -o /tmp/iherb-requirements-login.lock
	diff -u requirements-login.lock /tmp/iherb-requirements-login.lock && rm -f /tmp/iherb-requirements-login.lock
	.venv/bin/python -m pytest $(TEST_ARGS)

lock:
	uv lock
	uv export --frozen --no-dev --no-emit-project --no-header --quiet -o requirements-runtime.lock
	uv export --frozen --no-dev --extra login --no-emit-project --no-header --quiet -o requirements-login.lock
