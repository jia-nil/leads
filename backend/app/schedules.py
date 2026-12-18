"""Recurring discovery. Plain functions (testable without Redis); worker.py and the API's in-process loop both just call tick()."""
import asyncio, itertools, logging, os
from datetime import date, datetime, timedelta, timezone
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_, select, update
from .auth import ADMIN, READ, WRITE, current_user
from .cache import build_provider
from .db import SessionLocal, get_db
from .models import *
from .notify import notify, notify_admins
from .digests import run_due as run_digests
from .mailer import send_pending
from .jobs import recover_stale_background_jobs
from .pipeline import recover_stale_jobs, run_crawl
from .queries import generate_queries
from .providers import PROVIDERS, credentials_present
from .safety import resume_provider
from .settings_store import get_setting, provider_conf

log = logging.getLogger("scheduler")
FREQ = {"daily": timedelta(days=1), "weekly": timedelta(days=7), "monthly": timedelta(days=30)}
SECONDARY = ("serpapi", "google_cse")   # providers a schedule may use instead of the active one, e.g. to take load off LinkedIn
DAY_ORDER = (0, 2, 4, 1, 3, 5, 6)       # Mon, Wed, Fri, Tue, Thu, Sat, Sun: 5 days/week = Monday to Friday

def linkedin_day_allowed(today: date | None = None) -> bool:
    """LINKEDIN_SESSION_DAYS_PER_WEEK (default 5) limits on how many weekdays schedules may touch the LinkedIn session."""
    n = max(0, min(7, int(os.environ.get("LINKEDIN_SESSION_DAYS_PER_WEEK", 5))))
    return (today or datetime.now(timezone.utc).date()).weekday() in DAY_ORDER[:n]

def effective_provider(s, cfg: dict) -> str: return cfg.get("provider") or get_setting(s, "search_provider")
aware = lambda d: d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)

def claim(sf, sid: int, force=False) -> bool:
    """Atomic lock so several tickers (API workers, ARQ) can never run the same schedule twice. Locks expire after 2h (crash recovery)."""
    t = now()
    with sf() as s:
        cond = [DiscoverySchedule.id == sid, DiscoverySchedule.status == "active", or_(DiscoverySchedule.locked_until.is_(None), DiscoverySchedule.locked_until < t)]
        if not force: cond.append(DiscoverySchedule.next_run_at <= t)
        r = s.execute(update(DiscoverySchedule).where(*cond).values(locked_until=t + timedelta(hours=2))); s.commit()
        return r.rowcount == 1

def due_queries(s, cfg: dict, rerun_after: timedelta, scan_limit=20000) -> list[int]:
    """Queries to run now: never-run first, then pending, retryable failures, and finally completed queries older than the interval."""
    limit, cutoff = cfg["max_queries"], now() - rerun_after
    gen = generate_queries([{"name": u} for u in cfg["universities"]], cfg["countries"], cfg.get("degrees"), cfg.get("fields"), cfg.get("years"))
    new, pending, retry, stale, scanned = [], [], [], [], 0
    while scanned < scan_limit and len(new) < limit:
        chunk = list(itertools.islice(gen, 500))
        if not chunk: break
        scanned += len(chunk); have = {q.text: q for q in s.scalars(select(SearchQuery).where(SearchQuery.text.in_(chunk)))}
        for t in chunk:
            q = have.get(t)
            if q is None: new.append(t)
            elif q.status == "pending": pending.append(q)
            elif q.status == "failed" and q.attempts < 3: retry.append(q)
            elif q.status == "done" and q.last_run and aware(q.last_run) < cutoff: stale.append(q)
    created = [SearchQuery(text=t) for t in new[:limit]]; s.add_all(created); s.flush()
    stale.sort(key=lambda q: aware(q.last_run))
    return [q.id for q in [*created, *pending, *retry, *stale]][:limit]

def _budget_alerts(s):
    name = get_setting(s, "search_provider"); lim = provider_conf(s, name)["monthly_limit"]
    if not lim: return
    month = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    used = s.scalar(select(func.count()).select_from(ApiUsageRecord).where(ApiUsageRecord.provider == name, ApiUsageRecord.cache_hit.is_(False), ApiUsageRecord.created_at >= month)) or 0
    for pct in (100, 80):
        if used >= lim * pct / 100:
            notify_admins(s, "budget", f"{name} search budget {'exhausted' if pct == 100 else 'at 80%'}", f"{used} of {lim} searches used this month.", "#/analytics", f"budget{pct}:{name}:{month:%Y-%m}"); break

