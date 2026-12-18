import asyncio, os, socket
import pytest
from aiosmtpd.controller import Controller
from sqlalchemy import select
from app import mailer
from app.db import SessionLocal
from app.models import EmailOutbox, User, now
from app.notify import notify
from app.schedules import aware

class Inbox:
    def __init__(self): self.messages = []
    async def handle_DATA(self, server, session, envelope):
        self.messages.append(envelope); return "250 OK"

@pytest.fixture
def smtp(monkeypatch):
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    inbox = Inbox(); c = Controller(inbox, hostname="127.0.0.1", port=port); c.start()
    for k, v in dict(SMTP_HOST="127.0.0.1", SMTP_PORT=str(port), SMTP_TLS="none", SMTP_FROM="finder@example.test", APP_URL="https://finder.example.test").items(): monkeypatch.setenv(k, v)
    yield inbox
    c.stop()

def uid(api, email="admin@x.io"):
    with SessionLocal() as s: return s.scalar(select(User.id).where(User.email == email))
def send(): return asyncio.run(mailer.send_pending(SessionLocal))
def clear():
    with SessionLocal() as s:
        for r in s.scalars(select(EmailOutbox)): s.delete(r)
        s.commit()

def test_notification_becomes_a_real_email_with_a_working_link(api, smtp):
    clear(); me = uid(api)
    with SessionLocal() as s: notify(s, me, "new_profiles", "Discovery “UK CS” found 4 new profiles", "1 updated, 3 duplicates skipped.", "#/profiles"); s.commit()
    assert send() == {"sent": 1, "retry": 0, "failed": 0} and len(smtp.messages) == 1
    m = smtp.messages[0]; text = m.content.decode()
    assert m.rcpt_tos == ["admin@x.io"] and m.mail_from == "finder@example.test" and "found 4 new profiles" in text and "https://finder.example.test/#/profiles" in text and "1 updated" in text
    assert send()["sent"] == 0                                                                                         # already delivered, never repeated

def test_sensitive_notifications_email_only_the_title(api, smtp):
    clear()
    with SessionLocal() as s: notify(s, uid(api), "deletion_request", "Deletion request awaiting approval", "Candidate Jane Doe asked to be erased after the Acme interview", "#/settings"); s.commit()
    send(); text = smtp.messages[-1].content.decode()
    assert "Deletion request awaiting approval" in text and "Jane Doe" not in text and "Acme" not in text

def test_headers_cannot_be_injected_through_a_title(api, smtp):
    clear()
    with SessionLocal() as s: notify(s, uid(api), "x", "Hello\r\nBcc: attacker@evil.test\r\nX-Evil: 1", "body", None); s.commit()
    send(); m = smtp.messages[-1]
    assert m.rcpt_tos == ["admin@x.io"] and "attacker@evil.test" not in str(m.rcpt_tos) and "\nBcc:" not in m.content.decode().split("\n\n")[0]

def test_preferences_and_unconfigured_smtp(api, smtp, monkeypatch):
    clear(); me = uid(api)
    assert api.get("/api/me/preferences").json() == {"email_notifications": True, "email_configured": True}
    api.put("/api/me/preferences", json={"email_notifications": False})
    with SessionLocal() as s: notify(s, me, "x", "muted", None, None); s.commit()
    assert send()["sent"] == 0 and not smtp.messages                                                                   # opted out of email, still gets the in-app notification
    assert any(n["title"] == "muted" for n in api.get("/api/notifications").json()["items"])
    api.put("/api/me/preferences", json={"email_notifications": True})
    monkeypatch.delenv("SMTP_HOST")
    with SessionLocal() as s: notify(s, me, "x", "no smtp", None, None); s.commit()
    with SessionLocal() as s: assert s.query(EmailOutbox).count() == 0                                                  # email off: nothing queued
    assert api.get("/api/me/preferences").json()["email_configured"] is False and api.post("/api/me/test-email").status_code == 409

def test_outage_retries_with_backoff_then_gives_up_without_losing_the_message(api, monkeypatch):
    clear(); me = uid(api)
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1"); monkeypatch.setenv("SMTP_PORT", "1"); monkeypatch.setenv("SMTP_TLS", "none"); monkeypatch.setenv("SMTP_PASSWORD", "hunter2-secret")
    with SessionLocal() as s: notify(s, me, "x", "during an outage", None, None); s.commit()
    assert send() == {"sent": 0, "retry": 1, "failed": 0}
    with SessionLocal() as s:
        r = s.scalar(select(EmailOutbox)); assert r.status == "pending" and r.attempts == 1 and aware(r.next_attempt_at) > now() and "hunter2" not in (r.last_error or "")
        assert send()["retry"] == 0                                                                                      # backing off: not retried yet
        for n in range(4): r.next_attempt_at = now(); s.commit(); send(); s.refresh(r)
        assert r.status == "failed" and r.attempts == 5
    status = api.get("/api/admin/email").json(); assert status["failed"] >= 1 and status["last_error"] and "hunter2" not in status["last_error"]

def test_test_email_button_end_to_end(api, smtp):
    clear(); r = api.post("/api/me/test-email"); assert r.status_code == 200 and r.json()["sent_to"] == "admin@x.io" and len(smtp.messages) == 1
    s = api.get("/api/admin/email").json(); assert s["configured"] and s["sent_24h"] >= 1 and s["host"] == "127.0.0.1"
