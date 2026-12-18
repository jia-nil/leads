"""Admin tasks without exposing an HTTP endpoint:
  python -m app.cli create-admin you@example.com    (password from ADMIN_PASSWORD or a prompt)
  python -m app.cli reset-mfa you@example.com        turns off two-factor for a locked-out user (run on the server)
  python -m app.cli check-enrichment <linkedin url>   asks the data vendor about ONE profile (spends a credit if it matches) and prints what it would fill in; saves nothing
  python -m app.cli check-provider ["query"]         sends ONE real search with the active provider (may cost money) and reports the result
  python -m app.cli route-hot                        applies hot-list routing now (score >= HOT_LIST_THRESHOLD, verified, not opted out) and prints what it did
  python -m app.cli check-session                    validates LINKEDIN_COOKIES against LinkedIn without running a search
"""
import getpass, os, sys
from sqlalchemy import select
from .db import SessionLocal
from .models import User
from .security import hash_password

def create_admin(email: str, password: str, session_factory=SessionLocal) -> str:
    email = email.strip().lower()
    if "@" not in email or len(password) < 10: raise ValueError("A valid email and a password of 10+ characters are required")
    with session_factory() as s:
        if s.scalar(select(User.id).where(User.email == email)): raise ValueError("That user already exists; reset the password from Administration instead")
        s.add(User(email=email, password_hash=hash_password(password), role="admin")); s.commit()
    return email

def check_provider(query: str | None = None) -> int:
    import asyncio
    from . import cache
    q = query or 'site:linkedin.com/in/ "Indian" "student" "University of Toronto"'
    p = cache.build_provider(SessionLocal)
    print(f"Provider: {p.name} (monthly limit: {p.limit or 'none'}). Sending one search; paid providers may charge for it.")
    try: hits = asyncio.run(p.search(q))
    except Exception as e: print("FAILED:", str(e)[:200]); return 1
    print(f"OK: {len(hits)} results")
    for h in hits[:3]: print(" -", h.title[:70], "|", h.url)
    return 0

def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "create-admin":
        try: print("Created admin", create_admin(argv[1], os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Password: ")))
        except ValueError as e: print("Error:", e); return 1
        return 0
    if len(argv) == 2 and argv[0] == "reset-mfa":
        from sqlalchemy import select as sel, update as upd
        from .models import MfaRecoveryCode
        with SessionLocal() as s:
            u = s.scalar(sel(User).where(User.email == argv[1].strip().lower()))
            if not u: print("No such user"); return 1
            u.mfa_enabled, u.mfa_secret_enc, u.mfa_last_step, u.token_version = False, None, None, (u.token_version or 0) + 1
            s.execute(MfaRecoveryCode.__table__.delete().where(MfaRecoveryCode.user_id == u.id)); s.commit()
        print("Two-factor authentication turned off for", argv[1]); return 0
    if len(argv) == 2 and argv[0] == "check-enrichment":
        import asyncio, json
        from .enrichment_pdl import get_enricher
        e = get_enricher()
        if not e: print("Set PDL_API_KEY first."); return 1
        try: r = asyncio.run(e.enrich(argv[1]))
        except Exception as ex: print("FAILED:", str(ex)[:200]); return 1
        print("No confident match (nothing charged)." if not r.matched else f"Match likelihood {r.likelihood}/10. Would fill:\n" + json.dumps({k: v.value for k, v in r.fields.items()}, indent=2, default=str)[:1800]); return 0
    if argv[:1] == ["check-provider"] and len(argv) <= 2: return check_provider(argv[1] if len(argv) == 2 else None)
    if argv[:1] == ["route-hot"]:
        from .routing import route_hot_profiles
        with SessionLocal() as s: r = route_hot_profiles(s); s.commit()
        print(r); return 0
    if argv[:1] == ["check-session"]:
        import asyncio
        from .providers import LinkedInSessionProvider
        import os
        if not os.environ.get("LINKEDIN_COOKIES"): print("Set LINKEDIN_COOKIES first."); return 1
        ok = asyncio.run(LinkedInSessionProvider(os.environ["LINKEDIN_COOKIES"]).healthy())
        print("Session OK: cookies are accepted by LinkedIn." if ok else
              "Session REJECTED: cookies expired, checkpoint pending, or account restricted. Log in via browser and re-copy.")
        return 0 if ok else 1
    print(__doc__); return 2

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
