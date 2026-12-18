from datetime import timezone
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from .jobs import accepted, create_job, dispatch, job_dict, threshold
from pydantic import BaseModel
from sqlalchemy import func, insert, select, update as sa_update
from .auth import READ, WRITE, current_user
from .db import get_db
from .matching import has_requirements, match_candidate, summarize
from .models import AuditLog, CandidateJobMatch, CandidateList, Profile, User, Vacancy, now
from .profiles import SCORED

router = APIRouter(prefix="/api")
TYPES = ("full_time", "part_time", "contract", "internship", "graduate_scheme")
ATTRS = SCORED + ["location"]

class VacancyIn(BaseModel):
    title: str
    employer: str
    country: str | None = None
    employment_type: str = "full_time"
    required_degrees: list[str] = []
    required_fields: list[str] = []
    required_skills: list[str] = []
    min_experience_years: int | None = None
    experience_notes: str | None = None
    description: str | None = None

def _clean(b: VacancyIn) -> dict:
    d = b.model_dump()
    for k in ("required_degrees", "required_fields", "required_skills"):
        seen, out = set(), []
        for x in d[k]:
            x = " ".join(x.split())
            if x and x.lower() not in seen: seen.add(x.lower()); out.append(x)
        d[k] = out
    d["country"] = (d["country"] or "").strip() or None
    if not d["title"].strip() or not d["employer"].strip(): raise HTTPException(422, "Title and employer are required")
    if d["employment_type"] not in TYPES: raise HTTPException(422, f"employment_type must be one of {TYPES}")
    if d["min_experience_years"] is not None and not 0 <= d["min_experience_years"] <= 40: raise HTTPException(422, "min_experience_years must be 0-40")
    if d["min_experience_years"] == 0: d["min_experience_years"] = None
    if not has_requirements(d): raise HTTPException(422, "Add at least one requirement (degree, field, skill, experience or country) so candidates can be matched")
    return d

def vdict(db, v: Vacancy) -> dict:
    c = lambda *w: db.scalar(select(func.count()).select_from(CandidateJobMatch).where(CandidateJobMatch.job_id == v.id, *w)) or 0
    return {**{k: getattr(v, k) for k in ("id", "title", "employer", "country", "employment_type", "required_degrees", "required_fields", "required_skills",
            "min_experience_years", "experience_notes", "description", "status", "created_at", "updated_at")},
            "matches": c(), "approved": c(CandidateJobMatch.review_status == "approved")}

def _v(db, vid) -> Vacancy:
    v = db.get(Vacancy, vid)
    if not v: raise HTTPException(404)
    return v

@router.post("/vacancies", dependencies=WRITE)
def create(b: VacancyIn, db=Depends(get_db), user: User = Depends(current_user)):
    v = Vacancy(**_clean(b), created_by=user.id); db.add(v); db.commit(); return vdict(db, v)

@router.get("/vacancies", dependencies=READ)
def list_(db=Depends(get_db)): return [vdict(db, v) for v in db.scalars(select(Vacancy).order_by(Vacancy.status.desc(), Vacancy.id.desc()))]

@router.get("/vacancies/{vid}", dependencies=READ)
def get(vid: int, db=Depends(get_db)): return vdict(db, _v(db, vid))

@router.put("/vacancies/{vid}", dependencies=WRITE)
def update(vid: int, b: VacancyIn, db=Depends(get_db)):
    v = _v(db, vid)
    for k, x in _clean(b).items(): setattr(v, k, x)
    db.commit(); return vdict(db, v)

@router.patch("/vacancies/{vid}/status", dependencies=WRITE)
def set_status(vid: int, status: str, db=Depends(get_db)):
    if status not in ("open", "closed"): raise HTTPException(422, "status must be open or closed")
    v = _v(db, vid); v.status = status; db.commit(); return vdict(db, v)

@router.delete("/vacancies/{vid}", dependencies=WRITE)
def delete(vid: int, db=Depends(get_db)):
    v = _v(db, vid)
    for m in db.scalars(select(CandidateJobMatch).where(CandidateJobMatch.job_id == vid)): db.delete(m)
    for l in db.scalars(select(CandidateList).where(CandidateList.job_id == vid)): l.job_id = None   # lists survive, unlinked
    db.flush()
    db.delete(v); db.commit(); return {"deleted": vid}

def eligible():
    """Opted-out candidates and profiles whose data was rejected/archived are never matched. Reads only the columns matching needs."""
    return select(Profile.id, *[getattr(Profile, k) for k in ATTRS]).where(Profile.opted_out.is_(False), Profile.verification_status.not_in(("rejected", "archived")))

