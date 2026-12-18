from sqlalchemy import select
from .mailer import compose, queue_email
from .models import Notification, User

def notify(db, user_id: int, kind: str, title: str, body: str | None = None, link: str | None = None, dedupe_key: str | None = None) -> bool:
    if dedupe_key and db.scalar(select(Notification.id).where(Notification.dedupe_key == dedupe_key)): return False
    db.add(Notification(user_id=user_id, kind=kind, title=title[:200], body=body, link=link, dedupe_key=dedupe_key)); db.flush()
    u = db.get(User, user_id)
    if u and u.is_active and u.email_notifications: queue_email(db, u.email, title, compose(title, body, link, kind), "notification", u.id)
    return True

def notify_admins(db, kind, title, body=None, link=None, dedupe_key=None):
    for u in db.scalars(select(User).where(User.role == "admin", User.is_active.is_(True))):
        notify(db, u.id, kind, title, body, link, f"{dedupe_key}:{u.id}" if dedupe_key else None)
