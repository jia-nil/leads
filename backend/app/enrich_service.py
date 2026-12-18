"""Runs vendor enrichment over profiles with the guard rails: lawful basis recorded, opted-out and withdrawn-consent candidates skipped, no repeat charges, monthly budget."""
import asyncio
from datetime import timedelta
from sqlalchemy import func, select
from .enrichment_pdl import get_enricher
from .models import ApiUsageRecord, AuditLog, Profile, ProfileSource, now
from .profiles import SCORED, merge_fields
from .providers import ProviderError
from .routes_crm import consent_status
from .settings_store import provider_conf

REPEAT_DAYS = 30

def _used(db) -> int:
    month = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return db.scalar(select(func.count()).select_from(ApiUsageRecord).where(ApiUsageRecord.provider == "pdl", ApiUsageRecord.status == "ok", ApiUsageRecord.created_at >= month)) or 0

def status(db) -> dict:
    conf = provider_conf(db, "pdl"); e = get_enricher()
    return {"provider": "pdl", "configured": e is not None, "monthly_limit": conf["monthly_limit"], "cost_per_match": conf["cost_per_search"], "used_this_month": _used(db), "repeat_days": REPEAT_DAYS}

def enrich_profiles(db, user_id: int, ids: list[int], lawful_basis: str, force: bool = False, provider=None, progress=None) -> dict:
    provider = provider or get_enricher()
    if provider is None: raise ValueError("No enrichment provider is configured (set PDL_API_KEY).")
    conf = provider_conf(db, "pdl"); results, counts = [], {}
    def done(pid, outcome, **extra):
        results.append({"id": pid, "outcome": outcome, **extra}); counts[outcome] = counts.get(outcome, 0) + 1
        if progress: progress(len(results), len(ids))
    async def run():
        stop = None
        for pid in ids:
            if stop: done(pid, "not_run", reason=stop); continue
            p = db.get(Profile, pid)
            if not p: done(pid, "not_found"); continue
            if p.opted_out: done(pid, "skipped_opted_out"); continue
            if consent_status(db, pid) == "withdrawn": done(pid, "skipped_consent_withdrawn"); continue
            if not force and db.scalar(select(ProfileSource.id).where(ProfileSource.profile_id == pid, ProfileSource.provider == "pdl", ProfileSource.discovered_at >= now() - timedelta(days=REPEAT_DAYS))):
                done(pid, "skipped_recent"); continue
            if conf["monthly_limit"] and _used(db) >= conf["monthly_limit"]: stop = "The monthly enrichment budget is used up."; done(pid, "budget_reached"); continue
            try: res = await provider.enrich(p.url, {k: getattr(p, k) for k in SCORED})
            except ProviderError as e:
                db.add(ApiUsageRecord(provider="pdl", query=f"profile:{pid}", status="error", cost=0)); db.commit()
                done(pid, "error", message=str(e))
                if not e.retryable: stop = str(e)
                continue
            db.add(ApiUsageRecord(provider="pdl", query=f"profile:{pid}", status="ok" if res.matched else "nomatch", cost=conf["cost_per_search"] if res.matched else 0))
            if not res.matched: db.commit(); done(pid, "no_match"); continue
            changed = merge_fields(db, p, res.fields)
            db.add(ProfileSource(profile_id=pid, provider="pdl", source_url="vendor:pdl", title=f"Lawful basis: {lawful_basis}"[:300], snippet=f"match likelihood {res.likelihood}/10"))
            db.commit(); done(pid, "enriched", fields=sorted(changed), likelihood=res.likelihood)
    asyncio.run(run())
    db.add(AuditLog(user_id=user_id, action="vendor enrichment", target=f"pdl: {len(ids)} profiles, basis: {lawful_basis[:120]}"[:255])); db.commit()
    return {"summary": counts, "results": results[:500]}
