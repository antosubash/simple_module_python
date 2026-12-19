# {{HOST_NAME}}

A SimpleModule application, scaffolded by `smpy new`.

## Layout

```
{{HOST_NAME}}/
{{CLI_TREE_ENTRY}}├── host/              # FastAPI host application (workspace member)
│   ├── main.py
│   ├── client_app/    # Inertia.js + React + Vite frontend
│   ├── alembic.ini
│   └── migrations/
└── modules/           # Your feature modules (each is a uv + npm workspace member)
    └── hello/         # Sample module — add more with `uv run smpy create-module`.
```

## Quick start

```bash
# Install Python + JS deps (uv workspace + npm workspace)
make install

# `smpy new` wrote .env (gitignored) with generated secrets; adjust it as
# needed. .env.example is the committed template and holds no secrets.

# Apply DB migrations
# (`smpy new` already generated the initial migration for you; if you started
#  from a bare host without one, run `uv run smpy migrations new initial -m "initial schema"` first.)
make migrate

# Run API + UI together
make dev
```

The API listens on http://localhost:8000 and Vite on http://localhost:5050.

## Running in Docker

The scaffold ships `docker/host.Dockerfile`, a `docker-compose.yml`, and a
`.dockerignore`:

```bash
make docker-up     # build the image and run the full stack in containers
make docker-down   # stop it
```

The container builds the frontend, applies migrations on start, and serves
on http://localhost:8000 with `SM_ENVIRONMENT=production`. Set
`SM_PUBLIC_BASE_URL` to your public `https://` origin before deploying to a
real domain (replacing the local `http://localhost:8000` default in `.env`).
The compose
services match the database you scaffolded with: SQLite apps run the app
container alone (DB on a named volume), `--db postgres` apps also get a
`postgres` service you can reuse as a local dev database
(`docker compose up -d postgres`).

Non-reloading Python launches, Docker images and Compose default `WEB_CONCURRENCY` to one
Uvicorn worker on SQLite (avoiding multi-process write contention) and two on
PostgreSQL. Override `WEB_CONCURRENCY` in the process environment as needed.
For PostgreSQL, budget up to 20 web connections per replica at the default
pool settings. Development hot reload uses one worker.

## Adding a module

```bash
# Workspace mode — drops a new module under modules/<name>/, wires it into
# host/pyproject.toml, and syncs Python + JS workspace dependencies
uv run smpy create-module my-feature --dest modules/my-feature

# Generate and apply the new module's migration
uv run smpy migrations new my_feature -m "add my-feature" && make migrate
```

## How the workspace fits together

- **uv workspace** (`pyproject.toml` here): members are `host`{{CLI_WORKSPACE_MEMBER}}and every
  directory under `modules/*`. `make install` (`uv sync --all-packages`)
  installs them all in editable mode in one venv. The root depends on the
  host, so a plain `uv sync` here installs the app too; never run `uv sync`
  inside a module directory, which syncs that module alone.
- **npm workspace** (`package.json` here): `host/client_app` and every
  module's frontend assets share one hoisted `node_modules`. Vite walks
  up from each `.tsx` file and finds React, Inertia, and shared UI
  packages without per-module aliasing.

## Falling back to a flat layout

If you only consume published modules (no in-repo authoring), regenerate
with `smpy new <name> --flat` to skip the `modules/` tree entirely.
