"""Scheduled emails through the existing outbox. Titles and counts only: never candidate names or task text (same rule as notifications).

  * Task digest: every day after TASK_DIGEST_HOUR (default 08) each user with open tasks due today or overdue gets one notification/email.
  * Leads digest: every day after LEADS_DIGEST_HOUR (default 18), plus a weekly one on Monday, to LEADS_DIGEST_EMAILS (comma separated).
Times use DIGEST_TIMEZONE (default UTC). A run is claimed with a unique settings row, so several workers can never send it twice,
and a tick that arrives late still sends the same day's digest once.
"""
import logging, os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import String, cast, func, select
from sqlalchemy.exc import IntegrityError
from .analytics import overview
from .mailer import email_enabled, queue_email
from .models import AppSetting, Profile, Task, User, now
from .notify import notify
from .routing import hot_threshold

log = logging.getLogger("digests")

def _tz(): return ZoneInfo(os.environ.get("DIGEST_TIMEZONE", "UTC"))
def _hour(name, default): return int(os.environ.get(name, default))

def _claim(sf, key: str) -> bool:
    with sf() as s:
        s.add(AppSetting(key=key, value=now().isoformat()))
        try: s.commit(); return True
        except IntegrityError: s.rollback(); return False

def send_task_digests(sf, today: date) -> int:
    n = 0
    with sf() as s:
        due = s.execute(select(Task.assigned_to, Task.due_date).where(Task.done.is_(False), Task.due_date <= today)).all()
        by_user: dict[int, list[date]] = {}
        for uid, d in due: by_user.setdefault(uid, []).append(d)
        for uid, ds in by_user.items():
            u = s.get(User, uid)
            if not u or not u.is_active: continue
            today_n, late_n = sum(d == today for d in ds), sum(d < today for d in ds)
            title = f"{today_n} follow-up{'s' if today_n != 1 else ''} due today" + (f", {late_n} overdue" if late_n else "")
            if notify(s, uid, "task_digest", title, "Open the Tasks page to see them.", "#/tasks", f"taskdigest:{today:%Y-%m-%d}:{uid}"): n += 1
        s.commit()
    return n

def build_leads_digest(s, start: date, end: date, label: str) -> tuple[str, str]:
    o = overview(date_from=start, date_to=end, db=s)
    lo, hi = datetime.combine(start, time.min, tzinfo=_tz()), datetime.combine(end, time.max, tzinfo=_tz())
    thr = hot_threshold()
    cnt = lambda *w: s.scalar(select(func.count()).select_from(Profile).where(*w)) or 0
    new_hot = cnt(Profile.first_seen >= lo, Profile.first_seen <= hi, Profile.score >= thr)
    hot_total = cnt(Profile.score >= thr, Profile.opted_out.is_(False))
    enriched = cnt(Profile.updated_at >= lo, Profile.updated_at <= hi, cast(Profile.field_sources, String).like("%licensed_vendor%"))
    t, funnel = o["totals"], ", ".join(f"{x['name']} {x['value']}" for x in o["distributions"]["pipeline"])
    body = "\n".join([f"Leads digest ({label}): {start:%Y-%m-%d}" + (f" to {end:%Y-%m-%d}" if end != start else ""), "",
                      f"New leads: {t['unique_profiles']}", f"Hot leads (score >= {thr:g}): {new_hot} new, {hot_total} in total",
                      f"Verified by a person: {t['verified']}", f"High relevance: {t['high_relevance']}", f"Enriched by the data vendor (profiles updated in the period): {enriched}",
                      f"Funnel (profiles first seen in the period): {funnel}", f"Discovery: {t['queries_ok']} queries ok, {t['queries_failed']} failed"])
    return f"Leads digest: {label} {end:%Y-%m-%d}", body

def send_leads_digest(sf, kind: str, local: datetime) -> bool:
    to = [x.strip() for x in os.environ.get("LEADS_DIGEST_EMAILS", "").split(",") if x.strip()]
    if not to or not email_enabled(): return False
    d = local.date(); start = d if kind == "daily" else d - timedelta(days=6)
    if not _claim(sf, f"digest:{kind}:{d:%Y-%m-%d}"): return False
    with sf() as s:
        subject, body = build_leads_digest(s, start, d, kind)
        for addr in to: queue_email(s, addr, subject, body, "digest")
        s.commit()
    return True

def run_due(sf, at: datetime | None = None) -> dict:
    """Call every minute. `at` is injectable for tests."""
    local = (at or datetime.now(_tz())).astimezone(_tz()); out = {"tasks": 0, "daily": False, "weekly": False}
    if local.hour >= _hour("TASK_DIGEST_HOUR", 8) and _claim(sf, f"digest:tasks:{local:%Y-%m-%d}"): out["tasks"] = send_task_digests(sf, local.date())
    if local.hour >= _hour("LEADS_DIGEST_HOUR", 18):
        out["daily"] = send_leads_digest(sf, "daily", local)
        if local.weekday() == 0: out["weekly"] = send_leads_digest(sf, "weekly", local)
    return out
