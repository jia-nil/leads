import os
from datetime import date, datetime, time, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from .auth import ADMIN, READ, ROLES, WRITE, current_user
from .db import SessionLocal
from .compliance import delete_profile_completely, retention_sweep
from .db import get_db
from .backups import assess, read_status
from .mailer import email_enabled, queue_email, send_pending
from .models import *
from .notify import notify_admins
from .providers import PROVIDERS, credentials_present
from .settings_store import get_setting, provider_conf, set_setting

router = APIRouter(prefix="/api")

def _admins(db): return db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True))) or 0
def _user(db, uid) -> User:
    u = db.get(User, uid)
    if not u: raise HTTPException(404)
    return u

class RoleIn(BaseModel): role: str
class PwIn(BaseModel): password: str

@router.patch("/users/{uid}/role", dependencies=ADMIN)
def set_role(uid: int, b: RoleIn, db=Depends(get_db)):
    u = _user(db, uid)
    if b.role not in ROLES: raise HTTPException(422, f"role must be one of {ROLES}")
    if u.role == "admin" and b.role != "admin" and u.is_active and _admins(db) <= 1: raise HTTPException(409, "At least one active admin is required")
    u.role = b.role; db.commit(); return {"id": uid, "role": u.role}

@router.post("/users/{uid}/activate", dependencies=ADMIN)
def activate(uid: int, db=Depends(get_db)): u = _user(db, uid); u.is_active = True; db.commit(); return {"id": uid, "is_active": True}

@router.post("/users/{uid}/password", dependencies=ADMIN)
def reset_password(uid: int, b: PwIn, db=Depends(get_db)):
    from .security import hash_password
    if len(b.password) < 10: raise HTTPException(422, "Password must be 10+ characters")
    u = _user(db, uid); u.password_hash = hash_password(b.password); u.token_version = (u.token_version or 0) + 1; db.commit(); return {"id": uid}   # also signs them out everywhere

