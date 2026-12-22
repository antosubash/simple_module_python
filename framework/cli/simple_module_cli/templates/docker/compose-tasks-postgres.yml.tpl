
  redis:
    image: redis:7-alpine
    ports:
      - "127.0.0.1:6379:6379"
    volumes:
      - redisdata:/data
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
      timeout: 3s
      retries: 10

  # Invalidation channels use the shared database installation id (no env setup).
  # Legacy global fan-out remains until 0.1.0 for rolling upgrades.
  # worker/beat reuse the app image — same code, different command.
  worker:
    build:
      context: .
      dockerfile: docker/host.Dockerfile
    env_file:
      - path: .env
        required: false
    environment:
      SM_ENVIRONMENT: production
      SM_DATABASE_URL: "postgresql+asyncpg://postgres:${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in .env}@postgres:5432/{{PG_DB}}"
      SM_REDIS_URL: redis://redis:6379/0
    working_dir: /app
    volumes:
      - appdata:/app/data
    depends_on:
      redis:
        condition: service_healthy
      postgres:
        condition: service_healthy
    # The image's HEALTHCHECK curls the web port; a worker serves no HTTP.
    healthcheck:
      test: ["CMD-SHELL", "celery -A scripts.run_worker:celery inspect ping -d celery@$$HOSTNAME"]
      interval: 30s
      timeout: 10s
      start_period: 30s
      retries: 3
    command:
      - "celery"
      - "-A"
      - "scripts.run_worker:celery"
      - "worker"
      - "-l"
      - "info"
      - "--concurrency=4"

  beat:
    build:
      context: .
      dockerfile: docker/host.Dockerfile
    env_file:
      - path: .env
        required: false
    environment:
      SM_ENVIRONMENT: production
      SM_DATABASE_URL: "postgresql+asyncpg://postgres:${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in .env}@postgres:5432/{{PG_DB}}"
      SM_REDIS_URL: redis://redis:6379/0
    working_dir: /app
    volumes:
      - appdata:/app/data
    depends_on:
      redis:
        condition: service_healthy
      worker:
        condition: service_started
    # Beat answers no ping and serves no HTTP: skip the image's web HEALTHCHECK.
    healthcheck:
      disable: true
    command:
      - "celery"
      - "-A"
      - "scripts.run_worker:celery"
      - "beat"
      - "-l"
      - "info"
