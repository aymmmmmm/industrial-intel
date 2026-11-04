.PHONY: setup infra migrate test check admin-build api worker generation-worker scheduler

setup:
	cd backend && uv sync --frozen
	cd admin && npm ci

infra:
	docker-compose --env-file .env -f deploy/compose.yaml up -d

migrate:
	cd backend && .venv/bin/alembic upgrade head

test:
	cd backend && .venv/bin/pytest -q

check:
	cd backend && .venv/bin/ruff check app tests
	cd admin && npm run typecheck

admin-build:
	cd admin && npm run build

api:
	cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8769

worker:
	cd backend && .venv/bin/celery -A app.worker:celery worker --loglevel=INFO --concurrency=2 -Q celery --hostname=imports@%h

generation-worker:
	cd backend && .venv/bin/celery -A app.worker:celery worker --loglevel=INFO --concurrency=1 -Q generation --hostname=generation@%h

scheduler:
	cd backend && .venv/bin/celery -A app.worker:celery beat --loglevel=INFO --schedule=../data/celerybeat-schedule --pidfile=../data/celerybeat.pid
