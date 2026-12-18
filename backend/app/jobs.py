"""Background tasks. The API creates a BackgroundJob row and hands it to the ARQ worker (or, without Redis, runs it in the API process)."""
import asyncio, logging, os
from datetime import timedelta
from sqlalchemy import select, update
from .db import SessionLocal
from .models import BackgroundJob, JobFile, now

log = logging.getLogger("jobs")
def threshold() -> int: return int(os.environ.get("BACKGROUND_THRESHOLD", 5000))   # above this many rows, work moves to the background
def queue_name() -> str: return os.environ.get("ARQ_QUEUE", "arq:queue")

def accepted(payload: dict):
    """HTTP 202 with a JSON body (timestamps encoded properly): the work was queued, not finished."""
    from fastapi.encoders import jsonable_encoder
    from fastapi.responses import JSONResponse
    return JSONResponse(jsonable_encoder(payload), status_code=202)

def job_dict(j: BackgroundJob) -> dict:
    return {"id": j.id, "kind": j.kind, "status": j.status, "done": j.progress_done, "total": j.progress_total, "result": j.result, "error": j.error,
            "created_at": j.created_at, "finished_at": j.finished_at}

def create_job(db, kind: str, user_id: int, params: dict, dedupe_key: str | None = None, total: int = 0):
    """Returns (job, created). A request identical to one still waiting in the queue reuses it instead of piling up duplicates."""
    if dedupe_key:
        existing = db.scalar(select(BackgroundJob).where(BackgroundJob.dedupe_key == dedupe_key, BackgroundJob.status == "queued").order_by(BackgroundJob.id.desc()))
        if existing: return existing, False
    j = BackgroundJob(kind=kind, user_id=user_id, params=params, dedupe_key=dedupe_key, progress_total=total); db.add(j); db.commit(); return j, True

async def _enqueue(job_id: int):
    from arq import create_pool
    from arq.connections import RedisSettings
    pool = await create_pool(RedisSettings.from_dsn(os.environ.get("REDIS_URL", "redis://localhost:6379")), default_queue_name=queue_name())
    try: await pool.enqueue_job("background_job", job_id)
    finally: await pool.close()

def dispatch(job_id: int, bg) -> None:
    """With a worker (SCHEDULER_MODE=arq) the job goes to Redis. If Redis is unreachable, or no worker is configured, the API process runs it."""
    if os.environ.get("SCHEDULER_MODE", "arq") == "arq":
        try: asyncio.run(_enqueue(job_id)); return
        except Exception as e: log.warning("could not queue job %s in Redis (%s); running it in the API process", job_id, type(e).__name__)
    bg.add_task(run_job, job_id)

def _handlers():
    from .exports import make_export
    from .profiles import active_config, rescore_all
    from .routes_jobs import run_matches
    from .models import Vacancy
    def match(s, uid, p, progress):
        v = s.get(Vacancy, p["vacancy_id"])
        if not v: raise ValueError("vacancy no longer exists")
        return run_matches(s, v, progress), None
    def rescore(s, uid, p, progress):
        return {"rescored": rescore_all(s, active_config(s), progress=progress)}, None      # always the config that is active when the job runs
    def export(s, uid, p, progress):
        f = make_export(s, uid, p["kind"], p["fmt"], p["export_params"]); progress(f.rows, f.rows)
        return {"rows": f.rows, "filename": f.filename}, f
    def enrich(s, uid, p, progress):
        from .enrich_service import enrich_profiles
        return enrich_profiles(s, uid, p["ids"], p["lawful_basis"], p.get("force", False), progress=progress)["summary"], None
    return {"match": match, "rescore": rescore, "export": export, "enrich": enrich}

def run_job(job_id: int) -> None:
    with SessionLocal() as s:     # claim atomically: a duplicate delivery or retry finds it already taken
        r = s.execute(update(BackgroundJob).where(BackgroundJob.id == job_id, BackgroundJob.status == "queued").values(status="running", started_at=now(), heartbeat_at=now())); s.commit()
        if r.rowcount != 1: return
        j = s.get(BackgroundJob, job_id); kind, params, uid = j.kind, j.params, j.user_id
    def progress(done: int, total: int):
        with SessionLocal() as s2: s2.execute(update(BackgroundJob).where(BackgroundJob.id == job_id).values(progress_done=done, progress_total=total, heartbeat_at=now())); s2.commit()
    try:
        with SessionLocal() as s: result, f = _handlers()[kind](s, uid, params, progress)
        with SessionLocal() as s:
            if f: s.add(JobFile(job_id=job_id, filename=f.filename, media_type=f.media_type, content=f.content))
            j = s.get(BackgroundJob, job_id); j.status, j.result, j.finished_at = "done", result, now(); j.progress_done = max(j.progress_done, j.progress_total); s.commit()
    except Exception as e:
        log.exception("background job %s (%s) failed", job_id, kind)
        with SessionLocal() as s:     # the message is deliberately generic: details stay in the server log
            j = s.get(BackgroundJob, job_id); j.status, j.finished_at, j.error = "failed", now(), f"This task could not be completed ({type(e).__name__}). An administrator can see details in the server log."; s.commit()

def recover_stale_background_jobs(sf) -> int:
    """Jobs whose worker died, or that nobody picked up, are marked failed so users are never left waiting on them."""
    n = 0
    with sf() as s:
        for j in s.scalars(select(BackgroundJob).where(BackgroundJob.status.in_(("queued", "running")))):
            aware = lambda d: d if d is None or d.tzinfo else d.replace(tzinfo=now().tzinfo)
            if j.status == "running" and aware(j.heartbeat_at) < now() - timedelta(minutes=30): msg = "The worker stopped while running this task. Run it again."
            elif j.status == "queued" and aware(j.created_at) < now() - timedelta(minutes=15): msg = "No worker picked up this task. Check that the worker is running, then run it again."
            else: continue
            j.status, j.error, j.finished_at = "failed", msg, now(); n += 1
        s.commit()
    return n
