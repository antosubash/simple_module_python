services:
  postgres:
    image: postgres:16
    environment:
      POSTGRES_DB: "{{PG_DB}}"
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: "${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in .env}"
    ports:
      # Loopback only: reachable as a local dev database, never from the
      # network. The app reaches it over the compose network (GH #444).
      - "127.0.0.1:5432:5432"
    volumes:
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres -d {{PG_DB}}"]
      interval: 5s
      timeout: 5s
      retries: 10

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
      WEB_CONCURRENCY: "${WEB_CONCURRENCY:-2}"
      SM_DATABASE_URL: "postgresql+asyncpg://postgres:${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in .env}@postgres:5432/{{PG_DB}}"
{{APP_EXTRA_ENV}}    ports:
      - "8000:8000"
    volumes:
      - appdata:/app/data
    depends_on:
      postgres:
        condition: service_healthy
