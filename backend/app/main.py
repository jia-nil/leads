import asyncio, csv, io, os
from datetime import datetime
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from openpyxl import Workbook
from .db import SessionLocal, engine, get_db
from .models import *
from .search import FilterSpec as Filters, SORTS, filtered, row
from .routes_search import router as search_router
from .routes_crm import router as crm_router, crm_extras
from .analytics import router as analytics_router
from .routes_jobs import router as jobs_router
from .exports import router as exports_router
from .schedules import router as schedules_router, scheduler_loop
from .routes_admin import router as admin_router
from .routes_security import router as security_router
from .routes_background import router as background_router
from .routes_enrich import router as enrich_router
from .routes_tasks import router as tasks_router
from .compliance import delete_profile_completely
from .observability import install, setup_logging
from .security import assert_production_ready
from .auth import current_user
from .profiles import rescore_all
from .pipeline import recover_stale_jobs, run_crawl
from .cache import build_provider
from .auth import router as auth_router, READ, WRITE, ADMIN

app = FastAPI(title="Indian Student Lead Finder")
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()], allow_methods=["*"], allow_headers=["*"])
setup_logging(); install(app, SessionLocal)
app.include_router(auth_router)
app.include_router(search_router)
app.include_router(crm_router)
app.include_router(analytics_router)
app.include_router(jobs_router)
app.include_router(exports_router)
app.include_router(schedules_router)
app.include_router(admin_router)
app.include_router(security_router)
app.include_router(background_router)
app.include_router(enrich_router)
app.include_router(tasks_router)

