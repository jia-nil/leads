"""Backup health, read from the status files the backup service writes into the shared backup volume (BACKUP_DIR)."""
import json, os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from sqlalchemy import func, select
from .models import User, now
from .notify import notify_admins

def read_status(d: str | None = None) -> dict | None:
    d = d or os.environ.get("BACKUP_DIR")
    if not d: return None
    def load(name):
        try: return json.loads((Path(d) / name).read_text())
        except Exception: return None
    files = sorted(Path(d).glob("*.dump*")) if Path(d).is_dir() else []
    files = [f for f in files if not f.name.endswith(".manifest")]
    oldest = min((datetime.fromtimestamp(f.stat().st_mtime, timezone.utc) for f in files), default=None)
    return {"backup": load("status-backup.json"), "restore": load("status-restore.json"), "oldest_backup_at": oldest, "count": len(files)}

def _t(s: str) -> datetime: return datetime.fromisoformat(s.replace("Z", "+00:00"))

def assess(st: dict | None, at: datetime | None = None) -> dict:
    at = at or now()
    if st is None: return {"state": "not_configured", "message": "Backups are not configured on this server."}
    b, r = st["backup"], st["restore"]
    if not b: return {"state": "never", "message": "No backup has completed yet."}
    if not b.get("ok"): return {"state": "backup_failed", "message": f"The last backup failed: {b.get('error', 'unknown error')}"}
    if at - _t(b["at"]) > timedelta(hours=36): return {"state": "stale", "message": f"The newest backup is from {b['at'][:16].replace('T', ' ')} UTC, more than 36 hours ago."}
    if r and not r.get("ok"): return {"state": "restore_failed", "message": f"The last restore test FAILED, so the backups may not be usable: {r.get('error', 'unknown error')}"}
    if r and at - _t(r["at"]) > timedelta(days=10): return {"state": "restore_stale", "message": "Backups are being made, but no restore test has passed in over 10 days."}
    if not r:
        oldest = st.get("oldest_backup_at")
        if oldest and at - oldest > timedelta(days=8): return {"state": "restore_stale", "message": "Backups are being made, but a restore test has never run."}
        return {"state": "untested", "message": "Backups are running. The first weekly restore test has not run yet."}
    return {"state": "ok", "message": f"Last backup {b['at'][:16].replace('T', ' ')} UTC; last restore test passed {r['at'][:10]}."}

ALERT = {"backup_failed", "stale", "restore_failed", "restore_stale", "never"}

def check_backups(db) -> str:
    """Daily: tells admins when backups are failing, stale, or have never been proven restorable (one alert per problem per day)."""
    a = assess(read_status())
    if a["state"] in ALERT:
        first = db.scalar(select(func.min(User.created_at)))
        young = first is not None and (first if first.tzinfo else first.replace(tzinfo=timezone.utc)) > now() - timedelta(days=2)
        if not (a["state"] == "never" and young):                 # a brand-new install has not had time to make a first backup
            notify_admins(db, "backup", "Backup problem needs attention", a["message"], "#/settings", f"backup:{a['state']}:{now():%Y-%m-%d}")
    return a["state"]
