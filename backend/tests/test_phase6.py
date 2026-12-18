import asyncio, hashlib
from datetime import timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from app.db import SessionLocal
from app.models import *
from app.providers import ProviderError, SearchHit
from app.schedules import claim, tick

class Fake:
    name = "fake"
    def __init__(self, per=2, tag="a"): self.per, self.tag = per, tag
    async def search(self, q, page=1):
        h = hashlib.md5(q.encode()).hexdigest()[:6]
        return [SearchHit(f"https://www.linkedin.com/in/s6-{self.tag}-{h}-{i}", f"S6 {h}{i} - Student | LinkedIn", "Indian student") for i in range(self.per)]

class Bad:
    name = "bad"
    async def search(self, q, page=1): raise ProviderError("quota", retryable=False)

def use(mp, prov, seen=None): mp.setattr("app.schedules.build_provider", lambda sf, ttl_days=None: (seen.append(ttl_days) if seen is not None else None) or prov)
def run_tick(): return asyncio.run(tick(SessionLocal))
def mk(api, name, country, **kw): return api.post("/api/schedules", json={"name": name, "countries": [country], "max_queries": 3, "frequency": "daily", **kw})
def client_for(api, email, role):
    api.post("/api/users", json={"email": email, "password": "test-pass-123", "role": role})
    c = TestClient(api.app); c.headers["Authorization"] = "Bearer " + c.post("/api/auth/login", json={"email": email, "password": "test-pass-123"}).json()["token"]; return c
def sql(fn):
    with SessionLocal() as s: r = fn(s); s.commit(); return r
def due_now(sid): sql(lambda s: setattr(s.get(DiscoverySchedule, sid), "next_run_at", now() - timedelta(minutes=1)))
def stale(country): sql(lambda s: s.query(SearchQuery).filter(SearchQuery.text.like(f"%{country}%")).update({"last_run": now() - timedelta(days=2)}, synchronize_session=False))
def runs(api, sid): return api.get(f"/api/schedules/{sid}/runs").json()
def notes(api, kind): return [n for n in api.get("/api/notifications").json()["items"] if n["kind"] == kind]
FAR = "2999-01-01T00:00:00Z"

def test_schedule_validation_and_ownership(api):
    assert api.post("/api/schedules", json={"name": "x", "frequency": "daily"}).status_code == 422                          # no scope
    for bad in ({"frequency": "hourly"}, {"max_queries": 0}, {"max_queries": 500}, {"max_new_profiles": 0}, {"name": " "}):
        assert api.post("/api/schedules", json={"name": "v1", "countries": ["Valdoria"], "max_queries": 3, "frequency": "daily", "start_at": FAR, **bad}).status_code == 422, bad
    sid = mk(api, "Valdoria CS", "Valdoria", start_at=FAR).json()["id"]
    assert mk(api, "Valdoria CS", "Valdoria", start_at=FAR).status_code == 409
    assert client_for(api, "s6v@x.io", "viewer").post("/api/schedules", json={"name": "n", "countries": ["X"]}).status_code == 403
    other = client_for(api, "s6r@x.io", "recruiter")
    assert other.post(f"/api/schedules/{sid}/pause").status_code == 404 and other.delete(f"/api/schedules/{sid}").status_code == 404   # not theirs
    assert api.post(f"/api/schedules/{sid}/pause").json()["status"] == "paused" and len(api.get("/api/schedules").json()) >= 1

def test_tick_runs_due_schedule_once_and_notifies(api, monkeypatch):
    seen = []; use(monkeypatch, Fake(), seen); sid = mk(api, "Atlantis", "Atlantis", degrees=["MS"]).json()["id"]      # scope = 2 queries, so one run exhausts it
    assert sid in run_tick() and seen == [0.9]                                                                            # cache must expire before next run
    j = runs(api, sid); assert len(j) == 1 and j[0]["trigger"] == "schedule" and (j[0]["queries_done"], j[0]["new_profiles"]) == (2, 4) and j[0]["status"] == "completed"
    n = notes(api, "new_profiles"); assert any("Atlantis" in x["title"] and "4 new" in x["title"] for x in n)
    s = [x for x in api.get("/api/schedules").json() if x["id"] == sid][0]
    assert not s["running"] and s["last_job"]["new_profiles"] == 4 and s["next_run_at"] > (now() + timedelta(hours=23)).isoformat()
    assert sid not in run_tick() and len(runs(api, sid)) == 1                                                              # not due again

