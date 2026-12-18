"""Outbound email: a database outbox, delivered over SMTP with retries. Configure with SMTP_* and APP_URL; without SMTP_HOST email is simply off."""
import asyncio, logging, os, smtplib, ssl
from datetime import timedelta
from email.message import EmailMessage
from sqlalchemy import select
from .models import EmailOutbox, now

log = logging.getLogger("mailer")
MAX_ATTEMPTS = 5
SENSITIVE = {"deletion_request"}   # these notification kinds email only the title: the body may describe a person

def email_enabled() -> bool: return bool(os.environ.get("SMTP_HOST"))
def clean(s, n=200) -> str: return " ".join(str(s).split())[:n]   # collapses CR/LF, so a subject can never inject extra headers

def queue_email(db, to: str, subject: str, body: str, kind="notification", user_id: int | None = None) -> bool:
    if not email_enabled(): return False
    db.add(EmailOutbox(user_id=user_id, to_email=clean(to, 255), subject=clean(subject), body=body, kind=kind)); return True

def compose(title: str, body: str | None, link: str | None, kind: str) -> str:
    base, lines = os.environ.get("APP_URL", "").rstrip("/"), [clean(title, 300)]
    if body and kind not in SENSITIVE: lines += ["", body]
    if link and base: lines += ["", f"Open: {base}/{link.lstrip('/')}"]
    return "\n".join(lines + ["", "You get these because email notifications are on in Settings > My preferences."])

def _deliver(to: str, subject: str, body: str):
    m = EmailMessage(); m["From"], m["To"], m["Subject"] = os.environ.get("SMTP_FROM", "no-reply@localhost"), to, subject; m.set_content(body)
    host, port, mode = os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", 587)), os.environ.get("SMTP_TLS", "starttls")
    ctx = ssl.create_default_context()
    with (smtplib.SMTP_SSL(host, port, timeout=20, context=ctx) if mode == "ssl" else smtplib.SMTP(host, port, timeout=20)) as s:
        if mode == "starttls": s.starttls(context=ctx)
        if os.environ.get("SMTP_USER"): s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
        s.send_message(m)

async def send_pending(sf, limit=50) -> dict:
    """Sends due emails; failures back off 2, 4, 8, 16 minutes and are marked failed after five attempts."""
    out = {"sent": 0, "retry": 0, "failed": 0}
    if not email_enabled(): return out
    with sf() as s:
        due = [(r.id, r.to_email, r.subject, r.body) for r in s.scalars(select(EmailOutbox).where(EmailOutbox.status == "pending", EmailOutbox.next_attempt_at <= now()).order_by(EmailOutbox.id).limit(limit))]
    for rid, to, subject, body in due:
        err = None
        try: await asyncio.to_thread(_deliver, to, subject, body)
        except Exception as e: err = f"{type(e).__name__}: {e}"[:300].replace(os.environ.get("SMTP_PASSWORD") or "\0", "***")
        with sf() as s:
            r = s.get(EmailOutbox, rid)
            if err is None:
                r.status, r.sent_at, r.last_error = "sent", now(), None
                if r.kind == "security": r.body = ""      # a reset link must not stay in the database once delivered
                out["sent"] += 1
            else:
                r.attempts += 1; r.last_error = err
                if r.attempts >= MAX_ATTEMPTS: r.status = "failed"; out["failed"] += 1; log.error("email %s failed permanently: %s", rid, err)
                else: r.next_attempt_at = now() + timedelta(minutes=2 ** r.attempts); out["retry"] += 1
            s.commit()
    return out
