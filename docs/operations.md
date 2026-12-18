# Operations

## Deploying
`docker compose up -d --build`. A one-shot `migrate` service applies Alembic migrations before the API and worker start; `web` waits for the API's `/api/ready` check. Put TLS in front (load balancer or a certbot-managed server block) and add `Strict-Transport-Security` there. Exposed ports: only `web` (`HTTP_PORT`, default 8080).

**First admin:** `docker compose run --rm api python -m app.cli create-admin you@example.com`.

## Upgrading
Pull, rebuild, `docker compose up -d --build`. Migrations run automatically (latest: `0011` adds `tasks`); all of them were run from empty on PostgreSQL and checked for drift against the models. Take a database backup first.

## Backups
The `backup` service (in `docker-compose.yml`) runs automatically:
- **Daily** after `BACKUP_HOUR` (UTC): `pg_dump` into the `backups` volume, optional encryption (`BACKUP_PASSPHRASE`), a read-back check that the file is valid (a bad backup is discarded and reported), a manifest of row counts, an optional off-site copy (`BACKUP_UPLOAD_COMMAND`), and pruning (older than `BACKUP_KEEP_DAYS`, always keeping the newest three).
- **Weekly** (`RESTORE_TEST_DAY`): the newest backup is restored into a scratch database and compared with its manifest (schema version and per-table row counts). The result is what proves the backups work.
- **Alerts:** Administration > Overview shows backup health, and admins are notified (and emailed) if a backup fails, the newest is over 36 hours old, a restore test fails, or none has passed in 10 days.

**Keep a copy off this machine**: the volume lives next to the database it protects. Use `BACKUP_UPLOAD_COMMAND` or sync the volume with your own tooling. If you set `BACKUP_PASSPHRASE`, store it separately: backups cannot be restored without it.

**Restoring.** To a new database (nothing is overwritten): `docker compose run --rm backup /scripts/restore.sh /backups/<file>` creates `<db>_restored`. To replace the live database: stop `api` and `worker`, run `docker compose run --rm -e RESTORE_CONFIRM=yes backup /scripts/restore.sh /backups/<file> <db name>`, then start them again. Redis holds only queue state and is safe to lose. Backups contain personal data: restrict access to the volume, and remember deleted profiles persist in older backups until they age out.

## Monitoring
- `/api/health` (liveness) and `/api/ready` (database check) for probes.
- JSON logs on stdout with a `request_id` (also returned as `X-Request-ID`); unhandled errors return a generic 500 with that ID and log the traceback server-side.
- Optional Sentry: `pip install sentry-sdk`, set `SENTRY_DSN` (PII sending is disabled).
- In the app: Administration → Overview (jobs needing attention, expiring data, pending deletions, budget use) and Analytics → API usage.

## Performance (20,000 profiles, PostgreSQL, one machine)
List/search/filters 16–40 ms; stats 40 ms; analytics 64 ms; match 20,000 candidates 1.5 s; rescore 20,000 profiles 1.9 s; export 20,000 rows 1.6 s (2.6 s for job matches). Reproduce with `backend/scripts/benchmark.py`. Matching, rescoring and exports run inline up to `BACKGROUND_THRESHOLD` rows (default 5,000) and as background tasks above it (see below).

## Background tasks
Above `BACKGROUND_THRESHOLD` rows, matching, rescoring after a scoring change, and exports return HTTP 202 and run in the ARQ worker, so requests stay fast and survive proxy timeouts. Progress and finished downloads appear in the **Background tasks** panel (sidebar). Add `?background=true` to force it. Without Redis or a worker the API process runs the task itself. A task nobody picks up for 15 minutes, or whose worker died for 30, is marked failed instead of hanging. Finished export files are deleted after `JOB_FILE_HOURS` (default 24) by the daily sweep, because they contain personal data. While a rescore runs, scores are briefly a mix of old and new settings.

## Email
Set `SMTP_HOST` (and `SMTP_PORT`, `SMTP_TLS`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `APP_URL`) to email notifications. Messages go into a database outbox and the worker delivers them every minute; failures retry after 2, 4, 8 and 16 minutes, then show as failed in Administration > Overview. Emails carry titles and counts, never candidate names (deletion requests send only a title). Users can switch email off in Settings > My preferences, and **Send a test email** checks your configuration.

## Hot-list routing
After every crawl (and with `python -m app.cli route-hot`), profiles with a score of at least `HOT_LIST_THRESHOLD` (default 75) that a person has **verified**, that have not opted out and whose consent is not withdrawn are added to the list named `HOT_LIST_NAME` (created on first use, owned by the first admin) and assigned round-robin to active recruiters (active admins if there are none). A manual assignment is never overwritten, a profile is routed once (removing someone from the list is respected), and each decision is written to the profile history (`auto_routed`, `assigned_to`). Nothing is sent to anyone.

## Tasks and digests
Recruiters create follow-ups under **Tasks** (not possible for opted-out candidates; deleted with the profile). At 08:00 (`TASK_DIGEST_HOUR`, `DIGEST_TIMEZONE`) each user with tasks due today or overdue gets one notification/email with counts only. The leads digest goes to `LEADS_DIGEST_EMAILS` daily at 18:00 (`LEADS_DIGEST_HOUR`) and weekly on Mondays: new leads, hot leads, verified, high relevance, vendor-enriched, pipeline funnel and discovery success, no names. Both are claimed with a unique database row, so several workers never send twice, and a late tick still sends that day's digest once. They need `SMTP_HOST`; the worker runs them every minute (or the in-process scheduler).

## Safety stops
See docs/providers.md: a throttle/checkpoint/rejected-session event halts the provider, pauses its schedules and emails admins; resume from Administration/Schedules as an admin.

## Two-factor and locked-out users
Users manage two-factor in Settings > Security. Admins can reset another user's two-factor in Administration > Users. If the only admin is locked out, run on the server: `python -m app.cli reset-mfa you@example.com`. Set `MFA_ENCRYPTION_KEY` once in production so rotating `JWT_SECRET` never disables two-factor. Password reset emails need `SMTP_HOST` and `APP_URL`; without them admins reset passwords from Administration > Users.

## Known limits
- Search snippets are thin: expect names, headlines and sometimes a university or country. Richer fields need consented imports or a licensed vendor (none bundled).
- The Brave adapter is not implemented; single workspace (no multi-tenancy); two-factor supports authenticator apps only (no SMS or hardware keys).
- The five-failure sign-in lockout also lets someone deliberately lock another user out for 15 minutes; add rate limiting at the proxy if that matters to you.
- Monthly analytics buckets use the database timezone (UTC in the provided compose file).
- There are no automated browser tests; the frontend is type-checked and built, but screens were not visually reviewed.
- The backup scripts were tested against real PostgreSQL 16 with `pg_dump`/`pg_restore`, but the `backup` image (Alpine) was not built; the scripts use only POSIX shell features.
- The Docker images were not built in the environment this was developed in (no Docker daemon). The same stack was run by hand instead: PostgreSQL, Redis, two API workers, the ARQ worker and nginx with the shipped config.
