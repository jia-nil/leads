"""Wraps any provider with result caching, monthly budget enforcement and usage records."""
import hashlib, os
from datetime import timedelta, timezone
from sqlalchemy import func, select
from .models import ApiUsageRecord, SearchCache, now
from .providers import ProviderError, SearchHit, get_provider
from .settings_store import get_setting

class CachedProvider:
    def __init__(self, inner, session_factory, ttl_days=None, monthly_limit=None, cost=None):
        self.inner, self.sf, self.name = inner, session_factory, inner.name
        self.ttl = timedelta(days=ttl_days if ttl_days is not None else int(os.environ.get("CACHE_TTL_DAYS", 7)))
        env = self.name.upper()
        self.limit = monthly_limit if monthly_limit is not None else int(os.environ.get(f"{env}_MONTHLY_LIMIT", 0))  # 0 = unlimited
        self.cost = cost if cost is not None else float(os.environ.get(f"{env}_COST_PER_SEARCH", 0))
        # live LinkedIn traffic also has a hard per-day ceiling (UTC day); other providers have none unless <NAME>_DAILY_LIMIT is set
        self.daily_limit = int(os.environ.get(f"{env}_DAILY_LIMIT", 40 if self.name == "linkedin_session" else 0))

    def _usage(self, s, query, page, hit, status, cost=0.0):
        s.add(ApiUsageRecord(provider=self.name, query=query[:500], page=page, cache_hit=hit, status=status, cost=cost)); s.commit()

    async def search(self, query, page=1):
        key = hashlib.sha256(f"{self.name}|{query}|{page}".encode()).hexdigest()
        with self.sf() as s:
            c = s.scalar(select(SearchCache).where(SearchCache.key == key))
            if c:
                created = c.created_at if c.created_at.tzinfo else c.created_at.replace(tzinfo=timezone.utc)
                if now() - created < self.ttl:
                    self._usage(s, query, page, True, "ok"); return [SearchHit(**h) for h in c.payload]
            halt = get_setting(s, f"provider_halt:{self.name}", None)
            if halt: raise ProviderError(f"{self.name} is halted after a safety stop ({halt.get('reason', '')[:120]}). An admin must resume it in Administration.", retryable=False, hard_stop=True)
            if self.daily_limit:
                day = now().replace(hour=0, minute=0, second=0, microsecond=0)
                today = s.scalar(select(func.count()).select_from(ApiUsageRecord).where(
                    ApiUsageRecord.provider == self.name, ApiUsageRecord.cache_hit.is_(False), ApiUsageRecord.created_at >= day)) or 0
                if today >= self.daily_limit: raise ProviderError(f"{self.name} daily limit of {self.daily_limit} requests reached; it resumes tomorrow (UTC).", retryable=False, hard_stop=True)
            if self.limit:
                month = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
                used = s.scalar(select(func.count()).select_from(ApiUsageRecord).where(
                    ApiUsageRecord.provider == self.name, ApiUsageRecord.cache_hit.is_(False), ApiUsageRecord.created_at >= month)) or 0
                if used >= self.limit: raise ProviderError(f"{self.name} monthly budget of {self.limit} searches reached", retryable=False)
        try:
            hits = await self.inner.search(query, page)
        except ProviderError:
            with self.sf() as s: self._usage(s, query, page, False, "error")
            raise
        with self.sf() as s:
            payload = [h.__dict__ for h in hits]
            row = s.scalar(select(SearchCache).where(SearchCache.key == key))
            if row: row.payload, row.created_at = payload, now()
            else: s.add(SearchCache(key=key, provider=self.name, query=query[:500], page=page, payload=payload))
            self._usage(s, query, page, False, "ok", self.cost)
        return hits

def build_provider(session_factory, ttl_days=None, name=None):
    """name overrides the active provider (a schedule can run on a secondary provider such as SerpAPI)."""
    from .providers import make_provider
    from .settings_store import provider_conf
    with session_factory() as s:
        name = name or get_setting(s, "search_provider"); conf = provider_conf(s, name)
    return CachedProvider(make_provider(name), session_factory, ttl_days=ttl_days, monthly_limit=conf["monthly_limit"], cost=conf["cost_per_search"])
