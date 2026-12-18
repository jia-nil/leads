import os
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy import func, select
from .db import get_db
from .models import AuditLog, User, now
from .settings_store import get_setting
from .security import decode_token, hash_password, make_token, verify_password

ROLES = ("admin", "recruiter", "viewer")
bearer = HTTPBearer(auto_error=False)

MFA_SETUP_PATHS = ("/api/me/mfa", "/api/auth/me", "/api/me/password")

def current_user(request: Request, cred: HTTPAuthorizationCredentials | None = Depends(bearer), db=Depends(get_db)) -> User:
    if not cred: raise HTTPException(401, "Sign in required")
    try: data = decode_token(cred.credentials)
    except Exception: raise HTTPException(401, "Session expired or invalid")
    if data.get("purpose"): raise HTTPException(401, "Session expired or invalid")   # a half-finished MFA sign-in is not a session
    u = db.get(User, int(data["sub"]))
    if not u or not u.is_active: raise HTTPException(401, "Account disabled")
    if int(data.get("ver", 0)) != (u.token_version or 0): raise HTTPException(401, "Your session was ended. Sign in again.")
    if u.role == "admin" and not u.mfa_enabled and get_setting(db, "require_mfa_admins", False) and not request.url.path.startswith(MFA_SETUP_PATHS):
        raise HTTPException(403, "MFA_SETUP_REQUIRED")
    return u

def require(*roles):
    def dep(u: User = Depends(current_user)) -> User:
        if u.role not in roles: raise HTTPException(403, "Your role cannot do this")
        return u
    return dep

def audited(*roles):
    def dep(request: Request, db=Depends(get_db), u: User = Depends(require(*roles))) -> User:
        db.add(AuditLog(user_id=u.id, action=f"{request.method} {request.url.path}", ip=request.client.host if request.client else None))
        db.commit(); return u
    return dep

READ = [Depends(require(*ROLES))]
WRITE = [Depends(audited("recruiter", "admin"))]
ADMIN = [Depends(audited("admin"))]

router = APIRouter(prefix="/api")

class Cred(BaseModel):
    email: str
    password: str

class NewUser(Cred):
    role: str = "viewer"

def _check(c: Cred):
    if "@" not in c.email or len(c.password) < 10: raise HTTPException(422, "Valid email and a password of 10+ characters required")

@router.post("/auth/bootstrap")
def bootstrap(c: Cred, db=Depends(get_db)):
    """Creates the first admin; refuses once any user exists. Disabled in production: use `python -m app.cli create-admin`."""
    if os.environ.get("ENVIRONMENT") == "production": raise HTTPException(404)
    _check(c)
    if db.scalar(select(User.id).limit(1)): raise HTTPException(409, "Already initialised")
    db.add(User(email=c.email.lower(), password_hash=hash_password(c.password), role="admin")); db.commit()
    return {"created": c.email.lower(), "role": "admin"}

@router.post("/auth/login")
def login(c: Cred, request: Request, db=Depends(get_db)):
    since, ip = now() - timedelta(minutes=15), request.client.host if request.client else None
    fails = lambda *w: db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "login_failed", AuditLog.created_at >= since, *w)) or 0
    if fails(AuditLog.target == c.email.lower()[:255]) >= 5 or (ip and fails(AuditLog.ip == ip) >= 50):
        raise HTTPException(429, "Too many failed sign-in attempts. Try again in 15 minutes.")
    u = db.scalar(select(User).where(User.email == c.email.lower()))
    ok = bool(u and u.is_active and verify_password(c.password, u.password_hash))
    db.add(AuditLog(user_id=u.id if u else None, action=("login_password_ok" if u.mfa_enabled else "login") if ok else "login_failed", target=c.email.lower()[:255],
                    ip=request.client.host if request.client else None)); db.commit()
    if not ok: raise HTTPException(401, "Incorrect email or password")
    if u.mfa_enabled: return {"mfa_required": True, "mfa_token": make_token(u.id, u.role, minutes=5, ver=u.token_version, purpose="mfa")}
    return {"token": make_token(u.id, u.role, ver=u.token_version), "role": u.role, "email": u.email}

@router.get("/auth/me")
def me(u: User = Depends(current_user), db=Depends(get_db)):
    need = u.role == "admin" and not u.mfa_enabled and bool(get_setting(db, "require_mfa_admins", False))
    return {"id": u.id, "email": u.email, "role": u.role, "mfa_enabled": u.mfa_enabled, "mfa_setup_required": need}

@router.get("/users", dependencies=ADMIN)
def users(db=Depends(get_db)):
    return [{"id": u.id, "email": u.email, "role": u.role, "is_active": u.is_active, "mfa_enabled": u.mfa_enabled} for u in db.scalars(select(User).order_by(User.id))]

@router.post("/users", dependencies=ADMIN)
def create_user(n: NewUser, db=Depends(get_db)):
    _check(n)
    if n.role not in ROLES: raise HTTPException(422, f"role must be one of {ROLES}")
    if db.scalar(select(User.id).where(User.email == n.email.lower())): raise HTTPException(409, "Email already in use")
    u = User(email=n.email.lower(), password_hash=hash_password(n.password), role=n.role); db.add(u); db.commit()
    return {"id": u.id, "email": u.email, "role": u.role}

@router.patch("/users/{uid}/deactivate", dependencies=ADMIN)
def deactivate(uid: int, db=Depends(get_db)):
    u = db.get(User, uid)
    if not u: raise HTTPException(404)
    if u.role == "admin" and u.is_active and db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True))) <= 1: raise HTTPException(409, "At least one active admin is required")
    u.is_active = False; db.commit(); return {"id": uid, "is_active": False}

@router.get("/audit", dependencies=ADMIN)
def audit(db=Depends(get_db)):
    return [{"id": a.id, "user_id": a.user_id, "action": a.action, "target": a.target, "at": a.created_at} for a in db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(200))]
