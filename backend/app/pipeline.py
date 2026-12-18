import asyncio, hashlib, logging, os, time
from datetime import timedelta, timezone
from sqlalchemy import select
from .models import *
from .extraction import extract_from_hit
from .profiles import create_profile, merge_fields
from .providers import ProviderError, SearchHit
from .queries import generate_queries
from .routing import route_hot_profiles
from .safety import handle_hard_stop
from .urls import normalize_linkedin_url
from .vocab import country_names, university_rows

log = logging.getLogger("crawler")
PAGE_SIZE = 10

def seed(s):
    if not s.scalar(select(Country.id).limit(1)):
        import pycountry
        s.add_all(Country(name=getattr(c, "common_name", None) or c.name, code=c.alpha_2) for c in pycountry.countries)
    if not s.scalar(select(University.id).limit(1)):
        s.add_all(University(name=r["name"], country=r["country"]) for r in university_rows())
    s.commit()

def ensure_queries(s, limit: int):
    """Top up the pending queue from the generator; existing texts are never re-created (resumable)."""
    pending = s.query(SearchQuery).filter(SearchQuery.status == "pending").count()
    unis = [{"name": u.name} for u in s.scalars(select(University))]
    for text in generate_queries(unis, [c.name for c in s.scalars(select(Country))]):
        if pending >= limit: break
        if not s.scalar(select(SearchQuery.id).where(SearchQuery.text == text)):
            s.add(SearchQuery(text=text)); pending += 1
    s.commit()

class RateLimiter:
    def __init__(self, interval): self.interval, self._next, self._lock = interval, 0.0, asyncio.Lock()
    async def wait(self):
        async with self._lock:
            d = self._next - time.monotonic()
            if d > 0: await asyncio.sleep(d)
            self._next = time.monotonic() + self.interval

async def fetch(provider, text, limiter, page=1, retries=3, base_delay=1.0) -> list[SearchHit]:
    for attempt in range(retries):
        await limiter.wait()
        try:
            return await provider.search(text, page)
        except ProviderError as e:
            if not e.retryable or attempt == retries - 1: raise
            await asyncio.sleep(base_delay * 2 ** attempt)

async def fetch_all_pages(provider, text, limiter, max_pages):
    out, page = [], 0
    for page in range(1, max_pages + 1):
        hits = await fetch(provider, text, limiter, page)
        out += hits
        if len(hits) < PAGE_SIZE: break          # last page reached
    return out, page

def upsert_hit(s, hit: SearchHit, job, query_id: int, provider: str, unis: list[str], countries: list[str]) -> str:
    """Returns rejected | duplicate | new | updated."""
    url = normalize_linkedin_url(hit.url)
    if not url or s.scalar(select(Suppression.id).where(Suppression.url == url)): return "rejected"
    chash = hashlib.sha256(f"{hit.title}|{hit.snippet}".encode()).hexdigest()
    p = s.scalar(select(Profile).where(Profile.url == url)); ts = now()
    if p and p.content_hash == chash:             # same content already processed
        p.last_seen = ts; _source(s, p, query_id, job, provider, hit); return "duplicate"
    new = p is None
    if new: p = create_profile(s, url)
    changed = merge_fields(s, p, extract_from_hit(hit.title, hit.snippet, hit.url, unis, countries), record_history=not new)
    p.content_hash, p.last_seen = chash, ts
    if new: s.add(ProfileHistory(profile_id=p.id, field="discovered", old=None, new=url))
    _source(s, p, query_id, job, provider, hit)
    return "new" if new else "updated" if changed else "duplicate"

def _source(s, p, query_id, job, provider, hit):
    if not s.scalar(select(ProfileSource.id).where(ProfileSource.profile_id == p.id, ProfileSource.query_id == query_id)):
        s.add(ProfileSource(profile_id=p.id, query_id=query_id, job_id=job.id, provider=provider,
                            source_url=hit.url, title=hit.title, snippet=hit.snippet))

def _fail(session_factory, job_id, qid, text, err):
    with session_factory() as s:
        job, q = s.get(CrawlJob, job_id), s.get(SearchQuery, qid)
        q.attempts += 1; q.last_run = now(); q.status, q.error = "failed", err
        job.queries_failed += 1; job.log = [*job.log, f"FAILED {text}: {err}"]
        s.add(CrawlJobResult(job_id=job_id, query_id=qid, status="error", error=err)); s.commit()
    log.warning("query failed: %s (%s)", text, err)

