services:
  app:
    build:
      context: .
      dockerfile: docker/host.Dockerfile
    env_file:
      - path: .env
        required: false
    environment:
      # Containers serve the built bundle; development mode would emit
      # asset tags pointing at the (absent) Vite dev server.
      SM_ENVIRONMENT: production
      WEB_CONCURRENCY: "${WEB_CONCURRENCY:-1}"
      # SQLite on the named volume by default, so the container keeps its data
      # across restarts. To use Postgres, set SM_COMPOSE_DATABASE_URL in .env
      # (an async Postgres URL the container can reach). The app container
      # runs `alembic upgrade heads` on start, so it migrates that database
      # itself; the migrations are portable. Not named SM_DATABASE_URL: .env
      # already holds the host's local SQLite path there.
      SM_DATABASE_URL: ${SM_COMPOSE_DATABASE_URL:-sqlite+aiosqlite:////app/data/app.db}
{{APP_EXTRA_ENV}}    ports:
      - "8000:8000"
    volumes:
      # SQLite and filesystem uploads share this persistent volume.
      - appdata:/app/data
