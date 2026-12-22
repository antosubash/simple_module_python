.PHONY: gen gen-api-types install dev dev-api dev-ui build test test-py test-js lint typecheck-js doctor migrate migration gen-pages sync-js-deps kill gen-i18n

# smpy dev owns both processes and picks the Vite port automatically.
# Override with `make dev ARGS="--port 8010 --vite-port 5201"`.
API_PORT ?= 8000

install:
	uv sync
	cd client_app && npm install
	$(MAKE) gen

dev:
	uv run smpy dev $(ARGS)

dev-api:
	@uv run python -c "import sys; from simple_module_cli.commands.dev_cmd import exec_dev_api; sys.exit(exec_dev_api(argv=sys.argv[1:]))" --reload-include '*locales/*.json' --port $(API_PORT)

dev-ui:
	cd client_app && npm run dev

# Prepare every generated frontend artifact before bundling.
build: gen
	cd client_app && npm run build

# Testing
test: test-py test-js

test-py:
	uv run pytest

# --if-present is a no-op until you add a "test" script (e.g. vitest) to package.json.
test-js:
	cd client_app && npm run test --if-present

# Lint + typecheck (Python + JS when node_modules is installed). Mirrors the framework's own quality gate.
lint:
	uv run ruff format --check .
	uv run ruff check .
	uv run ty check
	@if [ -x client_app/node_modules/.bin/tsc ]; then \
		$(MAKE) typecheck-js; \
	else \
		has_tsc="$$(uv run python -c "from pathlib import Path; from simple_module_hosting.frontend._npm_workspaces import has_installed_tsc; print('1' if has_installed_tsc(Path('client_app')) else '0')")" || exit $$?; \
		if [ "$$has_tsc" = "1" ]; then $(MAKE) typecheck-js; fi; \
	fi

typecheck-js:
	@if [ ! -f client_app/modules.manifest.json ] || [ ! -f client_app/modules.generated.ts ]; then uv run smpy gen; fi
	uv run smpy host typecheck --host-dir=client_app

# Module diagnostics: structural checks also run at development boot, not production.
# Doctor additionally checks migration state and table coverage (SM010/SM011).
doctor:
	uv run smpy doctor

gen:
	uv run smpy gen $(ARGS)

gen-api-types:
	uv run smpy openapi gen-types $(ARGS)

gen-pages:
	uv run smpy host gen-pages --host-dir=client_app

sync-js-deps:
	uv run smpy host sync-js-deps --host-client-app=client_app

# Individual generators remain available; normal install/dev/build use smpy gen.
gen-i18n:
	uv run smpy host gen-i18n $(ARGS)

# `upgrade heads` (plural) applies every per-module branch head; `upgrade head`
# (singular) errors once a second module adds its own migration branch label.
migrate:
	uv run alembic upgrade heads

migration:
	@test -n "$(strip $(LABEL))" || (echo 'Usage: make migration LABEL=orders msg="describe the change"' && exit 1)
	@test -n "$(msg)" || (echo 'Usage: make migration LABEL=orders msg="describe the change"' && exit 1)
	uv run smpy migrations new "$(LABEL)" -m "$(msg)"

kill:
	@echo "Stop smpy dev with Ctrl-C (or send SIGTERM to its PID); it cleans up both process groups."