@router.get("/audit/search", dependencies=ADMIN)
def audit_search(action: str | None = None, user_id: int | None = None, date_from: date | None = None, date_to: date | None = None, page: int = 1, size: int = Query(50, le=200), db=Depends(get_db)):
    st = select(AuditLog)
    if action: st = st.where(AuditLog.action.ilike(f"%{action}%"))
    if user_id: st = st.where(AuditLog.user_id == user_id)
    if date_from: st = st.where(AuditLog.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to: st = st.where(AuditLog.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    total = db.scalar(select(func.count()).select_from(st.subquery())); emails = {u.id: u.email for u in db.scalars(select(User))}
    rows = db.scalars(st.order_by(AuditLog.id.desc()).offset((page - 1) * size).limit(size))
    return {"total": total, "items": [{"id": a.id, "user": emails.get(a.user_id), "action": a.action, "target": a.target, "ip": a.ip, "at": a.created_at} for a in rows]}

def _month(): return now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
def _used(db, name): return db.scalar(select(func.count()).select_from(ApiUsageRecord).where(ApiUsageRecord.provider == name, ApiUsageRecord.cache_hit.is_(False), ApiUsageRecord.created_at >= _month())) or 0

@router.get("/admin/providers", dependencies=ADMIN)
def providers(db=Depends(get_db)):
    active = get_setting(db, "search_provider")
    return [{"name": n, "implemented": c["implemented"], "credentials_present": credentials_present(n), "env": c["env"], "active": n == active, **provider_conf(db, n), "used_this_month": _used(db, n)} for n, c in PROVIDERS.items()]

class ProvIn(BaseModel):
    monthly_limit: int = 0
    cost_per_search: float = 0

@router.put("/admin/providers/{name}", dependencies=ADMIN)
def set_provider(name: str, b: ProvIn, db=Depends(get_db), user: User = Depends(current_user)):
    if name not in PROVIDERS and name != "pdl": raise HTTPException(404)      # pdl = the data-enrichment vendor, configured like a search provider
    if b.monthly_limit < 0 or b.cost_per_search < 0: raise HTTPException(422, "Limits cannot be negative")
    set_setting(db, f"provider:{name}", b.model_dump(), user.id); return provider_conf(db, name)

class ActiveIn(BaseModel): name: str

@router.put("/admin/active-provider", dependencies=ADMIN)
def set_active(b: ActiveIn, db=Depends(get_db), user: User = Depends(current_user)):
    c = PROVIDERS.get(b.name)
    if not c or not c["implemented"]: raise HTTPException(422, f"{b.name} is not an implemented provider")
    if not credentials_present(b.name): raise HTTPException(422, f"Set {', '.join(c['env'])} in the server environment first (credentials are never stored in the database)")
    set_setting(db, "search_provider", b.name, user.id); return {"active": b.name}

LIMITS = {"retention_days": (30, 3650), "cache_retention_days": (1, 365)}

@router.get("/admin/settings", dependencies=ADMIN)
def get_settings(db=Depends(get_db)): return {k: int(get_setting(db, k)) for k in LIMITS}

@router.put("/admin/settings", dependencies=ADMIN)
def put_settings(b: dict, db=Depends(get_db), user: User = Depends(current_user)):
    for k, v in b.items():
        if k not in LIMITS or not isinstance(v, int) or isinstance(v, bool) or not LIMITS[k][0] <= v <= LIMITS[k][1]:
            raise HTTPException(422, f"Allowed: " + ", ".join(f"{k} {lo}-{hi}" for k, (lo, hi) in LIMITS.items()))
    for k, v in b.items(): set_setting(db, k, v, user.id)
    return get_settings(db)

@router.post("/admin/retention/sweep", dependencies=ADMIN)
def sweep(dry_run: bool = True, db=Depends(get_db), user: User = Depends(current_user)): return retention_sweep(db, dry_run, user.id)

class RetentionIn(BaseModel):
    days: int
    reason: str

@router.post("/profiles/{pid}/retention", dependencies=WRITE)
def extend_retention(pid: int, b: RetentionIn, db=Depends(get_db)):
    p = db.get(Profile, pid)
    if not p: raise HTTPException(404)
    if not 1 <= b.days <= 1095 or not b.reason.strip(): raise HTTPException(422, "days 1-1095 and a documented reason are required")
    old = p.retention_until; p.retention_until = now() + timedelta(days=b.days)
    db.add(ProfileHistory(profile_id=pid, field="retention_until", old=str(old), new=f"{p.retention_until:%Y-%m-%d} ({b.reason.strip()})")); db.commit()
    return {"retention_until": p.retention_until}

@router.get("/admin/opt-outs", dependencies=ADMIN)
def opt_outs(db=Depends(get_db)):
    return [{"id": p.id, "name": p.name, "url": p.url, "opted_out_at": p.opted_out_at} for p in db.scalars(select(Profile).where(Profile.opted_out.is_(True)).order_by(Profile.opted_out_at.desc()))]

@router.get("/admin/suppressions", dependencies=ADMIN)
def suppressions(db=Depends(get_db)): return [{"id": x.id, "url": x.url, "reason": x.reason, "added_at": x.added_at} for x in db.scalars(select(Suppression).order_by(Suppression.id.desc()))]

@router.delete("/admin/suppressions/{sid}", dependencies=ADMIN)
def unsuppress(sid: int, db=Depends(get_db)):
    x = db.get(Suppression, sid)
    if not x: raise HTTPException(404)
    db.delete(x); db.commit(); return {"removed": sid}

class DelReq(BaseModel):
    profile_id: int
    reason: str

class DelNote(BaseModel): note: str | None = None

@router.post("/deletion-requests", dependencies=WRITE)
def request_deletion(b: DelReq, db=Depends(get_db), user: User = Depends(current_user)):
    p = db.get(Profile, b.profile_id)
    if not p: raise HTTPException(404)
    if not b.reason.strip(): raise HTTPException(422, "A reason is required")
    if db.scalar(select(DeletionRequest.id).where(DeletionRequest.profile_id == p.id, DeletionRequest.status == "pending")): raise HTTPException(409, "A deletion request is already pending")
    r = DeletionRequest(profile_id=p.id, profile_url=p.url, reason=b.reason.strip(), requested_by=user.id); db.add(r)
    notify_admins(db, "deletion_request", "Deletion request awaiting approval", b.reason.strip(), "#/settings"); db.commit(); return {"id": r.id, "status": "pending"}

@router.get("/deletion-requests", dependencies=READ)
def list_deletions(db=Depends(get_db), user: User = Depends(current_user)):
    st = select(DeletionRequest).order_by(DeletionRequest.id.desc()).limit(200)
    if user.role != "admin": st = st.where(DeletionRequest.requested_by == user.id)
    emails = {u.id: u.email for u in db.scalars(select(User))}
    return [{"id": r.id, "profile_url": r.profile_url, "reason": r.reason, "status": r.status, "requested_by": emails.get(r.requested_by), "requested_at": r.requested_at, "note": r.note} for r in db.scalars(st)]

def _pending(db, rid) -> DeletionRequest:
    r = db.get(DeletionRequest, rid)
    if not r: raise HTTPException(404)
    if r.status != "pending": raise HTTPException(409, f"Request already {r.status}")
    return r

@router.post("/deletion-requests/{rid}/approve", dependencies=ADMIN)
def approve(rid: int, b: DelNote, db=Depends(get_db), user: User = Depends(current_user)):
    r = _pending(db, rid); p = db.get(Profile, r.profile_id)
    if p: delete_profile_completely(db, p, suppress=True, reason=f"deletion request #{rid}")   # removed everywhere and blocked from re-collection
    r.status, r.handled_by, r.handled_at, r.note = "completed", user.id, now(), b.note
    db.add(AuditLog(user_id=user.id, action="deletion completed", target=f"request {rid}")); db.commit(); return {"status": "completed"}

@router.post("/deletion-requests/{rid}/reject", dependencies=ADMIN)
def reject(rid: int, b: DelNote, db=Depends(get_db), user: User = Depends(current_user)):
    if not (b.note or "").strip(): raise HTTPException(422, "Explain why the request is rejected")
    r = _pending(db, rid); r.status, r.handled_by, r.handled_at, r.note = "rejected", user.id, now(), b.note; db.commit(); return {"status": "rejected"}

@router.get("/admin/overview", dependencies=ADMIN)
def overview(db=Depends(get_db)):
    c = lambda m, *w: db.scalar(select(func.count()).select_from(m).where(*w)) or 0
    soon = now() + timedelta(days=30); day = now() - timedelta(days=1)
    return {"users": {**{r: c(User, User.role == r, User.is_active.is_(True)) for r in ROLES}, "inactive": c(User, User.is_active.is_(False))},
            "schedules": {"active": c(DiscoverySchedule, DiscoverySchedule.status == "active"), "paused": c(DiscoverySchedule, DiscoverySchedule.status == "paused")},
            "jobs_needing_attention_7d": c(CrawlJob, CrawlJob.status.in_(("failed", "partial", "interrupted")), CrawlJob.started_at >= now() - timedelta(days=7)),
            "retention": {"days": int(get_setting(db, "retention_days")), "expiring_30d": c(Profile, Profile.retention_until.is_not(None), Profile.retention_until < soon, Profile.retention_until >= now()),
                          "expired_awaiting_sweep": c(Profile, Profile.retention_until.is_not(None), Profile.retention_until < now())},
            "compliance": {"opted_out": c(Profile, Profile.opted_out.is_(True)), "suppressed": c(Suppression), "pending_deletions": c(DeletionRequest, DeletionRequest.status == "pending")},
            "api": [{"provider": n, "used": _used(db, n), "limit": provider_conf(db, n)["monthly_limit"]} for n in PROVIDERS if _used(db, n) or provider_conf(db, n)["monthly_limit"]],
            "audit_events_24h": c(AuditLog, AuditLog.created_at >= day), "cached_searches": c(SearchCache)}

@router.get("/notifications", dependencies=READ)
def notifications(db=Depends(get_db), user: User = Depends(current_user)):
    rows = db.scalars(select(Notification).where(Notification.user_id == user.id).order_by(Notification.id.desc()).limit(30)).all()
    return {"unread": c if (c := db.scalar(select(func.count()).select_from(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None)))) else 0,
            "items": [{"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "link": n.link, "at": n.created_at, "read": n.read_at is not None} for n in rows]}

@router.post("/notifications/read-all", dependencies=READ)
def read_all(db=Depends(get_db), user: User = Depends(current_user)):
    for n in db.scalars(select(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))): n.read_at = now()
    db.commit(); return {"ok": True}

@router.post("/notifications/{nid}/read", dependencies=READ)
def read_one(nid: int, db=Depends(get_db), user: User = Depends(current_user)):
    n = db.get(Notification, nid)
    if not n or n.user_id != user.id: raise HTTPException(404)
    n.read_at = n.read_at or now(); db.commit(); return {"ok": True}

class PrefsIn(BaseModel): email_notifications: bool

@router.get("/me/preferences", dependencies=READ)
def get_prefs(user: User = Depends(current_user)): return {"email_notifications": user.email_notifications, "email_configured": email_enabled()}

@router.put("/me/preferences", dependencies=READ)
def put_prefs(b: PrefsIn, db=Depends(get_db), user: User = Depends(current_user)):
    u = db.get(User, user.id); u.email_notifications = b.email_notifications; db.commit(); return get_prefs(u)

@router.post("/me/test-email", dependencies=READ)
async def test_email(db=Depends(get_db), user: User = Depends(current_user)):
    if not email_enabled(): raise HTTPException(409, "Email is not configured on this server (set SMTP_HOST)")
    queue_email(db, user.email, "Test email from Global Student Finder", "If you can read this, email delivery works.", "notification", user.id); db.commit()
    r = await send_pending(SessionLocal)
    if not r["sent"]: raise HTTPException(502, "The test email could not be delivered yet; it will be retried. Check the server's SMTP settings.")
    return {"sent_to": user.email}

@router.get("/admin/email", dependencies=ADMIN)
def email_status(db=Depends(get_db)):
    c = lambda *w: db.scalar(select(func.count()).select_from(EmailOutbox).where(*w)) or 0
    last = db.scalar(select(EmailOutbox.last_error).where(EmailOutbox.last_error.is_not(None)).order_by(EmailOutbox.id.desc()).limit(1))
    return {"configured": email_enabled(), "host": os.environ.get("SMTP_HOST"), "from": os.environ.get("SMTP_FROM"), "pending": c(EmailOutbox.status == "pending"), "failed": c(EmailOutbox.status == "failed"),
            "sent_24h": c(EmailOutbox.status == "sent", EmailOutbox.sent_at >= now() - timedelta(days=1)), "last_error": last}

@router.get("/admin/backups", dependencies=ADMIN)
def backups():
    st = read_status(); a = assess(st)
    return {**a, "backup": st and st["backup"], "restore_test": st and st["restore"], "files": st["count"] if st else 0}
