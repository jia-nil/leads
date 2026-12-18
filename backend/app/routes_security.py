import hashlib, logging, os, secrets
from datetime import timedelta
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from . import mfa
from .auth import ADMIN, READ, current_user
from .db import SessionLocal, get_db
from .mailer import email_enabled, queue_email, send_pending
from .models import *
from .security import decode_token, hash_password, make_token, verify_password
from .settings_store import get_setting, set_setting

log = logging.getLogger("security")
router = APIRouter(prefix="/api")
sha = lambda x: hashlib.sha256(x.encode()).hexdigest()
ip_of = lambda r: r.client.host if r.client else None
def _session(u: User) -> dict: return {"token": make_token(u.id, u.role, ver=u.token_version), "role": u.role, "email": u.email}
def _audit(db, u, action, request=None, target=None): db.add(AuditLog(user_id=u.id if u else None, action=action, target=target, ip=ip_of(request) if request else None))

# ---------- password reset by email ----------
class ForgotIn(BaseModel): email: str
class ResetIn(BaseModel):
    token: str
    password: str

@router.post("/auth/forgot-password")
def forgot(b: ForgotIn, request: Request, bg: BackgroundTasks, db=Depends(get_db)):
    """Always answers the same way, so it cannot be used to discover which emails have accounts."""
    generic = {"message": "If that account exists and email is configured, a reset link is on its way."}
    u = db.scalar(select(User).where(User.email == b.email.strip().lower(), User.is_active.is_(True)))
    if not u or not email_enabled(): return generic
    if not os.environ.get("APP_URL"): log.warning("password reset requested but APP_URL is not set; cannot build the link"); return generic
    if (db.scalar(select(func.count()).select_from(PasswordReset).where(PasswordReset.user_id == u.id, PasswordReset.created_at >= now() - timedelta(hours=1))) or 0) >= 3: return generic
    raw = secrets.token_urlsafe(32)
    db.add(PasswordReset(user_id=u.id, token_hash=sha(raw), expires_at=now() + timedelta(hours=1)))
    queue_email(db, u.email, "Reset your Global Student Finder password", f"Someone asked to reset the password for this account.\n\nOpen this link within one hour to choose a new one:\n{os.environ['APP_URL'].rstrip('/')}/#/reset?token={raw}\n\nIf this was not you, ignore this email: nothing changes unless the link is used.", "security", u.id)
    _audit(db, u, "password_reset_requested", request, u.email); db.commit()
    bg.add_task(send_pending, SessionLocal)          # send now instead of waiting for the next worker pass
    return generic

@router.post("/auth/reset-password")
def reset(b: ResetIn, request: Request, db=Depends(get_db)):
    row = db.scalar(select(PasswordReset).where(PasswordReset.token_hash == sha(b.token.strip())))
    exp = row and (row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=now().tzinfo))
    if not row or row.used_at or exp < now(): raise HTTPException(400, "This reset link is invalid or has expired. Request a new one.")
    if len(b.password) < 10: raise HTTPException(422, "Password must be 10+ characters")
    u = db.get(User, row.user_id)
    if not u or not u.is_active: raise HTTPException(400, "This reset link is invalid or has expired. Request a new one.")
    u.password_hash, u.token_version = hash_password(b.password), (u.token_version or 0) + 1       # every existing session ends
    db.execute(update(PasswordReset).where(PasswordReset.user_id == u.id, PasswordReset.used_at.is_(None)).values(used_at=now()))   # and any other open links die too
    _audit(db, u, "password_reset_completed", request, u.email); db.commit(); return {"ok": True}

class ChangePw(BaseModel):
    current_password: str
    new_password: str

@router.post("/me/password", dependencies=READ)
def change_password(b: ChangePw, request: Request, db=Depends(get_db), user: User = Depends(current_user)):
    u = db.get(User, user.id)
    if not verify_password(b.current_password, u.password_hash): raise HTTPException(403, "Current password is incorrect")
    if len(b.new_password) < 10: raise HTTPException(422, "Password must be 10+ characters")
    u.password_hash, u.token_version = hash_password(b.new_password), (u.token_version or 0) + 1
    _audit(db, u, "password_changed", request, u.email); db.commit(); return _session(u)

# ---------- two-factor authentication ----------
def _accept_code(db, u: User, code: str) -> bool:
    secret = mfa.decrypt(u.mfa_secret_enc)
    step = mfa.verify_totp(secret, code, u.mfa_last_step)
    if step is not None: u.mfa_last_step = step; return True
    rec = db.scalar(select(MfaRecoveryCode).where(MfaRecoveryCode.user_id == u.id, MfaRecoveryCode.code_hash == mfa.hash_code(code), MfaRecoveryCode.used_at.is_(None)))
    if rec: rec.used_at = now(); return True
    return False

def _clear_mfa(db, u: User):
    u.mfa_enabled, u.mfa_secret_enc, u.mfa_last_step, u.token_version = False, None, None, (u.token_version or 0) + 1
    db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == u.id))