def test_recurring_runs_skip_duplicates_and_find_new_profiles(api, monkeypatch):
    sid = [s for s in api.get("/api/schedules").json() if s["name"] == "Atlantis"][0]["id"]; total = lambda: api.get("/api/stats").json()["total"]; before = total()
    use(monkeypatch, Fake()); due_now(sid); run_tick()
    assert len(runs(api, sid)) == 1 and total() == before                                                                  # queries fresh -> nothing due, no job, no spend
    stale("Atlantis"); due_now(sid); run_tick()
    r = runs(api, sid)[0]; assert (r["new_profiles"], r["duplicates"]) == (0, 4) and total() == before                       # reran, found only known profiles
    stale("Atlantis"); due_now(sid); use(monkeypatch, Fake(tag="b")); run_tick()
    assert runs(api, sid)[0]["new_profiles"] == 4 and total() == before + 4 and len(notes(api, "new_profiles")) >= 2

def test_new_profile_limit_stops_the_run_but_keeps_queries_due(api, monkeypatch):
    monkeypatch.setenv("CRAWL_CONCURRENCY", "1"); use(monkeypatch, Fake(per=10))
    sid = mk(api, "Narnia", "Narnia", max_queries=5, max_new_profiles=5).json()["id"]; run_tick()
    def check(s):
        j = s.scalars(select(CrawlJob).where(CrawlJob.schedule_id == sid)).one()
        pend = s.scalar(select(func.count()).select_from(SearchQuery).where(SearchQuery.text.like("%Narnia%"), SearchQuery.status == "pending"))
        return j.queries_done, j.new_profiles, any("Stopped early" in x for x in j.log), pend
    assert sql(check) == (1, 10, True, 4)

def test_pause_resume(api, monkeypatch):
    use(monkeypatch, Fake()); sid = mk(api, "Oz", "Oz").json()["id"]; api.post(f"/api/schedules/{sid}/pause")
    assert sid not in run_tick() and runs(api, sid) == []
    assert api.post(f"/api/schedules/{sid}/resume").json()["status"] == "active" and sid in run_tick() and len(runs(api, sid)) == 1

def test_failures_are_reported_and_release_the_lock(api, monkeypatch):
    use(monkeypatch, Bad()); sid = mk(api, "Mordor", "Mordor").json()["id"]; run_tick()
    assert runs(api, sid)[0]["status"] == "failed" and any("Mordor" in n["title"] for n in notes(api, "schedule_problem"))
    def boom(sf, ttl_days=None): raise RuntimeError("provider exploded")
    monkeypatch.setattr("app.schedules.build_provider", boom); sid2 = mk(api, "Gondor", "Gondor").json()["id"]; assert sid2 in run_tick()
    s = [x for x in api.get("/api/schedules").json() if x["id"] == sid2][0]
    assert not s["running"] and s["next_run_at"] > now().isoformat() and any("provider exploded" in (n["body"] or "") for n in notes(api, "schedule_problem"))

def test_claim_is_exclusive_and_stale_locks_expire(api):
    sid = mk(api, "Rivendell", "Rivendell").json()["id"]
    assert claim(SessionLocal, sid) and not claim(SessionLocal, sid)                                                       # a second ticker cannot also run it
    sql(lambda s: setattr(s.get(DiscoverySchedule, sid), "locked_until", now() - timedelta(minutes=1)))
    assert claim(SessionLocal, sid)                                                                                        # crashed worker's lock expired

def test_run_now(api, monkeypatch):
    use(monkeypatch, Fake()); sid = mk(api, "Rohan", "Rohan", start_at=FAR, degrees=["MS"]).json()["id"]
    r = api.post(f"/api/schedules/{sid}/run").json(); assert r["started"] and r["queries"] == 2
    j = runs(api, sid); assert len(j) == 1 and j[0]["trigger"] == "manual" and j[0]["new_profiles"] == 4
    assert api.post(f"/api/schedules/{sid}/run").json()["started"] is False                                               # nothing due now
    api.post(f"/api/schedules/{sid}/pause"); assert api.post(f"/api/schedules/{sid}/run").status_code == 409

def test_budget_alert_is_sent_once(api, monkeypatch):
    use(monkeypatch, Fake(per=0)); api.put("/api/admin/providers/mock", json={"monthly_limit": 1, "cost_per_search": 0})
    sql(lambda s: s.add(ApiUsageRecord(provider="mock", query="q", cache_hit=False, status="ok", cost=0)))
    sid = mk(api, "Shire", "Shire").json()["id"]; run_tick(); due_now(sid); stale("Shire"); run_tick()
    assert len([n for n in notes(api, "budget") if "exhausted" in n["title"]]) == 1
    api.put("/api/admin/providers/mock", json={"monthly_limit": 0}); sql(lambda s: s.query(ApiUsageRecord).filter_by(query="q", provider="mock").delete())

