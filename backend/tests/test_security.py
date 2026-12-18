import hashlib, re, time
import pyotp, pytest
from datetime import timedelta
from fastapi.testclient import TestClient
from sqlalchemy import select
from app import mailer, mfa
from app.db import SessionLocal
from app.models import AuditLog, EmailOutbox, MfaRecoveryCode, PasswordReset, User, now
from app.schedules import aware

PW = "sec-test-pass-123"
def mkuser(api, email, role="recruiter", password=PW):
    api.post("/api/users", json={"email": email, "password": password, "role": role})
def login(email, password=PW, app=None):
    from app.main import app as a
    return TestClient(a).post("/api/auth/login", json={"email": email, "password": password})
def client(token):
    from app.main import app
    c = TestClient(app); c.headers["Authorization"] = f"Bearer {token}"; return c
def user_row(email):
    with SessionLocal() as s: return s.scalar(select(User).where(User.email == email))
def enrol(email, password=PW):
    """Signs in, turns two-factor on; returns (client, totp, recovery_codes)."""
    c = client(login(email, password).json()["token"]); secret = c.post("/api/me/mfa/setup").json()["secret"]; totp = pyotp.TOTP(secret)
    r = c.post("/api/me/mfa/enable", json={"code": totp.now()}).json(); return client(r["token"]), totp, r["recovery_codes"]

