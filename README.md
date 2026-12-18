# Global Student Finder

A recruitment platform for discovering, qualifying and managing Indian students and graduates studying abroad. It finds publicly indexed profile URLs through **licensed search APIs**, extracts only what those results state, scores candidates with explainable and configurable rules, and manages them through a lightweight CRM with job matching, exports, scheduled discovery and a compliance toolkit.

**What it deliberately does not do:** open or scrape LinkedIn pages, bypass logins or CAPTCHAs, infer nationality from names or photos, invent missing data, or send messages. Nationality counts toward a score only with explicit evidence on record. See [docs/compliance.md](docs/compliance.md).

## Quick start (Docker)

```bash
cp .env.example .env            # set POSTGRES_PASSWORD and JWT_SECRET (openssl rand -hex 32)
docker compose up -d --build    # postgres, redis, migrations, api, worker, nginx
docker compose run --rm api python -m app.cli create-admin you@example.com
# open http://localhost:8080 and sign in
```
With `SEARCH_PROVIDER=mock` (the default) discovery returns sample data, so you can try everything before buying search credits. To use real search, set the provider's key in `.env` and pick it under **Settings → Administration → Providers** ([docs/providers.md](docs/providers.md)).

**Requirements:** Python 3.10 to 3.13 (tested on all four), Node 20, PostgreSQL 16 and Redis 7 for the full stack. Docker images install the exact versions in `backend/requirements.lock`.

## Local development (no Docker)

```bash
cd backend && pip install -r requirements-dev.txt
alembic upgrade head                                  # SQLite file by default; set DATABASE_URL for PostgreSQL
python -m app.cli create-admin you@example.com        # or, outside production: POST /api/auth/bootstrap once
uvicorn app.main:app --reload                         # API on :8000
cd ../frontend && npm install && npm run dev          # UI on :5173, proxies /api to :8000
python -m app.cli check-provider                      # optional: sends ONE real search with your configured provider and reports the result
# scheduled discovery: SCHEDULER_MODE=inprocess (no Redis) or run `arq app.worker.WorkerSettings` with Redis
```

## Configuration

All settings are environment variables; [.env.example](.env.example) documents every one. Important ones:

| Variable | Purpose |
|---|---|
| `JWT_SECRET` | Signing secret. The API refuses to start in production with a missing, short or placeholder value. |
| `DATABASE_URL`, `REDIS_URL` | PostgreSQL (recommended) and Redis (worker/scheduler). |
| `SEARCH_PROVIDER` and provider keys | Initial provider; keys stay in the environment, never in the database. |
| `*_MONTHLY_LIMIT`, `*_COST_PER_SEARCH` | Spend guard and reporting; also editable by admins in the app. |
| `SCHEDULER_MODE` | `arq` (worker container), `inprocess` (single instance) or `off`. |
| `RETENTION_DAYS`, `CACHE_TTL_DAYS` | Defaults for data retention and search-result caching. |
| `LOG_FORMAT`, `LOG_LEVEL`, `SENTRY_DSN` | Structured JSON logs and optional error monitoring. |

## Testing

```bash
cd backend && python -m pytest -q                    # ~100 backend tests on a throwaway SQLite file (8 more need PostgreSQL)
# the full suite on PostgreSQL, with the schema built by the migrations (also runs the backup scripts and the Redis/ARQ test):
createdb leads_test && DATABASE_URL=postgresql+psycopg://.../leads_test alembic upgrade head
TEST_DATABASE_URL=postgresql+psycopg://.../leads_test SKIP_CREATE_ALL=1 python -m pytest -q
BENCH_DATABASE_URL=postgresql+psycopg://.../empty_db python scripts/benchmark.py 20000   # timings at scale
cd ../frontend && npm run build                       # type-checks and builds
npx playwright install chromium && npm run e2e        # 26 browser tests, incl. accessibility scans, against a throwaway backend
```
Tests never read your `DATABASE_URL`; they use `TEST_DATABASE_URL` only. The browser tests start their own servers (backend on a fresh SQLite file, mock search provider, a local SMTP sink and a simulated data vendor). `tests/test_z_e2e.py` runs the whole product as one scenario through the API.

**Continuous integration.** `.github/workflows/ci.yml` runs the backend suite on Python 3.10 to 3.13, runs it on PostgreSQL with Redis and a migration round trip, builds the frontend on Node 20, runs the browser tests, and builds and starts the whole Docker stack with a sign-in and discovery smoke test. Windows users: the commands above are bash; in PowerShell set variables with `$env:NAME="value"`.

## Documentation

- [docs/architecture.md](docs/architecture.md): components, data model, request and job flows.
- [docs/providers.md](docs/providers.md): search providers, enrichment sources, adding a provider.
- [docs/compliance.md](docs/compliance.md): privacy design, roles and permissions, retention, deletion.
- [docs/accessibility.md](docs/accessibility.md): what was tested for accessibility, what was not.
- [docs/operations.md](docs/operations.md): deployment, upgrades, backups, monitoring, performance, known limits.
