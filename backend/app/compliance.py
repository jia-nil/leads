import os
from datetime import timedelta
from sqlalchemy import delete, func, select
from .models import *
from .settings_store import get_setting

PROFILE_DEPENDENTS = (ProfileSource, VerificationRecord, ProfileHistory, ProfileTag, RecruiterNote, CandidateListMember, ConsentRecord, ContactRecord, CandidateJobMatch, Task)

def delete_profile_completely(db, p: Profile, suppress: bool, reason: str | None = None):
    """Removes the profile and everything attached to it. With suppress, the URL is blocked from being collected again."""
    if suppress and not db.scalar(select(Suppression.id).where(Suppression.url == p.url)): db.add(Suppression(url=p.url, reason=reason))
    for m in PROFILE_DEPENDENTS: db.execute(delete(m).where(m.profile_id == p.id))
    db.delete(p)

def retention_sweep(db, dry_run: bool = True, user_id: int | None = None) -> dict:
    """Deletes profiles past their retention date (no suppression: fresh collection is a new purpose period) and purges old cached search snippets."""
    expired = db.scalars(select(Profile).where(Profile.retention_until.is_not(None), Profile.retention_until < now())).all()
    cutoff = now() - timedelta(days=int(get_setting(db, "cache_retention_days")))
    cache_n = db.scalar(select(func.count()).select_from(SearchCache).where(SearchCache.created_at < cutoff)) or 0
    file_cutoff = now() - timedelta(hours=int(os.environ.get("JOB_FILE_HOURS", 24)))
    files = db.scalar(select(func.count()).select_from(JobFile).where(JobFile.created_at < file_cutoff)) or 0
    if not dry_run:
        db.execute(delete(JobFile).where(JobFile.created_at < file_cutoff))   # finished exports hold personal data and are not kept
        for p in expired: delete_profile_completely(db, p, suppress=False)
        db.execute(delete(SearchCache).where(SearchCache.created_at < cutoff))
        db.add(AuditLog(user_id=user_id, action="retention sweep", target=f"profiles={len(expired)} cache_rows={cache_n}")); db.commit()
    return {"profiles": len(expired), "cache_rows": cache_n, "job_files": files, "dry_run": dry_run}