class MfaLoginIn(BaseModel):
    mfa_token: str
    code: str

@router.post("/auth/login/mfa")
def login_mfa(b: MfaLoginIn, request: Request, db=Depends(get_db)):
    try: data = decode_token(b.mfa_token)
    except Exception: raise HTTPException(401, "This sign-in expired. Start again.")
    u = db.get(User, int(data["sub"])) if data.get("purpose") == "mfa" else None
    if not u or not u.is_active or not u.mfa_enabled or int(data.get("ver", 0)) != (u.token_version or 0): raise HTTPException(401, "This sign-in expired. Start again.")
    fails = db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "mfa_failed", AuditLog.target == u.email, AuditLog.created_at >= now() - timedelta(minutes=15))) or 0
    if fails >= 5: raise HTTPException(429, "Too many incorrect codes. Try again in 15 minutes.")
    ok = _accept_code(db, u, b.code); _audit(db, u, "login" if ok else "mfa_failed", request, u.email); db.commit()
    if not ok: raise HTTPException(401, "Incorrect code")
    return _session(u)

@router.get("/me/mfa", dependencies=READ)
def mfa_status(db=Depends(get_db), user: User = Depends(current_user)):
    left = db.scalar(select(func.count()).select_from(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id, MfaRecoveryCode.used_at.is_(None))) or 0
    return {"enabled": user.mfa_enabled, "recovery_codes_left": left, "required": user.role == "admin" and bool(get_setting(db, "require_mfa_admins", False))}

@router.post("/me/mfa/setup", dependencies=READ)
def mfa_setup(db=Depends(get_db), user: User = Depends(current_user)):
    u = db.get(User, user.id)
    if u.mfa_enabled: raise HTTPException(409, "Two-factor authentication is already on")
    secret = mfa.new_secret(); u.mfa_secret_enc = mfa.encrypt(secret); db.commit()          # pending until a valid code proves the app is set up
    return {"secret": secret, "otpauth_uri": mfa.provisioning_uri(secret, u.email)}

class CodeIn(BaseModel): code: str

@router.post("/me/mfa/enable", dependencies=READ)
def mfa_enable(b: CodeIn, request: Request, db=Depends(get_db), user: User = Depends(current_user)):
    u = db.get(User, user.id)
    if u.mfa_enabled or not u.mfa_secret_enc: raise HTTPException(409, "Start setup first")
    step = mfa.verify_totp(mfa.decrypt(u.mfa_secret_enc), b.code, None)
    if step is None: raise HTTPException(422, "That code is not right. Check the time on your phone and try the next code.")
    codes = mfa.recovery_codes()
    db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == u.id))
    db.add_all(MfaRecoveryCode(user_id=u.id, code_hash=mfa.hash_code(c)) for c in codes)
    u.mfa_enabled, u.mfa_last_step, u.token_version = True, step, (u.token_version or 0) + 1       # other sessions end; this one continues on the new token
    _audit(db, u, "mfa_enabled", request, u.email); db.commit()
    return {"recovery_codes": codes, **_session(u)}

class DisableIn(BaseModel):
    password: str
    code: str

@router.post("/me/mfa/disable", dependencies=READ)
def mfa_disable(b: DisableIn, request: Request, db=Depends(get_db), user: User = Depends(current_user)):
    u = db.get(User, user.id)
    if not u.mfa_enabled: raise HTTPException(409, "Two-factor authentication is not on")
    if u.role == "admin" and get_setting(db, "require_mfa_admins", False): raise HTTPException(409, "Two-factor authentication is required for admins")
    if not verify_password(b.password, u.password_hash) or not _accept_code(db, u, b.code): raise HTTPException(403, "Password or code is incorrect")
    _clear_mfa(db, u); _audit(db, u, "mfa_disabled", request, u.email); db.commit(); return _session(u)

@router.post("/users/{uid}/mfa/reset", dependencies=ADMIN)
def admin_reset_mfa(uid: int, db=Depends(get_db)):
    u = db.get(User, uid)
    if not u: raise HTTPException(404)
    _clear_mfa(db, u); db.commit(); return {"id": uid, "mfa_enabled": False}

class SecurityIn(BaseModel): require_mfa_admins: bool

@router.get("/admin/security", dependencies=ADMIN)
def get_security(db=Depends(get_db)):
    return {"require_mfa_admins": bool(get_setting(db, "require_mfa_admins", False)), "admins_without_mfa": db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True), User.mfa_enabled.is_(False))) or 0}

@router.put("/admin/security", dependencies=ADMIN)
def put_security(b: SecurityIn, db=Depends(get_db), user: User = Depends(current_user)):
    if b.require_mfa_admins and not user.mfa_enabled: raise HTTPException(409, "Turn on two-factor for your own account first, or you would lock yourself out")
    set_setting(db, "require_mfa_admins", b.require_mfa_admins, user.id); return get_security(db)