def run_matches(db, v: Vacancy, progress=None) -> dict:
    job = {k: getattr(v, k) for k in ("required_degrees", "required_fields", "required_skills", "min_experience_years", "country")}
    existing = dict(db.execute(select(CandidateJobMatch.profile_id, CandidateJobMatch.id).where(CandidateJobMatch.job_id == v.id)).all())
    new, upd, seen, t = [], [], set(), now()
    total = db.scalar(select(func.count()).select_from(eligible().subquery())) or 0
    for row in db.execute(eligible()):
        pid, r = row[0], match_candidate(job, dict(zip(ATTRS, row[1:]))); seen.add(pid)
        if progress and len(seen) % 2000 == 0: progress(len(seen), total)
        if pid in existing: upd.append({"id": existing[pid], "score": r["score"], "breakdown": r["breakdown"], "computed_at": t})   # review decision is kept
        else: new.append({"job_id": v.id, "profile_id": pid, "score": r["score"], "breakdown": r["breakdown"], "review_status": "pending", "computed_at": t})
    gone = [mid for pid, mid in existing.items() if pid not in seen]
    for i in range(0, len(new), 2000): db.execute(insert(CandidateJobMatch), new[i:i + 2000])
    for i in range(0, len(upd), 2000): db.execute(sa_update(CandidateJobMatch), upd[i:i + 2000])
    for i in range(0, len(gone), 2000): db.execute(CandidateJobMatch.__table__.delete().where(CandidateJobMatch.id.in_(gone[i:i + 2000])))
    db.commit(); return {"evaluated": len(seen), "created": len(new), "updated": len(upd), "removed": len(gone)}

@router.post("/vacancies/{vid}/match", dependencies=WRITE)
def match(vid: int, bg: BackgroundTasks, background: bool | None = None, db=Depends(get_db), user: User = Depends(current_user)):
    """Runs now for small data sets; above BACKGROUND_THRESHOLD profiles (or with background=true) it becomes a task and returns 202."""
    v = _v(db, vid); n = db.scalar(select(func.count()).select_from(eligible().subquery())) or 0
    if background or (background is None and n > threshold()):
        job, _ = create_job(db, "match", user.id, {"vacancy_id": vid}, dedupe_key=f"match:{vid}", total=n); dispatch(job.id, bg)
        return accepted({"job": job_dict(job)})
    return run_matches(db, v)

def match_query(vid, min_score=None, review=None):
    st = select(CandidateJobMatch, Profile).join(Profile, Profile.id == CandidateJobMatch.profile_id).where(CandidateJobMatch.job_id == vid, Profile.opted_out.is_(False))
    if min_score is not None: st = st.where(CandidateJobMatch.score >= min_score)
    if review: st = st.where(CandidateJobMatch.review_status == review)
    return st.order_by(CandidateJobMatch.score.desc(), Profile.id)

@router.get("/vacancies/{vid}/matches", dependencies=READ)
def matches(vid: int, min_score: float | None = None, review: str | None = None, page: int = 1, size: int = Query(25, le=200), db=Depends(get_db)):
    v = _v(db, vid); st = match_query(vid, min_score, review)
    total = db.scalar(select(func.count()).select_from(st.order_by(None).subquery()))
    aware = lambda d: d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    newest = db.scalar(select(func.min(CandidateJobMatch.computed_at)).where(CandidateJobMatch.job_id == vid))
    items = [{"profile": {k: getattr(p, k) for k in ("id", "name", "url", "university", "country", "degree", "field_of_study", "pipeline_status", "category", "score", "verification_status")},
              "match_score": m.score, "breakdown": m.breakdown, **summarize(m.breakdown), "review_status": m.review_status, "review_note": m.review_note}
             for m, p in db.execute(st.offset((page - 1) * size).limit(size))]
    return {"vacancy": vdict(db, v), "total": total, "stale": bool(newest and aware(newest) < aware(v.updated_at)), "items": items}

class ReviewIn(BaseModel):
    status: str
    note: str | None = None

@router.post("/vacancies/{vid}/matches/{pid}/review", dependencies=WRITE)
def review(vid: int, pid: int, b: ReviewIn, db=Depends(get_db), user: User = Depends(current_user)):
    m = db.scalar(select(CandidateJobMatch).where(CandidateJobMatch.job_id == vid, CandidateJobMatch.profile_id == pid))
    if not m: raise HTTPException(404)
    if b.status not in ("pending", "approved", "dismissed"): raise HTTPException(422, "status must be pending, approved or dismissed")
    m.review_status, m.review_note, m.reviewed_by, m.reviewed_at = b.status, b.note, user.id, now()
    db.add(AuditLog(user_id=user.id, action="match review", target=f"job {vid} profile {pid} -> {b.status}")); db.commit()
    return {"review_status": m.review_status}