async def run_schedule(sf, sid: int, provider=None, trigger="schedule") -> int | None:
    job_id, error = None, None
    with sf() as s:
        sch = s.get(DiscoverySchedule, sid); cfg, freq, name, owner, wants = sch.config, sch.frequency, sch.name, sch.owner_id, sch.notify
    try:
        with sf() as s: qids = due_queries(s, cfg, FREQ[freq]); s.commit()
        if qids:
            kw = {"name": cfg["provider"]} if cfg.get("provider") else {}
            provider = provider or build_provider(sf, ttl_days=FREQ[freq].days * 0.9, **kw)   # cache must expire before the next run, or reruns would only replay old results
            job_id = await run_crawl(sf, provider, max_queries=len(qids), query_ids=qids, max_new_profiles=cfg.get("max_new_profiles"), schedule_id=sid, trigger=trigger)
    except Exception as e:
        error = str(e)[:300]; log.exception("schedule %s failed", sid)
    finally:
        with sf() as s:
            sch = s.get(DiscoverySchedule, sid); sch.locked_until, sch.last_run_at = None, now()
            if job_id: sch.last_job_id = job_id
            if sch.status == "active": sch.next_run_at = now() + FREQ[freq]
            job = s.get(CrawlJob, job_id) if job_id else None
            if error or (job and job.status in ("partial", "failed")):
                notify(s, owner, "schedule_problem", f"Discovery “{name}” needs attention", error or f"{job.queries_failed} queries failed ({job.status}).", "#/history")
            elif job and job.new_profiles and wants:
                notify(s, owner, "new_profiles", f"Discovery “{name}” found {job.new_profiles} new profiles", f"{job.updated_profiles} updated, {job.duplicates} duplicates skipped.", "#/profiles")
            _budget_alerts(s); s.commit()
    return job_id

async def tick(sf) -> list[int]:
    """One scheduler pass. Safe to call from several processes."""
    recover_stale_jobs(sf); recover_stale_background_jobs(sf)
    with sf() as s:
        due = s.scalars(select(DiscoverySchedule.id).where(DiscoverySchedule.status == "active", DiscoverySchedule.next_run_at <= now(),
                                                           or_(DiscoverySchedule.locked_until.is_(None), DiscoverySchedule.locked_until < now())).order_by(DiscoverySchedule.next_run_at)).all()
    ran = []
    for sid in due:                       # sequential: respects provider rate limits
        with sf() as s: on_linkedin = effective_provider(s, s.get(DiscoverySchedule, sid).config) == "linkedin_session"
        if on_linkedin and not linkedin_day_allowed(): continue     # stays due; runs on the next allowed day
        if claim(sf, sid): await run_schedule(sf, sid); ran.append(sid)
    return ran

async def scheduler_loop(sf, every=60):
    while True:
        try: await tick(sf); await asyncio.to_thread(run_digests, sf); await send_pending(sf)
        except Exception: log.exception("tick failed")
        await asyncio.sleep(every)

router = APIRouter(prefix="/api")

class ScheduleIn(BaseModel):
    name: str
    countries: list[str] = []
    universities: list[str] = []
    degrees: list[str] = []
    fields: list[str] = []
    years: list[int] = []
    frequency: str = "weekly"
    max_queries: int = 20
    max_new_profiles: int | None = None
    provider: str | None = None       # None = the active provider; "serpapi"/"google_cse" = run this schedule on that secondary provider
    notify: bool = True
    start_at: datetime | None = None

def _cfg(b: ScheduleIn) -> dict:
    clean = lambda xs: list(dict.fromkeys(" ".join(x.split()) for x in xs if x.strip()))
    c = {"countries": clean(b.countries), "universities": clean(b.universities), "degrees": clean(b.degrees), "fields": clean(b.fields), "years": sorted(set(b.years)),
         "max_queries": b.max_queries, "max_new_profiles": b.max_new_profiles}
    if not b.name.strip(): raise HTTPException(422, "Name required")
    if b.frequency not in FREQ: raise HTTPException(422, "frequency must be daily, weekly or monthly")
    if not c["countries"] and not c["universities"]: raise HTTPException(422, "Choose at least one country or university so discovery stays focused")
    if not 1 <= b.max_queries <= 200: raise HTTPException(422, "max_queries must be 1-200")
    if b.max_new_profiles is not None and not 1 <= b.max_new_profiles <= 5000: raise HTTPException(422, "max_new_profiles must be 1-5000")
    if b.provider:
        if b.provider not in SECONDARY: raise HTTPException(422, f"provider must be one of {', '.join(SECONDARY)} (or empty for the active provider)")
        if not credentials_present(b.provider): raise HTTPException(422, f"{b.provider} credentials are not configured ({', '.join(PROVIDERS[b.provider]['env'])})")
        c["provider"] = b.provider
    return c

def _mine(db, sid, user):
    sch = db.get(DiscoverySchedule, sid)
    if not sch or (sch.owner_id != user.id and user.role != "admin"): raise HTTPException(404)
    return sch