def test_user_admin_guards(api):
    me = api.get("/api/auth/me").json()["id"]
    assert api.patch(f"/api/users/{me}/role", json={"role": "viewer"}).status_code == 409 and api.patch(f"/api/users/{me}/deactivate").status_code == 409
    a2 = client_for(api, "s6admin@x.io", "viewer"); uid = a2.get("/api/auth/me").json()["id"]
    assert api.patch(f"/api/users/{uid}/role", json={"role": "boss"}).status_code == 422
    assert api.patch(f"/api/users/{uid}/role", json={"role": "admin"}).status_code == 200 and a2.get("/api/users").status_code == 200
    assert api.patch(f"/api/users/{uid}/role", json={"role": "recruiter"}).status_code == 200                              # fine while another admin remains
    assert api.post(f"/api/users/{uid}/password", json={"password": "short"}).status_code == 422
    api.post(f"/api/users/{uid}/password", json={"password": "brand-new-pass-1"})
    assert a2.get("/api/stats").status_code == 401                                                                          # the reset signed their old session out
    fresh = TestClient(api.app).post("/api/auth/login", json={"email": "s6admin@x.io", "password": "brand-new-pass-1"}); assert fresh.status_code == 200
    a2.headers["Authorization"] = "Bearer " + fresh.json()["token"]
    api.patch(f"/api/users/{uid}/deactivate"); assert a2.get("/api/stats").status_code == 401
    api.post(f"/api/users/{uid}/activate"); assert a2.get("/api/stats").status_code == 200
    a = api.get("/api/audit/search?action=role").json(); assert a["total"] >= 2 and all("role" in x["action"] for x in a["items"]) and a["items"][0]["user"] == "admin@x.io"

def test_provider_and_retention_settings(api, monkeypatch):
    names = {p["name"]: p for p in api.get("/api/admin/providers").json()}
    assert names["mock"]["active"] and not names["serpapi"]["credentials_present"] and not names["brave"]["implemented"]
    assert api.put("/api/admin/active-provider", json={"name": "serpapi"}).status_code == 422 and api.put("/api/admin/active-provider", json={"name": "brave"}).status_code == 422
    assert api.put("/api/admin/providers/serpapi", json={"monthly_limit": 5, "cost_per_search": 0.01}).json() == {"monthly_limit": 5, "cost_per_search": 0.01}
    monkeypatch.setenv("SERPAPI_API_KEY", "k"); assert api.put("/api/admin/active-provider", json={"name": "serpapi"}).status_code == 200
    from app.cache import build_provider
    p = build_provider(SessionLocal); assert (p.name, p.limit, p.cost) == ("serpapi", 5, 0.01)                              # settings drive the live provider
    api.put("/api/admin/active-provider", json={"name": "mock"})
    for bad in ({"retention_days": 10}, {"retention_days": "x"}, {"nope": 1}): assert api.put("/api/admin/settings", json=bad).status_code == 422
    api.put("/api/admin/settings", json={"retention_days": 90})
    api.post("/api/enrichment/import", json={"consent_reference": "s6", "rows": [{"linkedin_url": "https://www.linkedin.com/in/s6-ret", "name": "S6 ret"}]})
    d = api.get(f"/api/profiles/{api.get('/api/profiles?q=S6 ret').json()['items'][0]['id']}").json()
    from datetime import datetime as dt, timezone as tz
    t = dt.fromisoformat(d["retention_until"]); t = t if t.tzinfo else t.replace(tzinfo=tz.utc)
    days = (t - dt.now(tz.utc)).days
    assert 88 <= days <= 90; api.put("/api/admin/settings", json={"retention_days": 365})

def test_retention_sweep_deletes_expired_but_honours_extensions(api):
    imp = lambda n: api.post("/api/enrichment/import", json={"consent_reference": "s6", "rows": [{"linkedin_url": f"https://www.linkedin.com/in/s6-sw-{n}", "name": f"S6 sw{n}"}]})
    imp("gone"); imp("kept"); pid = lambda n: api.get(f"/api/profiles?q=S6 sw{n}").json()["items"][0]["id"]; gone, kept = pid("gone"), pid("kept")
    api.post(f"/api/profiles/{gone}/tags", json={"tag": "x"}); api.post(f"/api/profiles/{gone}/notes", json={"body": "n"})
    for i in (gone, kept): sql(lambda s, i=i: setattr(s.get(Profile, i), "retention_until", now() - timedelta(days=1)))
    assert api.post(f"/api/profiles/{kept}/retention", json={"days": 30, "reason": ""}).status_code == 422
    assert api.post(f"/api/profiles/{kept}/retention", json={"days": 30, "reason": "active placement discussion"}).status_code == 200
    sql(lambda s: s.add(SearchCache(key="old" * 10, provider="x", query="q", payload=[], created_at=now() - timedelta(days=60))))
    assert api.post("/api/admin/retention/sweep?dry_run=true").json() == {"profiles": 1, "cache_rows": 1, "job_files": 0, "dry_run": True} and api.get(f"/api/profiles/{gone}").status_code == 200
    assert api.post("/api/admin/retention/sweep?dry_run=false").json()["profiles"] == 1
    assert api.get(f"/api/profiles/{gone}").status_code == 404 and api.get(f"/api/profiles/{kept}").status_code == 200
    assert sql(lambda s: s.scalar(select(func.count()).select_from(ProfileTag).where(ProfileTag.profile_id == gone))) == 0 and sql(lambda s: s.scalar(select(func.count()).select_from(SearchCache))) == sql(lambda s: s.scalar(select(func.count()).select_from(SearchCache).where(SearchCache.key != "old" * 10)))

