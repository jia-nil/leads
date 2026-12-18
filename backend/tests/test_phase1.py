import asyncio, httpx, pytest
from fastapi.testclient import TestClient
from app.cache import CachedProvider
from app.db import SessionLocal
from app.models import ApiUsageRecord
from app.providers import LinkedInSessionProvider, ProviderError, SearchHit, SerpApiProvider

def test_serpapi_adapter_parses_and_maps_errors():
    def handler(req):
        assert req.url.params["q"] == "site:linkedin.com/in/ x" and req.url.params["start"] == "10"
        return httpx.Response(200, json={"organic_results": [{"link": "https://www.linkedin.com/in/a", "title": "A - B | LinkedIn", "snippet": "s"}, {"title": "no link"}]})
    hits = asyncio.run(SerpApiProvider("k", httpx.MockTransport(handler)).search("site:linkedin.com/in/ x", page=2))
    assert [h.url for h in hits] == ["https://www.linkedin.com/in/a"]
    with pytest.raises(ProviderError) as e:
        asyncio.run(SerpApiProvider("k", httpx.MockTransport(lambda r: httpx.Response(401))).search("q"))
    assert not e.value.retryable
    with pytest.raises(ProviderError) as e:
        asyncio.run(SerpApiProvider("k", httpx.MockTransport(lambda r: httpx.Response(429))).search("q"))
    assert e.value.retryable

class Counting:
    name = "counting"
    def __init__(self): self.calls = 0
    async def search(self, q, page=1): self.calls += 1; return [SearchHit("https://www.linkedin.com/in/z", "Z", q)]

def test_cache_hit_avoids_paid_call_and_usage_is_recorded():
    inner = Counting(); p = CachedProvider(inner, SessionLocal, ttl_days=1, monthly_limit=0, cost=0.02)
    a = asyncio.run(p.search("q-cache")); b = asyncio.run(p.search("q-cache"))
    assert inner.calls == 1 and a == b
    with SessionLocal() as s:
        rows = s.query(ApiUsageRecord).filter_by(provider="counting").all()
        assert sorted(r.cache_hit for r in rows) == [False, True] and sum(r.cost for r in rows) == pytest.approx(0.02)

def test_monthly_budget_blocks_calls_without_spending():
    inner = Counting(); inner.name = "budgeted"
    p = CachedProvider(inner, SessionLocal, monthly_limit=1)
    asyncio.run(p.search("one"))
    with pytest.raises(ProviderError) as e: asyncio.run(p.search("two"))
    assert "budget" in str(e.value) and not e.value.retryable and inner.calls == 1
    assert asyncio.run(p.search("one"))      # cached query still served after the budget is spent

def test_auth_and_roles(api):
    anon = TestClient(api.app)
    assert anon.get("/api/stats").status_code == 401
    assert anon.post("/api/auth/login", json={"email": "admin@x.io", "password": "wrong-password"}).status_code == 401
    assert api.post("/api/auth/bootstrap", json={"email": "b@x.io", "password": "pw-12345678"}).status_code == 409
    assert api.post("/api/users", json={"email": "v@x.io", "password": "viewer-pass-1", "role": "viewer"}).status_code == 200
    assert api.post("/api/users", json={"email": "r@x.io", "password": "short", "role": "viewer"}).status_code == 422
    tok = lambda e, p: anon.post("/api/auth/login", json={"email": e, "password": p}).json()["token"]
    anon.headers["Authorization"] = f"Bearer {tok('v@x.io', 'viewer-pass-1')}"
    assert anon.get("/api/stats").status_code == 200                       # viewers can read
    assert anon.post("/api/crawl", json={}).status_code == 403             # but not start crawls
    assert anon.get("/api/users").status_code == 403 and anon.post("/api/suppress", params={"url": "x"}).status_code == 403
    uid = [u for u in api.get("/api/users").json() if u["email"] == "v@x.io"][0]["id"]
    api.patch(f"/api/users/{uid}/deactivate")
    assert anon.get("/api/stats").status_code == 401                       # disabled accounts lose access immediately
    actions = [a["action"] for a in api.get("/api/audit").json()]
    assert "login_failed" in actions and "POST /api/users" in actions


def test_linkedin_session_translates_queries_and_parses_results():
    li = LinkedInSessionProvider("li_at=x", min_interval=0)
    p = li._params('site:linkedin.com/in/ "India" "MSBA" "Canada"', 1)
    assert p["keywords"] == "India MSBA" and p["geoUrn"] == "urn:li:fs_geo:101174742"
    assert li._params('site:linkedin.com/in/ "Indian" "student" "Northeastern University"', 2)["page"] == 2
    page = ('<script type="application/ld+json">{"@type":"Person","name":"Priya Nair",'
            '"url":"https://www.linkedin.com/in/priya-nair-7b","jobTitle":"MS Data Science at ASU"}</script>')
    hits = asyncio.run(LinkedInSessionProvider("c", httpx.MockTransport(lambda r: httpx.Response(200, text=page)), min_interval=0).search("x"))
    assert hits[0].url == "https://www.linkedin.com/in/priya-nair-7b" and "Priya Nair" in hits[0].title

def test_linkedin_session_error_mapping_and_throttle_strikes():
    for code in (302, 401, 403):
        with pytest.raises(ProviderError) as e:
            asyncio.run(LinkedInSessionProvider("c", httpx.MockTransport(lambda r: httpx.Response(code)), min_interval=0).search("q"))
        assert not e.value.retryable
    with pytest.raises(ProviderError) as e:
        asyncio.run(LinkedInSessionProvider("c", httpx.MockTransport(lambda r: httpx.Response(200, text="quick security check /checkpoint/")), min_interval=0).search("q"))
    assert not e.value.retryable
    t = LinkedInSessionProvider("c", httpx.MockTransport(lambda r: httpx.Response(999)), min_interval=0, max_throttle_strikes=2)
    with pytest.raises(ProviderError) as e: asyncio.run(t.search("q"))
    assert e.value.retryable
    with pytest.raises(ProviderError) as e: asyncio.run(t.search("q"))
    assert not e.value.retryable
