from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from .auth import READ, WRITE, current_user
from .db import get_db
from .enrich_service import enrich_profiles, status
from .jobs import accepted, create_job, dispatch, job_dict
from .models import Profile, User
import os

router = APIRouter(prefix="/api")

class EnrichIn(BaseModel):
    profile_ids: list[int]
    lawful_basis: str
    force: bool = False

@router.get("/enrichment/vendor/status", dependencies=READ)
def vendor_status(db=Depends(get_db)): return status(db)

@router.post("/enrichment/vendor", dependencies=WRITE)
def vendor_run(b: EnrichIn, bg: BackgroundTasks, background: bool | None = None, db=Depends(get_db), user: User = Depends(current_user)):
    """Enriches profiles from the licensed vendor. A handful run now; larger batches become a background task (HTTP 202)."""
    if not status(db)["configured"]: raise HTTPException(409, "No enrichment provider is configured on this server (set PDL_API_KEY).")
    if not b.lawful_basis.strip(): raise HTTPException(422, "State the lawful basis for processing these candidates' data (for example: consent via application form, or legitimate interest with a notice sent).")
    ids = list(dict.fromkeys(b.profile_ids))
    if not ids or len(ids) > 500: raise HTTPException(422, "Choose 1-500 profiles")
    if background or (background is None and len(ids) > int(os.environ.get("ENRICH_INLINE_MAX", 10))):
        job, _ = create_job(db, "enrich", user.id, {"ids": ids, "lawful_basis": b.lawful_basis.strip(), "force": b.force}, total=len(ids)); dispatch(job.id, bg)
        return accepted({"job": job_dict(job)})
    try: return enrich_profiles(db, user.id, ids, b.lawful_basis.strip(), b.force)
    except ValueError as e: raise HTTPException(409, str(e))