def test_totp_window_replay_and_bad_input():
    s = mfa.new_secret(); t = pyotp.TOTP(s); step = int(time.time() // 30)
    assert mfa.verify_totp(s, t.now(), None) == step
    assert mfa.verify_totp(s, t.now(), step) is None                                                    # replay of the same step
    assert mfa.verify_totp(s, t.at((step - 1) * 30), None) == step - 1 and mfa.verify_totp(s, t.at((step + 1) * 30), None) == step + 1   # one step of clock drift either way
    assert mfa.verify_totp(s, t.at((step - 3) * 30), None) is None and mfa.verify_totp(s, "12345", None) is None and mfa.verify_totp(s, "abcdef", None) is None
    assert mfa.verify_totp(s, " " + t.now()[:3] + " " + t.now()[3:], None) == step                     # spaces from copy-paste are fine
    assert mfa.decrypt(mfa.encrypt(s)) == s and s not in mfa.encrypt(s)

def test_enrolment_login_replay_recovery_and_lockout(api):
    mkuser(api, "mfa1@x.io"); c, totp, codes = enrol("mfa1@x.io")
    assert len(codes) == 10 and c.get("/api/auth/me").json()["mfa_enabled"] is True
    with SessionLocal() as s:
        u = s.scalar(select(User).where(User.email == "mfa1@x.io"))
        assert u.mfa_secret_enc and u.mfa_secret_enc != totp.secret and totp.secret not in u.mfa_secret_enc            # secret is encrypted at rest
        assert all(len(r.code_hash) == 64 and r.code_hash not in codes for r in s.scalars(select(MfaRecoveryCode)).all())  # codes are stored hashed
    r = login("mfa1@x.io").json(); assert r["mfa_required"] and "token" not in r
    assert client(r["mfa_token"]).get("/api/stats").status_code == 401                                              # a half-finished sign-in is not a session
    from app.main import app; anon = TestClient(app)
    step = int(time.time() // 30); code = totp.at((step + 1) * 30)                                                    # a fresh step, not yet used at enrolment
    ok = anon.post("/api/auth/login/mfa", json={"mfa_token": r["mfa_token"], "code": code}); assert ok.status_code == 200 and client(ok.json()["token"]).get("/api/stats").status_code == 200
    assert anon.post("/api/auth/login/mfa", json={"mfa_token": r["mfa_token"], "code": code}).status_code == 401      # same code cannot be replayed
    r2 = login("mfa1@x.io").json()
    assert anon.post("/api/auth/login/mfa", json={"mfa_token": r2["mfa_token"], "code": codes[0]}).status_code == 200  # recovery code works...
    assert anon.post("/api/auth/login/mfa", json={"mfa_token": r2["mfa_token"], "code": codes[0]}).status_code == 401  # ...once
    assert client(r2["mfa_token"] + "x").get("/api/auth/me").status_code == 401
    r3 = login("mfa1@x.io").json(); bad = [anon.post("/api/auth/login/mfa", json={"mfa_token": r3["mfa_token"], "code": "000000"}).status_code for _ in range(6)]
    assert bad == [401, 401, 401, 429, 429, 429]                                                                    # two earlier failures count: the fifth failure in 15 minutes locks it

def test_disable_needs_password_and_code_and_ends_other_sessions(api):
    mkuser(api, "mfa2@x.io"); c, totp, codes = enrol("mfa2@x.io"); old_token = c.headers["Authorization"]
    assert c.post("/api/me/mfa/disable", json={"password": "wrong-password-1", "code": codes[0]}).status_code == 403
    assert c.post("/api/me/mfa/disable", json={"password": PW, "code": "000000"}).status_code == 403
    r = c.post("/api/me/mfa/disable", json={"password": PW, "code": codes[1]}); assert r.status_code == 200
    assert client(r.json()["token"]).get("/api/auth/me").json()["mfa_enabled"] is False and "token" in login("mfa2@x.io").json()
    assert TestClient(c.app).get("/api/stats", headers={"Authorization": old_token}).status_code == 401              # the pre-change session ended
    with SessionLocal() as s: assert s.query(MfaRecoveryCode).filter_by(user_id=user_row("mfa2@x.io").id).count() == 0

def test_enable_rejects_a_wrong_code_and_setup_twice(api):
    mkuser(api, "mfa3@x.io"); c = client(login("mfa3@x.io").json()["token"]); c.post("/api/me/mfa/setup")
    assert c.post("/api/me/mfa/enable", json={"code": "000000"}).status_code == 422 and c.get("/api/me/mfa").json()["enabled"] is False
    assert login("mfa3@x.io").json().get("token")                                                                  # a pending (unconfirmed) setup does not lock the user out
    c2, _, _ = enrol("mfa3@x.io"); assert c2.post("/api/me/mfa/setup").status_code == 409

def test_admin_and_cli_can_recover_a_locked_out_user(api):
    from app import cli
    mkuser(api, "mfa4@x.io"); enrol("mfa4@x.io"); uid = user_row("mfa4@x.io").id
    assert api.post(f"/api/users/{uid}/mfa/reset").status_code == 200 and login("mfa4@x.io").json().get("token")
    enrol("mfa4@x.io"); assert cli.main(["reset-mfa", "mfa4@x.io"]) == 0 and login("mfa4@x.io").json().get("token") and cli.main(["reset-mfa", "nobody@x.io"]) == 1
    assert any(a.action.startswith("POST /api/users") and "mfa/reset" in a.action for a in SessionLocal().scalars(select(AuditLog)))

def test_requiring_mfa_for_admins_blocks_everything_except_setup(api):
    mkuser(api, "adm2@x.io", "admin"); tok = login("adm2@x.io").json()["token"]; a2 = client(tok)
    assert api.put("/api/admin/security", json={"require_mfa_admins": True}).status_code == 409                       # an admin without MFA may not switch it on
    a2m, totp, _ = enrol("adm2@x.io")
    try:
        assert a2m.put("/api/admin/security", json={"require_mfa_admins": True}).json()["require_mfa_admins"] is True
        assert api.get("/api/stats").status_code == 403 and api.get("/api/stats").json()["detail"] == "MFA_SETUP_REQUIRED"      # the shared admin has no MFA
        me = api.get("/api/auth/me"); assert me.status_code == 200 and me.json()["mfa_setup_required"] is True       # but can still reach the setup screens
        assert api.get("/api/me/mfa").status_code == 200
        assert a2m.get("/api/stats").status_code == 200 and a2m.post("/api/me/mfa/disable", json={"password": PW, "code": totp.at((int(time.time() // 30) + 1) * 30)}).status_code == 409
        a2m.post("/api/users", json={"email": "rec-ok@x.io", "password": PW, "role": "recruiter"}); assert client(login("rec-ok@x.io").json()["token"]).get("/api/stats").status_code == 200     # only admins are affected
    finally:
        a2m.put("/api/admin/security", json={"require_mfa_admins": False})
    assert api.get("/api/stats").status_code == 200

def _smtp_capture(monkeypatch):
    sent = []; monkeypatch.setattr(mailer, "_deliver", lambda to, subject, body: sent.append((to, subject, body)))
    for k, v in dict(SMTP_HOST="mail.test", APP_URL="https://finder.example.test").items(): monkeypatch.setenv(k, v)
    return sent
def outbox(): 
    with SessionLocal() as s: return s.scalars(select(EmailOutbox).order_by(EmailOutbox.id)).all()
import asyncio

def test_password_reset_is_private_single_use_and_ends_old_sessions(api, monkeypatch):
    sent = _smtp_capture(monkeypatch); mkuser(api, "reset1@x.io"); old = login("reset1@x.io").json()["token"]
    before = len(outbox())
    for email in ("nobody@x.io", "reset1@x.io"):
        r = api.post("/api/auth/forgot-password", json={"email": email}); assert r.status_code == 200 and "If that account exists" in r.json()["message"]   # identical answer
    assert len(outbox()) == before + 1                                                                              # only the real account got mail
    asyncio.run(mailer.send_pending(SessionLocal))
    to, subject, body = sent[-1]; token = re.search(r"#/reset\?token=([\w-]+)", body).group(1)
    assert to == "reset1@x.io" and body.count("https://finder.example.test/#/reset") == 1
    with SessionLocal() as s:
        row = s.scalar(select(PasswordReset).where(PasswordReset.token_hash == hashlib.sha256(token.encode()).hexdigest())); assert row and token not in row.token_hash
        assert s.scalar(select(EmailOutbox).where(EmailOutbox.kind == "security").order_by(EmailOutbox.id.desc())).body == ""   # link scrubbed after delivery
    assert api.post("/api/auth/reset-password", json={"token": token, "password": "short"}).status_code == 422
    assert api.post("/api/auth/reset-password", json={"token": "not-a-token", "password": "a-new-password-1"}).status_code == 400
    assert api.post("/api/auth/reset-password", json={"token": token, "password": "a-new-password-1"}).status_code == 200
    assert login("reset1@x.io").status_code == 401 and login("reset1@x.io", "a-new-password-1").status_code == 200
    assert api.post("/api/auth/reset-password", json={"token": token, "password": "another-password-2"}).status_code == 400   # single use
    assert TestClient(api.app).get("/api/stats", headers={"Authorization": f"Bearer {old}"}).status_code == 401       # old session ended

def test_reset_links_expire_are_rate_limited_and_skip_disabled_accounts(api, monkeypatch):
    _smtp_capture(monkeypatch); mkuser(api, "reset2@x.io"); n = len(outbox())
    for _ in range(5): api.post("/api/auth/forgot-password", json={"email": "reset2@x.io"})
    assert len(outbox()) == n + 3                                                                                   # at most three links per hour
    with SessionLocal() as s:
        for r in s.scalars(select(PasswordReset).where(PasswordReset.user_id == user_row("reset2@x.io").id)): r.expires_at = now() - timedelta(minutes=1)
        s.commit()
    mkuser(api, "reset3@x.io"); uid = user_row("reset3@x.io").id; api.patch(f"/api/users/{uid}/deactivate"); n = len(outbox())
    api.post("/api/auth/forgot-password", json={"email": "reset3@x.io"}); assert len(outbox()) == n                  # disabled account: no email
    monkeypatch.delenv("APP_URL"); mkuser(api, "reset4@x.io"); n = len(outbox()); api.post("/api/auth/forgot-password", json={"email": "reset4@x.io"}); assert len(outbox()) == n   # no APP_URL: no broken link emailed

def test_expired_token_is_refused(api, monkeypatch):
    sent = _smtp_capture(monkeypatch); mkuser(api, "reset5@x.io"); api.post("/api/auth/forgot-password", json={"email": "reset5@x.io"}); asyncio.run(mailer.send_pending(SessionLocal))
    token = re.search(r"token=([\w-]+)", sent[-1][2]).group(1)
    with SessionLocal() as s:
        for r in s.scalars(select(PasswordReset).where(PasswordReset.user_id == user_row("reset5@x.io").id)): r.expires_at = now() - timedelta(minutes=1)
        s.commit()
    assert api.post("/api/auth/reset-password", json={"token": token, "password": "a-new-password-1"}).status_code == 400

def test_changing_your_password_needs_the_old_one_and_ends_other_sessions(api):
    mkuser(api, "chg@x.io"); first = login("chg@x.io").json()["token"]; c = client(first)
    assert c.post("/api/me/password", json={"current_password": "wrong-password-1", "new_password": "a-new-password-1"}).status_code == 403
    assert c.post("/api/me/password", json={"current_password": PW, "new_password": "short"}).status_code == 422
    r = c.post("/api/me/password", json={"current_password": PW, "new_password": "a-new-password-1"}); assert r.status_code == 200
    assert client(r.json()["token"]).get("/api/stats").status_code == 200 and c.get("/api/stats").status_code == 401
    assert login("chg@x.io", "a-new-password-1").status_code == 200
