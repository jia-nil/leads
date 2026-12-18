"""ARQ worker: `arq app.worker.WorkerSettings`. Needs Redis (REDIS_URL). The logic lives in schedules.py / compliance.py."""
import os
from arq import cron
from arq.connections import RedisSettings
from .backups import check_backups
from .compliance import retention_sweep
from .db import SessionLocal
import asyncio
from .jobs import queue_name, run_job
from .mailer import send_pending
from .schedules import tick
from .digests import run_due as run_digests

async def scheduler_tick(ctx): return await tick(SessionLocal)

async def background_job(ctx, job_id: int): return await asyncio.to_thread(run_job, job_id)   # keeps the worker responsive during long jobs

async def email_job(ctx): return await send_pending(SessionLocal)

async def digest_job(ctx): return await asyncio.to_thread(run_digests, SessionLocal)

async def backup_check_job(ctx):
    with SessionLocal() as s:
        state = check_backups(s); s.commit(); return state

async def retention_job(ctx):
    with SessionLocal() as s: return retention_sweep(s, dry_run=False)

class WorkerSettings:
    functions = [scheduler_tick, email_job, digest_job, retention_job, background_job, backup_check_job]
    queue_name = queue_name()
    job_timeout = 1800
    cron_jobs = [cron(scheduler_tick, minute=set(range(60)), run_at_startup=True, unique=True, timeout=3600),
                 cron(email_job, minute=set(range(60)), unique=True, timeout=300),
                 cron(digest_job, minute=set(range(60)), unique=True, timeout=120),
                 cron(backup_check_job, hour={6}, minute={20}, unique=True),
                 cron(retention_job, hour={3}, minute={15}, unique=True)]
    redis_settings = RedisSettings.from_dsn(os.environ.get("REDIS_URL", "redis://localhost:6379"))
    max_jobs = 2
