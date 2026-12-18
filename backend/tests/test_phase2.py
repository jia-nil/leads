import asyncio, os
import pytest
from sqlalchemy import select
from app import pipeline
from app.db import SessionLocal
from app.enrichment import import_consented
from app.extraction import extract_from_hit
from app.models import CrawlJob, CrawlJobResult, Profile
from app.providers import ProviderError, SearchHit

class Paged:
    name = "paged"
    def __init__(self): self.pages = []
    async def search(self, q, page=1):
        self.pages.append(page)
        n = 10 if page == 1 else 3
        return [SearchHit(f"https://www.linkedin.com/in/pg{page}-{i}", f"Pg{page}{i} - Student | LinkedIn", "Indian student at University of Toronto, Canada") for i in range(n)] + \
               ([SearchHit("https://example.com/x", "x", "x")] if page == 2 else [])

def test_extraction_is_provider_free_and_records_provenance():
    f = extract_from_hit("Ravi K - MS Student - University of Leeds | LinkedIn", "Indian student. Location: Leeds, United Kingdom · Class of 2026", "https://src", [], ["United Kingdom"])
    assert f["name"].value == "Ravi K" and f["location"].value == "Leeds, United Kingdom" and f["graduation_year"].value == 2026
    assert all(x.source_url == "https://src" and x.source_type == "search_snippet" for x in f.values())
    assert "previous_university" not in f and "current_job_title" not in f   # missing is never invented

def test_pagination_and_counts_reconcile(monkeypatch):
    monkeypatch.setenv("PAGES_PER_QUERY", "3")
    prov = Paged(); jid = asyncio.run(pipeline.run_crawl(SessionLocal, prov, max_queries=1))
    assert prov.pages == [1, 2]                       # stopped at the short page; page 3 never requested
    with SessionLocal() as s:
        for r in s.scalars(select(CrawlJobResult).where(CrawlJobResult.job_id == jid, CrawlJobResult.status == "ok")):
            assert r.discovered == r.rejected + r.duplicates + r.new_profiles + r.updated_profiles
        j = s.get(CrawlJob, jid)
        assert (j.hits_seen, j.skipped, j.new_profiles, j.status) == (14, 1, 13, "completed")

def test_partial_job_is_not_reported_completed():
    class Flaky(Paged):
        async def search(self, q, page=1):
            if "Indian" in q and "student" in q and q.count('"') == 6: raise ProviderError("quota", retryable=False)
            return []
    jid = asyncio.run(pipeline.run_crawl(SessionLocal, Flaky(), max_queries=40))
    with SessionLocal() as s:
        j = s.get(CrawlJob, jid)
        assert j.queries_failed > 0 and j.queries_done > 0 and j.status == "partial"

def test_stale_job_recovery():
    with SessionLocal() as s:
        j = CrawlJob(provider="x", status="running", log=[]); s.add(j); s.commit(); jid = j.id
    assert pipeline.recover_stale_jobs(SessionLocal, older_than_minutes=0) >= 1
    with SessionLocal() as s: assert s.get(CrawlJob, jid).status == "interrupted"

def _import(api, rows, ref="form-2026-12"): return api.post("/api/enrichment/import", json={"consent_reference": ref, "rows": rows})

def test_consented_import_and_trust_precedence(api):
    assert _import(api, [{"linkedin_url": "https://www.linkedin.com/in/imp-1"}], ref=" ").status_code == 422
    r = _import(api, [{"linkedin_url": "https://uk.linkedin.com/in/Imp-1/", "name": "Imp One", "degree": "MBA", "current_job_title": "Analyst",
                       "graduation_year": "2027", "self_declared_indian": "yes", "country": "Canada", "education_status": "student", "university": "McGill University"},
                      {"linkedin_url": "https://example.com/bad", "name": "x"}, {"linkedin_url": "https://www.linkedin.com/in/imp-empty"}]).json()
    assert r == {"created": 1, "updated": 0, "unchanged": 0, "rejected": 2}
    with SessionLocal() as s:
        p = s.scalar(select(Profile).where(Profile.url == "https://www.linkedin.com/in/imp-1"))
        assert p.nationality_status == "explicit" and p.category == "High relevance" and p.current_job_title == "Analyst"
        assert p.field_sources["degree"]["source_type"] == "consented_import" and p.field_sources["degree"]["source_url"] == "consent:form-2026-12"
    class Snip:
        name = "snip"
        async def search(self, q, page=1): return [SearchHit("https://www.linkedin.com/in/imp-1", "Imp One - BSc Student | LinkedIn", "Bachelor student, University of Leeds, United Kingdom")]
    asyncio.run(pipeline.run_crawl(SessionLocal, Snip(), max_queries=1))
    with SessionLocal() as s:
        p = s.scalar(select(Profile).where(Profile.url == "https://www.linkedin.com/in/imp-1"))
        assert p.degree == "MBA" and p.university == "McGill University"     # weaker snippet cannot overwrite consented data

def test_verification_requires_sources_and_unlocks_nationality_points(api):
    _import(api, [{"linkedin_url": "https://www.linkedin.com/in/ver-1", "name": "Ver One", "university": "Uni X", "country": "Ireland", "education_status": "student", "degree": "MS"}])
    p = [x for x in api.get("/api/profiles?q=Ver One").json()["items"]][0]
    assert p["nationality_status"] == "unknown"
    pid, before = p["id"], p["score"]
    assert api.post(f"/api/profiles/{pid}/verify", json={"status": "verified", "evidence": "seen"}).status_code == 422          # no source
    assert api.post(f"/api/profiles/{pid}/verify", json={"status": "bogus", "evidence": "x"}).status_code == 422
    assert api.post(f"/api/profiles/{pid}/verify", json={"status": "needs_verification", "evidence": "x", "fields": ["summary_nope"], "source_url": "u"}).status_code == 422
    ok = api.post(f"/api/profiles/{pid}/verify", json={"status": "verified", "evidence": "Profile says 'Indian national'", "source_url": "https://www.linkedin.com/in/ver-1",
                                                       "fields": ["nationality_status"], "verified_by": "rec1"}).json()
    assert ok["nationality_status"] == "explicit" and ok["score"] == before + 20 and ok["verification_status"] == "verified"
    d = api.get(f"/api/profiles/{pid}").json()
    assert d["field_sources"]["nationality_status"]["source_type"] == "manual_verification"
    assert d["verifications"][0]["field"] == "nationality_status" and d["verifications"][0]["source_url"]
