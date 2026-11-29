name: CLI Schema Check

on:
  push:
    branches: [main]
  pull_request:

jobs:
  cli-schema-fresh:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7

      - name: Install uv
        uses: astral-sh/setup-uv@v9.0.0
        with:
          version: latest

      - name: Set up Python
        run: uv python install 3.12

      - name: Install dependencies
        run: {{UV_SYNC_CMD}}

      - name: Verify bundled CLI schema is up to date
        run: make ci-cli-schema-fresh
