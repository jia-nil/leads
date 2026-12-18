from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from .jobs import accepted, create_job, dispatch, job_dict, threshold
from pydantic import BaseModel
from sqlalchemy import func, select
from .auth import READ, WRITE, current_user
from .db import get_db
from .models import AuditLog, Profile, ProfileHistory, SavedSearch, ScoringConfig, User, now
from .profiles import SCORE_INPUTS, active_config, rescore_all
from .scoring import DEFAULT_CONFIG, explain_score, normalize_config
from .search import SORTS, FilterSpec, filtered, row
from .profiles import SCORED, SCORE_INPUTS

router = APIRouter(prefix="/api")
PIPELINE = ("discovered", "under_review", "shortlisted", "interested", "interviewing", "placed", "rejected", "archived")

def check_sort(sort, order):
    if sort not in SORTS or order not in ("asc", "desc"): raise HTTPException(422, f"sort must be one of {sorted(SORTS)} and order asc or desc")

class SavedIn(BaseModel):
    name: str
    filters: FilterSpec = FilterSpec()
    sort: str = "score"
    order: str = "desc"

def _mine(db, sid, user):
    ss = db.get(SavedSearch, sid)
    if not ss or (ss.owner_id != user.id and user.role != "admin"): raise HTTPException(404)
    return ss

@router.post("/saved-searches", dependencies=WRITE)
def create_saved(b: SavedIn, db=Depends(get_db), user: User = Depends(current_user)):
    check_sort(b.sort, b.order)
    if not b.name.strip(): raise HTTPException(422, "Name required")
    if db.scalar(select(SavedSearch.id).where(SavedSearch.owner_id == user.id, SavedSearch.name == b.name.strip())): raise HTTPException(409, "You already have a saved search with that name")
    ss = SavedSearch(owner_id=user.id, name=b.name.strip(), filters=b.filters.active(), sort=b.sort, order=b.order); db.add(ss); db.commit()
    return {"id": ss.id, "name": ss.name, "filters": ss.filters}

@router.get("/saved-searches", dependencies=READ)
def list_saved(db=Depends(get_db), user: User = Depends(current_user)):
    st = select(SavedSearch).order_by(SavedSearch.name)
    if user.role != "admin": st = st.where(SavedSearch.owner_id == user.id)
    return [{c.name: getattr(x, c.name) for c in SavedSearch.__table__.columns} for x in db.scalars(st)]

@router.get("/saved-searches/{sid}/run", dependencies=READ)
def run_saved(sid: int, page: int = 1, size: int = Query(25, le=200), db=Depends(get_db), user: User = Depends(current_user)):
    ss = _mine(db, sid, user); st = filtered(FilterSpec(**ss.filters), ss.sort, ss.order)
    total = db.scalar(select(func.count()).select_from(st.order_by(None).subquery()))
    ss.last_run_at, ss.last_count = now(), total; db.commit()
    return {"search": {"id": ss.id, "name": ss.name, "filters": ss.filters}, "total": total, "items": [row(p) for p in db.scalars(st.offset((page - 1) * size).limit(size))]}

@router.delete("/saved-searches/{sid}", dependencies=WRITE)
def delete_saved(sid: int, db=Depends(get_db), user: User = Depends(current_user)):
    db.delete(_mine(db, sid, user)); db.commit(); return {"deleted": sid}

class BulkReq(BaseModel):
    ids: list[int] | None = None
    filters: FilterSpec | None = None
    action: str   # pipeline_status | verification_status
    value: str

@router.post("/profiles/bulk", dependencies=WRITE)
def bulk(b: BulkReq, db=Depends(get_db), user: User = Depends(current_user)):
    if (b.ids is None) == (b.filters is None): raise HTTPException(422, "Provide either ids or filters")
    if b.action == "pipeline_status":
        if b.value not in PIPELINE: raise HTTPException(422, f"value must be one of {PIPELINE}")
    elif b.action == "verification_status":
        if b.value == "verified": raise HTTPException(422, "Verifying needs a source; use the verify action on each profile")
        if b.value not in ("needs_verification", "rejected", "archived"): raise HTTPException(422, "value must be needs_verification, rejected or archived")
    else: raise HTTPException(422, "action must be pipeline_status or verification_status")
    if b.ids is not None:
        if not b.ids or len(b.ids) > 500: raise HTTPException(422, "Select 1-500 profiles, or send filters to act on all matches")
        q = select(Profile).where(Profile.id.in_(b.ids))
    else: q = filtered(b.filters).limit(5000)
    profiles, changed, skipped = db.scalars(q).all(), 0, 0
    for p in profiles:
        if b.action == "pipeline_status" and p.opted_out and b.value != "archived": skipped += 1; continue   # opted-out candidates stay archived
        old = getattr(p, b.action)
        if old == b.value: continue
        db.add(ProfileHistory(profile_id=p.id, field=b.action, old=old, new=b.value)); setattr(p, b.action, b.value); changed += 1
    db.add(AuditLog(user_id=user.id, action=f"bulk {b.action}", target=f"{b.value} matched={len(profiles)} changed={changed} skipped={skipped}")); db.commit()
    return {"matched": len(profiles), "changed": changed, "skipped": skipped}

class CfgIn(BaseModel):
    config: dict = {}

def _cfg(c: dict):
    try: return normalize_config(c)
    except ValueError as e: raise HTTPException(422, str(e))

@router.get("/scoring/config", dependencies=READ)
def get_cfg(db=Depends(get_db)): return {"config": active_config(db), "defaults": DEFAULT_CONFIG}

@router.put("/scoring/config", dependencies=WRITE)
def put_cfg(b: CfgIn, bg: BackgroundTasks, background: bool | None = None, db=Depends(get_db), user: User = Depends(current_user)):
    cfg = _cfg(b.config)   # {} resets to defaults
    for old in db.scalars(select(ScoringConfig).where(ScoringConfig.is_active.is_(True))): old.is_active = False
    db.add(ScoringConfig(config=cfg, is_active=True, updated_by=user.id)); db.commit(); db.info.pop("scoring_cfg", None)
    n = db.scalar(select(func.count()).select_from(Profile)) or 0
    if background or (background is None and n > threshold()):      # the new settings are saved now; scores catch up in the background
        job, _ = create_job(db, "rescore", user.id, {}, dedupe_key="rescore", total=n); dispatch(job.id, bg)
        return accepted({"config": cfg, "job": job_dict(job)})
    return {"rescored": rescore_all(db, cfg), "config": cfg}

@router.post("/scoring/preview", dependencies=READ)
def preview(b: CfgIn, db=Depends(get_db)):
    """What-if: category counts under a candidate config. Saves nothing."""
    cfg, counts = _cfg(b.config), {}
    for p in db.scalars(select(Profile)):
        c = explain_score({k: getattr(p, k) for k in SCORE_INPUTS}, cfg)["category"]; counts[c] = counts.get(c, 0) + 1
    return {"counts": counts, "total": sum(counts.values())}
