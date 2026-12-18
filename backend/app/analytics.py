from collections import Counter
from datetime import date, datetime, time, timezone
from fastapi import APIRouter, Depends
from sqlalchemy import case, func, select
from .auth import READ
from .db import get_db
from .models import ApiUsageRecord, CrawlJobResult, Profile
from .routes_search import PIPELINE

router = APIRouter(prefix="/api")

@router.get("/analytics/overview", dependencies=READ)
def overview(date_from: date | None = None, date_to: date | None = None, db=Depends(get_db)):
    lo = datetime.combine(date_from, time.min, tzinfo=timezone.utc) if date_from else None
    hi = datetime.combine(date_to, time.max, tzinfo=timezone.utc) if date_to else None
    rng = lambda col: [c for c in ((col >= lo) if lo else None, (col <= hi) if hi else None) if c is not None]
    P = rng(Profile.first_seen)
    count = lambda *w: db.scalar(select(func.count()).select_from(Profile).where(*P, *w)) or 0
    top = lambda col, n=10: [{"name": k, "value": v} for k, v in db.execute(select(col, func.count()).where(col.is_not(None), *P).group_by(col).order_by(func.count().desc(), col).limit(n))]
    y, m = func.extract("year", Profile.first_seen), func.extract("month", Profile.first_seen)
    monthly = {f"{int(a):04d}-{int(b):02d}": c for a, b, c in db.execute(select(y, m, func.count()).where(*P).group_by(y, m).order_by(y, m))}
    bucket = case((Profile.score >= 80, 4), (Profile.score >= 60, 3), (Profile.score >= 40, 2), (Profile.score >= 20, 1), else_=0)
    buckets = dict(db.execute(select(bucket, func.count()).where(*P).group_by(bucket)).all())
    pipe = dict(db.execute(select(Profile.pipeline_status, func.count()).where(*P).group_by(Profile.pipeline_status)).all())
    res = lambda col: db.scalar(select(func.coalesce(func.sum(col), 0)).where(*rng(CrawlJobResult.created_at))) or 0
    ok = db.scalar(select(func.count()).select_from(CrawlJobResult).where(CrawlJobResult.status == "ok", *rng(CrawlJobResult.created_at))) or 0
    bad = db.scalar(select(func.count()).select_from(CrawlJobResult).where(CrawlJobResult.status == "error", *rng(CrawlJobResult.created_at))) or 0
    U = rng(ApiUsageRecord.created_at)
    uc = lambda *w: db.scalar(select(func.count()).select_from(ApiUsageRecord).where(*U, *w)) or 0
    by_prov = [{"provider": p, "calls": c, "cost": round(cost or 0, 4)} for p, c, cost in
               db.execute(select(ApiUsageRecord.provider, func.count(), func.sum(ApiUsageRecord.cost)).where(*U, ApiUsageRecord.cache_hit.is_(False)).group_by(ApiUsageRecord.provider))]
    return {
        "range": {"from": date_from, "to": date_to},
        "totals": {"discovered_hits": res(CrawlJobResult.discovered) - res(CrawlJobResult.rejected), "unique_profiles": count(),
                   "verified": count(Profile.verification_status == "verified"), "high_relevance": count(Profile.category == "High relevance"),
                   "shortlisted": count(Profile.pipeline_status == "shortlisted"), "placed": count(Profile.pipeline_status == "placed"),
                   "queries_ok": ok, "queries_failed": bad, "discovery_success_rate": round(ok / (ok + bad), 3) if ok + bad else None},
        "api": {"calls": uc(ApiUsageRecord.cache_hit.is_(False)), "cache_hits": uc(ApiUsageRecord.cache_hit.is_(True)),
                "errors": uc(ApiUsageRecord.cache_hit.is_(False), ApiUsageRecord.status == "error"),
                "cost": round(sum(x["cost"] for x in by_prov), 4), "by_provider": by_prov},
        "distributions": {"countries": top(Profile.country), "universities": top(Profile.university), "degrees": top(Profile.degree),
                          "graduation_years": [{"name": str(k), "value": v} for k, v in sorted(db.execute(select(Profile.graduation_year, func.count()).where(Profile.graduation_year.is_not(None), *P).group_by(Profile.graduation_year)).all())],
                          "pipeline": [{"name": k, "value": pipe.get(k, 0)} for k in PIPELINE],
                          "score": [{"name": n, "value": buckets.get(i, 0)} for i, n in enumerate(["0-19", "20-39", "40-59", "60-79", "80-100"])],
                          "monthly": [{"name": k, "value": monthly[k]} for k in sorted(monthly)]},
    }
