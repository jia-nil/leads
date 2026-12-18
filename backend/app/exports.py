import csv, io, os
from dataclasses import dataclass
from datetime import date, datetime
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import JSONResponse, Response
from openpyxl import Workbook
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import defer
from .auth import READ, WRITE, current_user
from .db import get_db
from .jobs import accepted, create_job, dispatch, job_dict, threshold
from .matching import summarize
from .models import *
from .routes_jobs import match_query
from .search import FilterSpec, filtered

router = APIRouter(prefix="/api")
MAX_ROWS = 20000
HEAVY = (defer(Profile.score_breakdown), defer(Profile.field_sources), defer(Profile.summary), defer(Profile.work_experience), defer(Profile.content_hash))   # never exported
chunks = lambda xs, n=5000: (xs[i:i + n] for i in range(0, len(xs), n))   # keeps IN lists far below database parameter limits
COLS = ["name", "url", "university", "country", "degree", "field_of_study", "graduation_year", "location", "current_job_title", "education_status",
        "nationality_status", "verification_status", "pipeline_status", "score", "category", "completeness", "consent_status", "tags", "assigned_to", "first_seen", "last_seen"]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

def safe(v):
    """Neutralise spreadsheet formulas: scraped text must never execute when opened in Excel."""
    if v is None: return ""
    if isinstance(v, datetime): return v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, (list, tuple)): v = "; ".join(map(str, v))
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v

def profile_rows(db, profiles) -> list[list]:
    ids = [p.id for p in profiles]
    consent, tags = {}, {}
    for part in chunks(ids):
        consent.update({c.profile_id: c.status for c in db.scalars(select(ConsentRecord).where(ConsentRecord.profile_id.in_(part)).order_by(ConsentRecord.id))})
        for t in db.scalars(select(ProfileTag).where(ProfileTag.profile_id.in_(part)).order_by(ProfileTag.tag)): tags.setdefault(t.profile_id, []).append(t.tag)
    users = {u.id: u.email for u in db.scalars(select(User))}
    out = []
    for p in profiles:
        d = {c: getattr(p, c, None) for c in COLS}
        d.update(consent_status=consent.get(p.id, "unknown"), tags=tags.get(p.id, []), assigned_to=users.get(p.assigned_to))
        out.append([safe(d[c]) for c in COLS])
    return out

@dataclass
class ExportFile:
    filename: str
    media_type: str
    content: bytes
    rows: int

def _spec(params) -> FilterSpec: return FilterSpec(**params.get("filters", {}))

def _query(db, kind: str, params: dict):
    """The rows an export covers. Opted-out candidates are never included."""
    if kind in ("filtered", "high_relevance"):
        f = _spec(params)
        if kind == "high_relevance": f.category = "High relevance"
        return filtered(f).where(Profile.opted_out.is_(False)).options(*HEAVY)
    if kind == "selected":
        return select(Profile).where(Profile.id.in_(params["ids"]), Profile.opted_out.is_(False)).order_by(Profile.score.desc()).options(*HEAVY)
    if kind == "list":
        return select(Profile).join(CandidateListMember, CandidateListMember.profile_id == Profile.id).where(CandidateListMember.list_id == params["list_id"], Profile.opted_out.is_(False)).order_by(Profile.score.desc()).options(*HEAVY)
    return match_query(params["job_id"], params.get("min_score"), params.get("review")).options(*HEAVY)      # job_matches

def export_size(db, kind: str, params: dict) -> int:
    if kind == "selected": return len(params["ids"])
    return db.scalar(select(func.count()).select_from(_query(db, kind, params).order_by(None).options().subquery())) or 0

