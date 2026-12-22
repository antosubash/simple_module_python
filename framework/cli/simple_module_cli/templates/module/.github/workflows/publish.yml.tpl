# Publish simple_module_{{PACKAGE_NAME}} to PyPI on tagged releases.
#
# Setup (one-time, in the PyPI project settings → "Publishing"):
#   1. Create the project on https://pypi.org/manage/account/publishing/
#      with: PyPI project name = simple_module_{{PACKAGE_NAME}}
#            Owner             = <your GitHub org/user>
#            Repository name   = <this repo's name>
#            Workflow filename = publish.yml
#            Environment       = pypi   (optional but recommended)
#   2. In GitHub: Settings → Environments → New environment "pypi"
#      with required reviewers if you want a manual approval gate.
#
# After setup, pushing a tag like `v0.1.0` builds the wheel + sdist and
# uploads via OIDC — no API token needs to exist anywhere.

name: Publish

on:
  push:
    tags:
      - "v*"

jobs:
  build:
    runs-on: ubuntu-latest
    permissions:
      contents: read

    steps:
      - uses: actions/checkout@v7

      - name: Install uv
        uses: astral-sh/setup-uv@v9.0.0
        with:
          version: latest

      - name: Set up Python
        run: uv python install 3.12

      - name: Install project + dev deps
        run: uv sync --extra dev

      - name: Run tests
        run: uv run pytest

      - name: Build distribution
        run: uv build

      - uses: actions/upload-artifact@v7
        with:
          name: dist
          path: dist/
          if-no-files-found: error

  # Separate from the build so that dependencies and tests never run with the
  # permission to publish.
  publish:
    needs: build
    runs-on: ubuntu-latest
    environment: pypi
    permissions:
      id-token: write  # required for PyPI trusted publishing

    steps:
      - uses: actions/download-artifact@v8
        with:
          name: dist
          path: dist/

      - name: Publish to PyPI
        uses: pypa/gh-action-pypi-publish@release/v1