def _out(db, sch):
    j = db.get(CrawlJob, sch.last_job_id) if sch.last_job_id else None
    owner = db.get(User, sch.owner_id)
    return {**{k: getattr(sch, k) for k in ("id", "name", "config", "frequency", "status", "next_run_at", "last_run_at", "notify")}, "owner": owner.email if owner else None, "running": bool(sch.locked_until and aware(sch.locked_until) > now()),
            "last_job": j and {"id": j.id, "status": j.status, "new_profiles": j.new_profiles, "queries_failed": j.queries_failed}}

def _register_universities(db, names):
    for n in names:
        if not db.scalar(select(University.id).where(University.name == n)): db.add(University(name=n))   # lets the extractor recognise them in snippets

@router.post("/schedules", dependencies=WRITE)
def create(b: ScheduleIn, db=Depends(get_db), user: User = Depends(current_user)):
    cfg = _cfg(b)
    if db.scalar(select(DiscoverySchedule.id).where(DiscoverySchedule.name == b.name.strip())): raise HTTPException(409, "A schedule with that name exists")
    _register_universities(db, cfg["universities"])
    sch = DiscoverySchedule(name=b.name.strip(), owner_id=user.id, config=cfg, frequency=b.frequency, notify=b.notify, next_run_at=b.start_at or now()); db.add(sch); db.commit()
    return _out(db, sch)

@router.get("/schedules", dependencies=READ)
def list_(db=Depends(get_db)): return [_out(db, s) for s in db.scalars(select(DiscoverySchedule).order_by(DiscoverySchedule.name))]

@router.put("/schedules/{sid}", dependencies=WRITE)
def update_(sid: int, b: ScheduleIn, db=Depends(get_db), user: User = Depends(current_user)):
    sch = _mine(db, sid, user); cfg = _cfg(b)
    if db.scalar(select(DiscoverySchedule.id).where(DiscoverySchedule.name == b.name.strip(), DiscoverySchedule.id != sid)): raise HTTPException(409, "A schedule with that name exists")
    _register_universities(db, cfg["universities"])
    if sch.config.get("halted"): cfg["halted"] = sch.config["halted"]         # editing never clears a safety stop
    sch.name, sch.config, sch.frequency, sch.notify = b.name.strip(), cfg, b.frequency, b.notify
    db.commit(); return _out(db, sch)

@router.post("/schedules/{sid}/pause", dependencies=WRITE)
def pause(sid: int, db=Depends(get_db), user: User = Depends(current_user)):
    sch = _mine(db, sid, user); sch.status = "paused"; db.commit(); return _out(db, sch)

@router.post("/schedules/{sid}/resume", dependencies=WRITE)
def resume(sid: int, db=Depends(get_db), user: User = Depends(current_user)):
    sch = _mine(db, sid, user); halted = sch.config.get("halted")
    if halted:
        if user.role != "admin": raise HTTPException(403, f"A safety stop paused this schedule ({halted}). An admin must resume it.")
        resume_provider(db, halted); db.refresh(sch); return _out(db, sch)
    sch.status, sch.next_run_at = "active", now(); db.commit(); return _out(db, sch)

@router.post("/providers/{name}/resume", dependencies=ADMIN)
def resume_halted_provider(name: str, db=Depends(get_db)):
    """Admin: clears a safety stop and resumes the schedules it paused."""
    if name not in PROVIDERS: raise HTTPException(404)
    return {"provider": name, "resumed_schedules": resume_provider(db, name)}

@router.post("/schedules/{sid}/run", dependencies=WRITE)
async def run_now(sid: int, bg: BackgroundTasks, db=Depends(get_db), user: User = Depends(current_user)):
    sch = _mine(db, sid, user)
    if sch.status != "active": raise HTTPException(409, "Resume the schedule first")
    n = len(due_queries(db, sch.config, FREQ[sch.frequency])); db.commit()
    if not n: return {"started": False, "reason": "No queries are due yet: everything in scope was run recently."}
    if not claim(SessionLocal, sid, force=True): raise HTTPException(409, "A run is already in progress")
    bg.add_task(run_schedule, SessionLocal, sid, None, "manual"); return {"started": True, "queries": n}

@router.get("/schedules/{sid}/runs", dependencies=READ)
def runs(sid: int, db=Depends(get_db)):
    return [{c.name: getattr(j, c.name) for c in CrawlJob.__table__.columns if c.name != "log"} for j in db.scalars(select(CrawlJob).where(CrawlJob.schedule_id == sid).order_by(CrawlJob.id.desc()).limit(20))]

@router.delete("/schedules/{sid}", dependencies=WRITE)
def delete(sid: int, db=Depends(get_db), user: User = Depends(current_user)):
    sch = _mine(db, sid, user)
    for j in db.scalars(select(CrawlJob).where(CrawlJob.schedule_id == sid)): j.schedule_id = None   # history survives
    db.flush()
    db.delete(sch); db.commit(); return {"deleted": sid}