def test_deletion_workflow(api):
    imp = lambda n: api.post("/api/enrichment/import", json={"consent_reference": "s6", "rows": [{"linkedin_url": f"https://www.linkedin.com/in/s6-del-{n}", "name": f"S6 del{n}"}]})
    imp("a"); imp("b"); pid = lambda n: api.get(f"/api/profiles?q=S6 del{n}").json()["items"][0]["id"]; a, b = pid("a"), pid("b")
    rec = client_for(api, "s6rec2@x.io", "recruiter"); viewer = client_for(api, "s6v2@x.io", "viewer")
    assert viewer.post("/api/deletion-requests", json={"profile_id": a, "reason": "r"}).status_code == 403 and rec.post("/api/deletion-requests", json={"profile_id": 99999, "reason": "r"}).status_code == 404
    assert rec.post("/api/deletion-requests", json={"profile_id": a, "reason": " "}).status_code == 422
    rid = rec.post("/api/deletion-requests", json={"profile_id": a, "reason": "Candidate emailed asking to be removed"}).json()["id"]
    assert rec.post("/api/deletion-requests", json={"profile_id": a, "reason": "again"}).status_code == 409 and rec.post(f"/api/deletion-requests/{rid}/approve", json={}).status_code == 403
    assert len(rec.get("/api/deletion-requests").json()) == 1 and any(n["kind"] == "deletion_request" for n in api.get("/api/notifications").json()["items"])
    assert api.post(f"/api/deletion-requests/{rid}/approve", json={"note": "done"}).json()["status"] == "completed"
    assert api.get(f"/api/profiles/{a}").status_code == 404 and any(s["url"].endswith("s6-del-a") for s in api.get("/api/admin/suppressions").json())
    assert api.post("/api/enrichment/import", json={"consent_reference": "s6", "rows": [{"linkedin_url": "https://www.linkedin.com/in/s6-del-a", "name": "again"}]}).json()["rejected"] == 1   # cannot come back
    assert api.post(f"/api/deletion-requests/{rid}/approve", json={}).status_code == 409
    rid2 = rec.post("/api/deletion-requests", json={"profile_id": b, "reason": "unsure"}).json()["id"]
    assert api.post(f"/api/deletion-requests/{rid2}/reject", json={}).status_code == 422
    assert api.post(f"/api/deletion-requests/{rid2}/reject", json={"note": "no valid basis"}).json()["status"] == "rejected" and api.get(f"/api/profiles/{b}").status_code == 200
    sup = [s for s in api.get("/api/admin/suppressions").json() if s["url"].endswith("s6-del-a")][0]
    assert api.delete(f"/api/admin/suppressions/{sup['id']}").status_code == 200

def test_notifications_are_private_and_markable(api):
    other = client_for(api, "s6n@x.io", "recruiter"); assert other.get("/api/notifications").json()["items"] == []
    mine = api.get("/api/notifications").json(); assert mine["unread"] > 0
    assert other.post(f"/api/notifications/{mine['items'][0]['id']}/read").status_code == 404
    assert api.post(f"/api/notifications/{mine['items'][0]['id']}/read").status_code == 200 and api.get("/api/notifications").json()["unread"] == mine["unread"] - 1
    api.post("/api/notifications/read-all"); assert api.get("/api/notifications").json()["unread"] == 0

def test_admin_overview_and_worker_wiring(api):
    o = api.get("/api/admin/overview").json()
    assert o["schedules"]["active"] >= 1 and o["users"]["admin"] >= 1 and o["compliance"]["suppressed"] >= 0 and "expired_awaiting_sweep" in o["retention"]
    assert client_for(api, "s6v3@x.io", "viewer").get("/api/admin/overview").status_code == 403
    from app.worker import WorkerSettings
    assert any("scheduler_tick" in c.name for c in WorkerSettings.cron_jobs) and any("retention_job" in c.name for c in WorkerSettings.cron_jobs)
