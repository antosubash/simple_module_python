name: Release CLI

on:
  push:
    tags:
      - "v*"

jobs:
  build-cli-wheel:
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

      - name: Build CLI wheel
        run: uv build cli --wheel --out-dir cli/dist

      - name: Upload CLI wheel
        uses: actions/upload-artifact@v4
        with:
          name: {{CLI_DIST_NAME}}-wheel
          path: cli/dist/*.whl
