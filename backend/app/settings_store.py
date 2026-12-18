import os
from .models import AppSetting

DEFAULTS = {"retention_days": lambda: int(os.environ.get("RETENTION_DAYS", 365)), "cache_retention_days": lambda: 30,
            "search_provider": lambda: os.environ.get("SEARCH_PROVIDER", "mock")}

def get_setting(s, key, default=None):
    cache = s.info.setdefault("settings", {})
    if key not in cache:
        row = s.get(AppSetting, key); cache[key] = row.value if row else None
    v = cache[key]
    if v is not None: return v
    return default if default is not None else (DEFAULTS[key]() if key in DEFAULTS else None)

def set_setting(s, key, value, user_id=None):
    row = s.get(AppSetting, key)
    if row: row.value, row.updated_by = value, user_id
    else: s.add(AppSetting(key=key, value=value, updated_by=user_id))
    s.commit(); s.info.pop("settings", None)

def provider_conf(s, name: str) -> dict:
    c = get_setting(s, f"provider:{name}", {}) or {}
    return {"monthly_limit": int(c.get("monthly_limit", os.environ.get(f"{name.upper()}_MONTHLY_LIMIT", 0))),
            "cost_per_search": float(c.get("cost_per_search", os.environ.get(f"{name.upper()}_COST_PER_SEARCH", 0)))}