def recover_stale_jobs(session_factory, older_than_minutes=30) -> int:
    """Jobs left 'running' by a crashed worker are marked interrupted so they can be resumed, not reported as done."""
    cutoff, n = now() - timedelta(minutes=older_than_minutes), 0
    with session_factory() as s:
        for j in s.scalars(select(CrawlJob).where(CrawlJob.status == "running")):
            st = j.started_at if j.started_at.tzinfo else j.started_at.replace(tzinfo=timezone.utc)
            if st <= cutoff: j.status, j.finished_at, n = "interrupted", now(), n + 1
        s.commit()
    return n

async def run_crawl(session_factory, provider, max_queries=20, job_id=None, query_ids=None, max_new_profiles=None, schedule_id=None, trigger="manual"):
    interval, conc = float(os.environ.get("RATE_LIMIT_SECONDS", 1.2)), int(os.environ.get("CRAWL_CONCURRENCY", 2))
    max_pages = int(os.environ.get("PAGES_PER_QUERY", 1))
    with session_factory() as s:
        job = s.get(CrawlJob, job_id) if job_id else None
        if not job: job = CrawlJob(provider=provider.name, log=[], schedule_id=schedule_id, trigger=trigger); s.add(job)
        job.status, job.finished_at = "running", None; s.commit(); seed(s)
        if query_ids is not None: todo = [(q.id, q.text) for q in s.scalars(select(SearchQuery).where(SearchQuery.id.in_(query_ids)))]
        else:
          ensure_queries(s, max_queries)
          todo = [(q.id, q.text) for q in s.scalars(select(SearchQuery).where(
            (SearchQuery.status == "pending") | ((SearchQuery.status == "failed") & (SearchQuery.attempts < 3))).limit(max_queries))]
        job_id = job.id
    limiter, sem = RateLimiter(interval), asyncio.Semaphore(conc)

    capped, halted = [], []

    async def work(qid, text):
        async with sem:
            if halted: return                       # a hard stop ends the whole run: nothing else is sent to the provider
            if max_new_profiles is not None:
                with session_factory() as s:
                    j = s.get(CrawlJob, job_id)
                    if j.new_profiles >= max_new_profiles:
                        if not capped: capped.append(1); j.log = [*j.log, f"Stopped early: new-profile limit of {max_new_profiles} reached; remaining queries stay due"]; s.commit()
                        return
            try: hits, pages = await fetch_all_pages(provider, text, limiter, max_pages)
            except Exception as e:
                if getattr(e, "hard_stop", False): halted.append(e); return      # the query stays due; it is not marked failed
                return _fail(session_factory, job_id, qid, text, str(e)[:300])
        try:
            with session_factory() as s:
                job, q = s.get(CrawlJob, job_id), s.get(SearchQuery, qid)
                unis, countries = [u.name for u in s.scalars(select(University))], [c.name for c in s.scalars(select(Country))]
                r = CrawlJobResult(job_id=job_id, query_id=qid, status="ok", pages=pages, discovered=len(hits), rejected=0, duplicates=0, new_profiles=0, updated_profiles=0)
                for h in hits:
                    out = upsert_hit(s, h, job, qid, provider.name, unis, countries)
                    if out == "rejected": r.rejected += 1
                    elif out == "duplicate": r.duplicates += 1
                    elif out == "new": r.new_profiles += 1
                    else: r.updated_profiles += 1
                q.attempts = 0; q.last_run, q.status, q.error, q.hits = now(), "done", None, len(hits)
                job.queries_done += 1; job.hits_seen += r.discovered; job.skipped += r.rejected; job.duplicates += r.duplicates
                job.new_profiles += r.new_profiles; job.updated_profiles += r.updated_profiles
                job.log = [*job.log, f"OK {text}: {len(hits)} hits over {pages} page(s)"]
                s.add(r); s.commit()
        except Exception as e:
            _fail(session_factory, job_id, qid, text, f"storage error: {e}"[:300])

    await asyncio.gather(*(work(i, t) for i, t in todo))
    if halted: handle_hard_stop(session_factory, provider.name, halted[0], job_id)
    with session_factory() as s:
        job = s.get(CrawlJob, job_id)
        job.status = ("partial" if job.queries_done else "failed") if halted else "completed" if job.queries_failed == 0 else "failed" if job.queries_done == 0 else "partial"
        job.finished_at = now(); s.commit()
    try:
        with session_factory() as s: route_hot_profiles(s); s.commit()
    except Exception: log.exception("hot-list routing failed")
    return job_id
