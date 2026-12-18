# Throwaway backend for browser tests: fresh SQLite database, mock search provider, one admin.
set -e
cd ../backend
rm -f e2e.db
export DATABASE_URL=sqlite:///./e2e.db ENVIRONMENT=test JWT_SECRET=e2e-secret-e2e-secret-e2e-secret-1234 SEARCH_PROVIDER=mock SCHEDULER_MODE=off RATE_LIMIT_SECONDS=0 LOG_LEVEL=WARNING SMTP_HOST=127.0.0.1 SMTP_PORT=8025 SMTP_TLS=none SMTP_FROM=finder@e2e.test APP_URL=http://127.0.0.1:4173 BACKGROUND_THRESHOLD=3 PDL_API_KEY=e2e-key PDL_BASE_URL=http://127.0.0.1:8026
alembic upgrade head > /dev/null
ADMIN_PASSWORD=e2e-admin-pass-1 python -m app.cli create-admin admin@e2e.test > /dev/null
exec python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
