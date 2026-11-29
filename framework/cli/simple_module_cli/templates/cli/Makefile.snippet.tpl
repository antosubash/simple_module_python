
# --- cli ---
.PHONY: cli-schema ci-cli-schema-fresh

CLI_SCHEMA = cli/{{CLI_PACKAGE}}/openapi.json

cli-schema:
	uv run smpy openapi export --app {{APP_FACTORY}} --out $(CLI_SCHEMA)

ci-cli-schema-fresh:
	@before=$$(sha256sum $(CLI_SCHEMA) 2>/dev/null); \
	uv run smpy openapi export --app {{APP_FACTORY}} --out $(CLI_SCHEMA) || exit 1; \
	after=$$(sha256sum $(CLI_SCHEMA)); \
	if [ "$$before" != "$$after" ]; then \
		echo "$(CLI_SCHEMA) is stale: run 'make cli-schema' and commit the result"; \
		exit 1; \
	fi
