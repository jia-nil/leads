import asyncio, os, io
import pytest
from fastapi.testclient import TestClient
from app.urls import normalize_linkedin_url as norm
from app.scoring import DEFAULT_CONFIG, normalize_config, score_profile
from app.providers import MockProvider, ProviderError
from app import pipeline

def test_url_normalization():
    a = norm("https://in.linkedin.com/in/Aarav-Shah-1A2B3C/?trk=x")
    assert a == norm("https://www.linkedin.com/in/aarav-shah-1a2b3c") == "https://www.linkedin.com/in/aarav-shah-1a2b3c"
    assert norm("https://example.com/in/x") is None and norm("https://www.linkedin.com/company/x") is None

def test_scoring_bands():
    full = dict(education_status="student", country="Canada", nationality_status="explicit", university="UofT", degree="Master's",
                graduation_year=2027, name="A", headline="h", field_of_study="CS", location="Toronto", current_job_title="Analyst")
    base = normalize_config({"rules": {k: {"enabled": False} for k in DEFAULT_CONFIG["rules"]}})   # this test is about the weighted criteria only; the additive rules have their own tests
    assert score_profile(full, base) == (100.0, "High relevance")
    assert score_profile({**full, "nationality_status": "unknown"}, base)[0] == 80.0   # exactly the 20 nationality points are lost; never inferred
    assert score_profile({})[1] == "Needs verification"

@pytest.fixture(scope="module")
def client(api):
    from app.db import SessionLocal
    asyncio.run(pipeline.run_crawl(SessionLocal, MockProvider(), max_queries=3))
    return api

def test_dedup_and_stats(client):
    s = client.get("/api/stats").json()
    assert s["total"] == 3                       # 5 hits x 3 queries -> 3 unique profiles (dup URL + non-LinkedIn dropped)
    first = client.get("/api/profiles").json()["items"][0]
    assert first["name"] == "Aarav Shah" and first["nationality_status"] == "explicit" and first["category"] == "High relevance"
    assert first["university"] == "University of Toronto" and first["country"] == "Canada" and first["graduation_year"] == 2026
    jane = [p for p in client.get("/api/profiles").json()["items"] if p["name"] == "Jane Doe"][0]
    assert jane["nationality_status"] == "unknown" and jane["category"] == "Needs verification"

def test_rerun_creates_no_duplicates(client):
    from app.db import SessionLocal
    asyncio.run(pipeline.run_crawl(SessionLocal, MockProvider(), max_queries=2))
    assert client.get("/api/stats").json()["total"] == 3
    job = client.get("/api/jobs").json()[0]
    assert job["new_profiles"] == 0

def test_filters_verify_export_suppress(client):
    assert client.get("/api/profiles?country=Canada").json()["total"] == 1
    assert client.get("/api/profiles?min_score=80").json()["total"] >= 1
    pid = client.get("/api/profiles").json()["items"][0]["id"]
    assert client.post(f"/api/profiles/{pid}/verify", json={"status": "verified", "evidence": "Self-stated on public page", "source_url": "https://www.linkedin.com/in/aarav-shah-1a2b3c"}).json()["verification_status"] == "verified"
    d = client.get(f"/api/profiles/{pid}").json()
    assert d["sources"] and d["verifications"] and d["history"]
    assert client.get("/api/export?fmt=csv&high_only=true").text.count("\n") >= 2
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(client.get("/api/export?fmt=xlsx").content)); assert wb.active.max_row == 4
    client.post("/api/suppress", params={"url": "https://www.linkedin.com/in/jane-doe-5"})
    assert client.get("/api/stats").json()["total"] == 2

def test_failed_queries_tracked(client):
    from app.db import SessionLocal
    from app.models import SearchQuery, CrawlJob
    class Bad:
        name = "bad"
        async def search(self, q, page=1): raise ProviderError("boom", retryable=False)
    jid = asyncio.run(pipeline.run_crawl(SessionLocal, Bad(), max_queries=2))
    with SessionLocal() as s:
        assert s.get(CrawlJob, jid).queries_failed == 2
        assert s.get(CrawlJob, jid).status == "failed"          # never reported as completed
        assert s.query(SearchQuery).filter_by(status="failed").count() == 2