def make_export(db, user_id: int, kind: str, fmt: str, params: dict) -> ExportFile:
    q = _query(db, kind, params).limit(MAX_ROWS + 1)
    if kind == "job_matches":
        pairs = db.execute(q).all()
        if len(pairs) > MAX_ROWS: raise ValueError(f"Too many rows (limit {MAX_ROWS})")
        prow, rows = profile_rows(db, [p for _, p in pairs]), []     # one batch for every candidate, not one query set per row
        for i, (m, _) in enumerate(pairs):
            s = summarize(m.breakdown)
            rows.append([i + 1, m.score, m.review_status, safe(m.review_note), safe(" | ".join(s["matching"])), safe(" | ".join(s["missing"]))] + prow[i])
        header, label = ["rank", "match_score", "review_status", "review_note", "matching", "missing"] + COLS, f"matches-job-{params['job_id']}"
        hist = {"job_id": params["job_id"], "title": params.get("title"), "min_score": params.get("min_score"), "review": params.get("review")}
    else:
        ps = db.scalars(q).all()
        if len(ps) > MAX_ROWS: raise ValueError(f"Too many rows (limit {MAX_ROWS})")
        rows, header = profile_rows(db, ps), COLS
        label = {"filtered": "candidates", "high_relevance": "high-relevance", "selected": "selected", "list": "list"}[kind]
        hist = {"filtered": _spec(params).active(), "high_relevance": {**_spec(params).active(), "category": "High relevance"}, "selected": {"requested": len(params.get("ids", []))}, "list": {"list_id": params.get("list_id"), "name": params.get("name")}}[kind]
    db.add(ExportHistory(user_id=user_id, kind=kind, fmt=fmt, row_count=len(rows), params=hist)); db.commit()
    name = f"{label}-{date.today().isoformat()}.{fmt}"
    if fmt == "xlsx":
        wb = Workbook(); ws = wb.active; ws.append(header); [ws.append(r) for r in rows]; buf = io.BytesIO(); wb.save(buf)
        return ExportFile(name, XLSX, buf.getvalue(), len(rows))
    out = io.StringIO(); w = csv.writer(out); w.writerow(header); w.writerows(rows)
    return ExportFile(name, "text/csv", out.getvalue().encode("utf-8"), len(rows))

def _fmt(fmt):
    if fmt not in ("csv", "xlsx"): raise HTTPException(422, "fmt must be csv or xlsx")

def _serve(db, user: User, bg: BackgroundTasks, kind: str, fmt: str, params: dict, background: bool | None):
    """Small exports download straight away; big ones (or background=true) become a task the user collects later."""
    _fmt(fmt); n = export_size(db, kind, params)
    if n > MAX_ROWS: raise HTTPException(422, f"Too many rows (limit {MAX_ROWS}); narrow the filters")
    if background or (background is None and n > threshold()):
        job, _ = create_job(db, "export", user.id, {"kind": kind, "fmt": fmt, "export_params": params}, total=n)
        dispatch(job.id, bg); return accepted({"job": job_dict(job)})
    f = make_export(db, user.id, kind, fmt, params)
    return Response(f.content, media_type=f.media_type, headers={"Content-Disposition": f"attachment; filename={f.filename}"})

@router.get("/export", dependencies=WRITE)
def export_filtered(bg: BackgroundTasks, fmt: str = "csv", high_only: bool = False, background: bool | None = None, f: FilterSpec = Depends(), db=Depends(get_db), user: User = Depends(current_user)):
    return _serve(db, user, bg, "high_relevance" if high_only else "filtered", fmt, {"filters": f.active()}, background)

class SelectedIn(BaseModel):
    ids: list[int]
    fmt: str = "csv"

@router.post("/export/selected", dependencies=WRITE)
def export_selected(b: SelectedIn, bg: BackgroundTasks, background: bool | None = None, db=Depends(get_db), user: User = Depends(current_user)):
    if not b.ids or len(b.ids) > 5000: _fmt(b.fmt); raise HTTPException(422, "Select 1-5000 profiles")
    return _serve(db, user, bg, "selected", b.fmt, {"ids": b.ids}, background)

@router.get("/lists/{lid}/export", dependencies=WRITE)
def export_list(lid: int, bg: BackgroundTasks, fmt: str = "csv", background: bool | None = None, db=Depends(get_db), user: User = Depends(current_user)):
    _fmt(fmt); l = db.get(CandidateList, lid)
    if not l: raise HTTPException(404)
    return _serve(db, user, bg, "list", fmt, {"list_id": lid, "name": l.name}, background)

@router.get("/vacancies/{vid}/matches/export", dependencies=WRITE)
def export_matches(vid: int, bg: BackgroundTasks, fmt: str = "csv", min_score: float | None = None, review: str | None = None, background: bool | None = None, db=Depends(get_db), user: User = Depends(current_user)):
    _fmt(fmt); v = db.get(Vacancy, vid)
    if not v: raise HTTPException(404)
    return _serve(db, user, bg, "job_matches", fmt, {"job_id": vid, "title": v.title, "min_score": min_score, "review": review}, background)

@router.get("/exports/history", dependencies=READ)
def history(db=Depends(get_db), user: User = Depends(current_user)):
    st = select(ExportHistory, User.email).join(User, User.id == ExportHistory.user_id).order_by(ExportHistory.id.desc()).limit(100)
    if user.role != "admin": st = st.where(ExportHistory.user_id == user.id)
    return [{"id": h.id, "kind": h.kind, "fmt": h.fmt, "rows": h.row_count, "params": h.params, "by": e, "at": h.created_at} for h, e in db.execute(st)]