@app.get("/api/profiles", dependencies=READ)
def list_profiles(f: Filters = Depends(), page: int = 1, size: int = Query(25, le=200), sort: str = "score", order: str = "desc",
                  track: bool = False, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if sort not in SORTS or order not in ("asc", "desc"): raise HTTPException(422, f"sort must be one of {sorted(SORTS)} and order asc or desc")
    st = filtered(f, sort, order)
    total = db.scalar(select(func.count()).select_from(st.order_by(None).subquery()))
    if track and page == 1 and f.active():
        last = db.scalar(select(SearchHistory).where(SearchHistory.user_id == user.id).order_by(SearchHistory.id.desc()).limit(1))
        if not last or last.filters != f.active():       # consecutive identical searches are not repeated
            db.add(SearchHistory(user_id=user.id, filters=f.active(), total=total)); db.commit()
    return {"total": total, "items": [row(p) for p in db.scalars(st.offset((page - 1) * size).limit(size))]}

@app.get("/api/search-history", dependencies=READ)
def search_history(db: Session = Depends(get_db), user: User = Depends(current_user)):
    return [{"id": h.id, "filters": h.filters, "total": h.total, "at": h.created_at}
            for h in db.scalars(select(SearchHistory).where(SearchHistory.user_id == user.id).order_by(SearchHistory.id.desc()).limit(30))]

@app.get("/api/profiles/{pid}", dependencies=READ)
def detail(pid: int, db: Session = Depends(get_db)):
    p = db.get(Profile, pid)
    if not p: raise HTTPException(404)
    q = lambda m: [{c.name: getattr(x, c.name) for c in m.__table__.columns} for x in db.scalars(select(m).where(m.profile_id == pid))]
    return {**row(p), "sources": q(ProfileSource), "verifications": q(VerificationRecord), "history": q(ProfileHistory), **crm_extras(db, p)}

STATUSES = ("needs_verification", "verified", "rejected", "archived")

class Verify(BaseModel):
    status: str
    evidence: str
    source_url: str | None = None   # required to mark verified
    verified_by: str | None = None
    fields: list[str] = []          # fields this evidence confirms (e.g. nationality_status)

@app.post("/api/profiles/{pid}/verify", dependencies=WRITE)
def verify(pid: int, body: Verify, db: Session = Depends(get_db)):
    from .profiles import confirm_field
    p = db.get(Profile, pid)
    if not p: raise HTTPException(404)
    if body.status not in STATUSES or not body.evidence.strip(): raise HTTPException(422, f"status must be one of {STATUSES} and evidence is required")
    if (body.status == "verified" or body.fields) and not (body.source_url or "").strip(): raise HTTPException(422, "A source URL is required to verify")
    try:
        for f in body.fields: confirm_field(db, p, f, body.source_url)
    except ValueError as e: raise HTTPException(422, str(e))
    for f in body.fields or [None]:
        db.add(VerificationRecord(profile_id=pid, status=body.status, evidence=body.evidence, source_url=body.source_url, field=f, verified_by=body.verified_by))
    p.verification_status = body.status
    db.commit(); return row(p)

class ImportReq(BaseModel):
    consent_reference: str
    rows: list[dict]

@app.post("/api/enrichment/import", dependencies=WRITE)
def enrichment_import(req: ImportReq, db: Session = Depends(get_db)):
    from .enrichment import import_consented
    if not req.consent_reference.strip() or not req.rows or len(req.rows) > 5000: raise HTTPException(422, "consent_reference and 1-5000 rows required")
    return import_consented(db, req.rows, req.consent_reference.strip())

@app.get("/api/jobs/{jid}/results", dependencies=READ)
def job_results(jid: int, db: Session = Depends(get_db)):
    return [{c.name: getattr(r, c.name) for c in CrawlJobResult.__table__.columns} for r in db.scalars(select(CrawlJobResult).where(CrawlJobResult.job_id == jid))]

@app.post("/api/jobs/{jid}/resume", dependencies=WRITE)
async def resume(jid: int, bg: BackgroundTasks, db: Session = Depends(get_db)):
    j = db.get(CrawlJob, jid)
    if not j: raise HTTPException(404)
    if j.status not in ("interrupted", "partial", "failed"): raise HTTPException(409, f"A {j.status} job cannot be resumed")
    bg.add_task(run_crawl, SessionLocal, build_provider(SessionLocal), 20, jid); return {"resuming": jid}

@app.on_event("startup")
def _prod_check(): assert_production_ready()

@app.on_event("startup")
async def _scheduler():
    if os.environ.get("SCHEDULER_MODE", "arq") == "inprocess": asyncio.create_task(scheduler_loop(SessionLocal))   # single-instance deployments only

@app.on_event("startup")
def _recover():
    recover_stale_jobs(SessionLocal)
    with SessionLocal() as s: rescore_all(s, only_missing=True)   # profiles that predate the explainable scoring

@app.post("/api/suppress", dependencies=ADMIN)
def suppress(url: str, reason: str | None = None, db: Session = Depends(get_db)):
    from .urls import normalize_linkedin_url
    u = normalize_linkedin_url(url)
    if not u: raise HTTPException(422, "not a LinkedIn profile URL")
    p = db.scalar(select(Profile).where(Profile.url == u))
    if p: delete_profile_completely(db, p, suppress=True, reason=reason)
    elif not db.scalar(select(Suppression.id).where(Suppression.url == u)): db.add(Suppression(url=u, reason=reason))
    db.commit(); return {"suppressed": u}

@app.get("/api/stats", dependencies=READ)
def stats(db: Session = Depends(get_db)):
    c = lambda *w: db.scalar(select(func.count()).select_from(Profile).where(*w))
    d = lambda col: db.scalar(select(func.count(func.distinct(col))).where(col.is_not(None)))
    by_country = db.execute(select(Profile.country, func.count()).where(Profile.country.is_not(None)).group_by(Profile.country).order_by(func.count().desc()).limit(10)).all()
    by_cat = db.execute(select(Profile.category, func.count()).group_by(Profile.category)).all()
    return {"total": c(), "verified": c(Profile.verification_status == "verified"), "awaiting": c(Profile.verification_status.in_(("discovered", "needs_verification"))),
            "high": c(Profile.category == "High relevance"), "countries": d(Profile.country), "universities": d(Profile.university),
            "by_country": [{"name": k, "value": v} for k, v in by_country], "by_category": [{"name": k, "value": v} for k, v in by_cat],
            "queries": {k: db.scalar(select(func.count()).select_from(SearchQuery).where(SearchQuery.status == k)) for k in ("pending", "done", "failed")}}

@app.get("/api/filters", dependencies=READ)
def options(db: Session = Depends(get_db)):
    g = lambda col: [x for x in db.scalars(select(col).where(col.is_not(None)).distinct().order_by(col))]
    return {"countries": g(Profile.country), "universities": g(Profile.university), "degrees": g(Profile.degree),
            "fields": g(Profile.field_of_study), "years": g(Profile.graduation_year)}

class CrawlReq(BaseModel):
    max_queries: int = 20

@app.post("/api/crawl", dependencies=WRITE)
async def crawl(req: CrawlReq, bg: BackgroundTasks):
    bg.add_task(run_crawl, SessionLocal, build_provider(SessionLocal), req.max_queries)
    return {"started": True}

@app.get("/api/jobs", dependencies=READ)
def jobs(db: Session = Depends(get_db)):
    return [{c.name: getattr(j, c.name) for c in CrawlJob.__table__.columns} for j in db.scalars(select(CrawlJob).order_by(CrawlJob.id.desc()).limit(20))]
