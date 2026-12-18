from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select
from .auth import READ, current_user
from .db import get_db
from .jobs import job_dict
from .models import BackgroundJob, JobFile, User

router = APIRouter(prefix="/api")

def _mine(db, jid, user) -> BackgroundJob:
    j = db.get(BackgroundJob, jid)
    if not j or (j.user_id != user.id and user.role != "admin"): raise HTTPException(404)
    return j

@router.get("/background-jobs", dependencies=READ)
def list_jobs(active: bool = False, db=Depends(get_db), user: User = Depends(current_user)):
    st = select(BackgroundJob).order_by(BackgroundJob.id.desc()).limit(30)
    if user.role != "admin": st = st.where(BackgroundJob.user_id == user.id)
    if active: st = st.where(BackgroundJob.status.in_(("queued", "running")))
    ids_with_file = set(db.scalars(select(JobFile.job_id)))
    return [{**job_dict(j), "has_file": j.id in ids_with_file} for j in db.scalars(st)]

@router.get("/background-jobs/{jid}", dependencies=READ)
def get_job(jid: int, db=Depends(get_db), user: User = Depends(current_user)):
    j = _mine(db, jid, user); return {**job_dict(j), "has_file": db.get(JobFile, jid) is not None}

@router.get("/background-jobs/{jid}/download", dependencies=READ)
def download(jid: int, db=Depends(get_db), user: User = Depends(current_user)):
    j = _mine(db, jid, user); f = db.get(JobFile, jid)
    if j.status != "done" or not f: raise HTTPException(404, "This file is not available. It may have expired: run the export again.")
    return Response(f.content, media_type=f.media_type, headers={"Content-Disposition": f"attachment; filename={f.filename}"})
