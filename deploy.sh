#!/usr/bin/env bash
# Deploys TaskFlow to a single Docker-capable host (any VM: a DigitalOcean
# droplet, an EC2 instance, a Fly.io VM, etc.) using the same
# docker-compose.yml already used for local development -- see README
# "Deployment" for why this is the chosen path and what it does NOT cover
# (TLS termination, backups, secret management beyond a local .env file).
#
# Prerequisites on the target host: Docker + the Docker Compose plugin
# installed, this repository checked out, and a `.env` file populated with
# real production values (copy .env.example and fill it in -- this script
# deliberately does not create one for you, so you can't accidentally
# deploy with placeholder secrets).
#
# Every command below has been run manually and verified during
# development; this script itself has not been executed against a real
# external host in this environment (none was available) -- see README.
set -euo pipefail

if [ ! -f .env ]; then
  echo "No .env found. Copy .env.example to .env and fill in real production" >&2
  echo "values (JWT_SECRET_KEY, database/Redis credentials) before deploying." >&2
  exit 1
fi

# docker compose reads .env itself for variable substitution inside
# docker-compose.yml, but that doesn't export those variables into *this*
# script's own shell -- load them explicitly so e.g. $API_HOST_PORT below
# reflects whatever's actually in .env, not silently falling back to the
# default every time.
set -a
# shellcheck disable=SC1091
source .env
set +a

echo "==> Building and starting all services (api, celery-worker, celery-beat, postgres, redis)"
# api/celery-worker/celery-beat each declare depends_on: postgres/redis with
# condition: service_healthy, so this already blocks until Postgres and
# Redis pass their healthchecks before starting anything that needs them --
# no separate wait loop needed here.
docker compose up -d --build

echo "==> Running database migrations"
docker compose exec -T api alembic upgrade head

echo "==> Verifying the API is up"
for _ in $(seq 1 15); do
  if curl -fsS "http://localhost:${API_HOST_PORT:-8000}/health" >/dev/null 2>&1; then
    echo "API is healthy."
    curl -s "http://localhost:${API_HOST_PORT:-8000}/health"
    echo
    exit 0
  fi
  sleep 2
done

echo "API did not become healthy in time -- check 'docker compose logs api'." >&2
exit 1
