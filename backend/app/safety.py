"""What happens when a provider hits a hard stop (throttle strikes, checkpoint/CAPTCHA, rejected session)."""
import logging
from sqlalchemy import select
from .models import CrawlJob, DiscoverySchedule, now
from .notify import notify_admins
from .settings_store import get_setting, set_setting

log = logging.getLogger("safety")

def halt_key(name: str) -> str: return f"provider_halt:{name}"

def pause_schedules_using(s, name: str) -> int:
    """Pauses every active schedule whose provider is `name` (its own override, else the active provider)."""
    active, n = get_setting(s, "search_provider"), 0
    for sch in s.scalars(select(DiscoverySchedule).where(DiscoverySchedule.status == "active")):
        if (sch.config.get("provider") or active) == name:
            sch.status, sch.config = "paused", {**sch.config, "halted": name}; n += 1
    return n

def handle_hard_stop(sf, provider: str, err: Exception, job_id: int | None = None):
    """Always: note it on the job. If the error asks for attention: block the provider, pause its schedules and tell the admins immediately."""
    msg, stamp = str(err)[:300], (str(job_id) if job_id else f"{now():%Y%m%d%H%M}")
    with sf() as s:
        job = s.get(CrawlJob, job_id) if job_id else None
        if job: job.log = [*job.log, f"HARD STOP ({provider}): {msg}"]
        if getattr(err, "alert", False):
            set_setting(s, halt_key(provider), {"at": now().isoformat(), "reason": msg})
            paused = pause_schedules_using(s, provider)
            notify_admins(s, "provider_halt", f"{provider} stopped for safety: crawling is paused",
                          f"{msg} {paused} schedule(s) were paused. Fix the cause, then resume in Administration.", "#/settings", f"halt:{provider}:{stamp}")
            log.error("provider %s hard stop: %s", provider, msg)
        s.commit()

def resume_provider(s, name: str) -> int:
    """Admin action: clears the halt and resumes the schedules it paused."""
    set_setting(s, halt_key(name), None); n = 0
    for sch in s.scalars(select(DiscoverySchedule).where(DiscoverySchedule.status == "paused")):
        if sch.config.get("halted") == name:
            sch.status, sch.next_run_at = "active", now(); sch.config = {k: v for k, v in sch.config.items() if k != "halted"}; n += 1
    s.commit(); return n
