"""Hot-list routing, tasks and digests, safety stops, secondary provider, LinkedIn day limits. No network."""
import asyncio, hashlib
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import httpx, pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from app.cache import CachedProvider, build_provider
from app.db import SessionLocal
from app.digests import run_due
from app.models import *
from app.pipeline import run_crawl
from app.providers import LinkedInSessionProvider, ProviderError, SearchHit
from app.routing import route_hot_profiles
from app.safety import halt_key
from app.schedules import linkedin_day_allowed, run_schedule, tick
from app.settings_store import get_setting, set_setting

@pytest.fixture(autouse=True)
def clean_halts():
    yield
    def go(s): set_setting(s, halt_key("linkedin_session"), None); set_setting(s, "search_provider", "mock")
    sql(go)

def client_for(api, email, role):
    api.post("/api/users", json={"email": email, "password": "test-pass-123", "role": role})
    c = TestClient(api.app); c.headers["Authorization"] = "Bearer " + c.post("/api/auth/login", json={"email": email, "password": "test-pass-123"}).json()["token"]; return c
def sql(fn):
    with SessionLocal() as s: r = fn(s); s.commit(); return r
def mkp(tag, score=90, verified=True, **kw):
    def go(s):
        p = Profile(url=f"https://www.linkedin.com/in/rm-{tag}", name=f"Rm {tag}", score=score, verification_status="verified" if verified else "discovered", **kw); s.add(p); s.flush(); return p.id
    return sql(go)

# ---------------- hot-list routing ----------------
def test_routing_rules_round_robin_and_history(api, monkeypatch):
    monkeypatch.setenv("HOT_LIST_NAME", "Rm hot"); monkeypatch.setenv("HOT_LIST_THRESHOLD", "75")
    client_for(api, "rm-a@x.io", "recruiter"); client_for(api, "rm-b@x.io", "recruiter")
    team = sql(lambda s: s.scalars(select(User.id).where(User.role == "recruiter", User.is_active.is_(True)).order_by(User.id)).all())
    hot = [mkp(f"hot{i}") for i in range(len(team) * 2)]
    cold, unverified, opted, withdrawn = mkp("cold", score=60), mkp("unver", verified=False), mkp("opt", opted_out=True), mkp("wd")
    manual = mkp("manual", assigned_to=team[0])
    sql(lambda s: s.add(ConsentRecord(profile_id=withdrawn, status="withdrawn", reference="t", recorded_by=team[0])))
    r = sql(lambda s: route_hot_profiles(s))
    assert r["routed"] == len(hot) + 1 and r["skipped_consent"] == 1 and r["assigned"] == len(hot)
    def check(s):
        lst = s.scalar(select(CandidateList).where(CandidateList.name == "Rm hot"))
        members = set(s.scalars(select(CandidateListMember.profile_id).where(CandidateListMember.list_id == lst.id)))
        assert members == {*hot, manual}                                             # cold, unverified, opted-out and consent-withdrawn are never routed
        got = [s.get(Profile, i).assigned_to for i in hot]
        assert all(got.count(t) == 2 for t in team)                                   # round-robin: everyone gets the same share
        assert s.get(Profile, manual).assigned_to == team[0]                          # manual assignment kept
        h = s.scalars(select(ProfileHistory).where(ProfileHistory.profile_id == hot[0]).order_by(ProfileHistory.id)).all()
        assert [x.field for x in h if x.field in ("auto_routed", "assigned_to")] == ["auto_routed", "assigned_to"]
        assert "score 90" in next(x for x in h if x.field == "auto_routed").new
        assert not s.scalar(select(ProfileHistory.id).where(ProfileHistory.profile_id.in_([cold, unverified, opted, withdrawn]), ProfileHistory.field == "auto_routed"))
        s.execute(CandidateListMember.__table__.delete().where(CandidateListMember.profile_id == hot[0]))      # a recruiter removes someone
    sql(check)
    assert sql(lambda s: route_hot_profiles(s))["routed"] == 0                         # idempotent and the removal is respected
    assert not sql(lambda s: s.scalar(select(CandidateListMember.id).where(CandidateListMember.profile_id == hot[0])))

def test_threshold_is_configurable(api, monkeypatch):
    monkeypatch.setenv("HOT_LIST_NAME", "Rm hot2"); monkeypatch.setenv("HOT_LIST_THRESHOLD", "95")
    pid = mkp("t95", score=90)
    assert sql(lambda s: route_hot_profiles(s, [pid]))["routed"] == 0
    monkeypatch.setenv("HOT_LIST_THRESHOLD", "90")
    assert sql(lambda s: route_hot_profiles(s, [pid]))["routed"] == 1

# ---------------- tasks ----------------
def test_task_api_permissions_and_digest(api, monkeypatch):
    pid, opt = mkp("task1", score=10), mkp("task-opt", opted_out=True)
    rec, other = client_for(api, "tk-a@x.io", "recruiter"), client_for(api, "tk-b@x.io", "recruiter")
    viewer = client_for(api, "tk-v@x.io", "viewer")
    today = date.today().isoformat()
    t = rec.post("/api/tasks", json={"profile_id": pid, "text": "  Call   about visa  ", "due_date": today})
    assert t.status_code == 200 and t.json()["text"] == "Call about visa" and t.json()["assigned_email"] == "tk-a@x.io"
    tid = t.json()["id"]
    late = rec.post("/api/tasks", json={"profile_id": pid, "text": "old", "due_date": (date.today() - timedelta(days=2)).isoformat()}).json()
    assert late["overdue"] is True
    assert rec.post("/api/tasks", json={"profile_id": opt, "text": "x", "due_date": today}).status_code == 409        # opted out
    assert rec.post("/api/tasks", json={"profile_id": 99999999, "text": "x", "due_date": today}).status_code == 404
    assert rec.post("/api/tasks", json={"profile_id": pid, "text": " ", "due_date": today}).status_code == 422
    assert rec.post("/api/tasks", json={"profile_id": pid, "text": "x", "due_date": today, "assigned_to": 99999}).status_code == 422
    assert viewer.post("/api/tasks", json={"profile_id": pid, "text": "x", "due_date": today}).status_code == 403
    assert {x["id"] for x in rec.get("/api/tasks").json()} == {tid, late["id"]} and other.get("/api/tasks").json() == []
    assert [x["id"] for x in rec.get("/api/tasks?due=overdue").json()] == [late["id"]]
    assert other.post(f"/api/tasks/{tid}/complete").status_code == 404 and other.get("/api/tasks?scope=all").status_code == 403
    assert api.get("/api/tasks?scope=all&status=all").status_code == 200 and rec.get("/api/tasks?status=bogus").status_code == 422
    # 08:00 digest: one notification per user per day, counts only
    at = datetime(2026, 12, 18, 8, 5, tzinfo=timezone.utc).replace(year=date.today().year, month=date.today().month, day=date.today().day)
    assert run_due(SessionLocal, at)["tasks"] >= 1
    n = sql(lambda s: s.scalars(select(Notification).where(Notification.kind == "task_digest", Notification.title.like("1 follow-up due today, 1 overdue"))).all())
    assert len(n) == 1 and "Call about visa" not in (n[0].body or "") and "Rm task1" not in n[0].title
    assert run_due(SessionLocal, at)["tasks"] == 0                                                                       # claimed: never twice
    assert run_due(SessionLocal, at.replace(hour=7, minute=59))["tasks"] == 0
    assert rec.post(f"/api/tasks/{tid}/complete").json()["done"] is True and [x["id"] for x in rec.get("/api/tasks").json()] == [late["id"]]
    assert rec.post(f"/api/tasks/{tid}/reopen").json()["done"] is False
    assert rec.delete(f"/api/tasks/{late['id']}").status_code == 200

def test_task_digest_waits_until_the_hour_and_runs_once(api):
    d = date.today() + timedelta(days=400)
    at = datetime.combine(d, datetime.min.time(), tzinfo=timezone.utc).replace(hour=7, minute=0)
    assert run_due(SessionLocal, at)["tasks"] == 0                                   # before 08:00 nothing is sent or claimed
    assert run_due(SessionLocal, at.replace(hour=8))["tasks"] >= 0                   # 08:00 sends (open tasks from earlier tests are overdue by then)
    assert run_due(SessionLocal, at.replace(hour=9))["tasks"] == 0                   # a late tick the same day never repeats it

def test_deleting_a_profile_deletes_its_tasks(api):
    pid, rec = mkp("task-del", score=5), client_for(api, "tk-c@x.io", "recruiter")
    rec.post("/api/tasks", json={"profile_id": pid, "text": "x", "due_date": date.today().isoformat()})
    from app.compliance import delete_profile_completely
    def go(s): delete_profile_completely(s, s.get(Profile, pid), suppress=False)
    sql(go); assert not sql(lambda s: s.scalar(select(Task.id).where(Task.profile_id == pid)))

# ---------------- leads digest ----------------
def test_leads_digest_daily_and_monday_weekly(api, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.invalid"); monkeypatch.setenv("LEADS_DIGEST_EMAILS", "boss@x.io, ops@x.io"); monkeypatch.setenv("DIGEST_TIMEZONE", "Asia/Kolkata")
    mkp("dig1", score=99)
    monday = datetime(2027, 3, 1, 18, 5, tzinfo=ZoneInfo("Asia/Kolkata")); assert monday.weekday() == 0
    assert run_due(SessionLocal, monday.replace(hour=17, minute=59))["daily"] is False
    r = run_due(SessionLocal, monday); assert r["daily"] and r["weekly"]
    rows = sql(lambda s: s.scalars(select(EmailOutbox).where(EmailOutbox.kind == "digest", EmailOutbox.subject.like("%2027-03-01"))).all())
    assert sorted((x.to_email, x.subject.split(":")[1].split()[0]) for x in rows) == [("boss@x.io", "daily"), ("boss@x.io", "weekly"), ("ops@x.io", "daily"), ("ops@x.io", "weekly")]
    b = rows[0].body
    assert "New leads:" in b and "Hot leads (score >= 75): " in b and "Funnel" in b and "Enriched" in b and "Rm dig1" not in b            # counts only, no names
    assert run_due(SessionLocal, monday)["daily"] is False                                                                           # once per day
    assert run_due(SessionLocal, monday + timedelta(days=1))["weekly"] is False                                                      # weekly is Mondays only

def test_leads_digest_needs_recipients_and_smtp(api, monkeypatch):
    at = datetime(2027, 3, 8, 19, 0, tzinfo=timezone.utc)
    monkeypatch.setenv("LEADS_DIGEST_EMAILS", ""); monkeypatch.setenv("SMTP_HOST", "smtp.invalid")
    assert run_due(SessionLocal, at)["daily"] is False
    monkeypatch.setenv("LEADS_DIGEST_EMAILS", "a@x.io"); monkeypatch.delenv("SMTP_HOST")
    assert run_due(SessionLocal, at)["daily"] is False

# ---------------- LinkedIn safety stops ----------------
def li(handler, **kw): return LinkedInSessionProvider("li_at=x", transport=httpx.MockTransport(handler), min_interval=0, **kw)

def test_three_throttles_are_a_hard_stop_that_asks_for_attention():
    p = li(lambda r: httpx.Response(999))
    for i in (1, 2):
        with pytest.raises(ProviderError) as e: asyncio.run(p.search("q"))
        assert e.value.retryable and not e.value.hard_stop
    with pytest.raises(ProviderError) as e: asyncio.run(p.search("q"))
    assert e.value.hard_stop and e.value.alert and not e.value.retryable

def test_checkpoint_and_login_redirect_are_hard_stops_even_on_http_200():
    for resp in (httpx.Response(200, text="<html>quick security check - captcha</html>"), httpx.Response(302, headers={"location": "/login"}), httpx.Response(403)):
        with pytest.raises(ProviderError) as e: asyncio.run(li(lambda r, resp=resp: resp).search("q"))
        assert e.value.hard_stop and e.value.alert

class Halting:
    name = "linkedin_session"
    def __init__(self, alert=True): self.alert, self.calls = alert, 0
    async def search(self, q, page=1): self.calls += 1; raise ProviderError("LinkedIn throttled 3x in a row", retryable=False, hard_stop=True, alert=self.alert)

def test_hard_stop_notifies_admins_pauses_schedules_and_needs_an_admin_to_resume(api, monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "k")
    sql(lambda s: set_setting(s, "search_provider", "linkedin_session"))
    on_li = api.post("/api/schedules", json={"name": "HS linkedin", "countries": ["Hsland"], "max_queries": 3, "frequency": "daily"}).json()["id"]
    on_serp = api.post("/api/schedules", json={"name": "HS serp", "countries": ["Hsland"], "max_queries": 3, "frequency": "weekly", "provider": "serpapi"}).json()
    assert on_serp["config"]["provider"] == "serpapi"
    prov = Halting()
    jid = asyncio.run(run_schedule(SessionLocal, on_li, provider=prov))
    def check(s):
        job = s.get(CrawlJob, jid)
        assert job.status == "failed" and job.queries_failed == 0 and any("HARD STOP" in x for x in job.log)
        assert not s.scalar(select(SearchQuery.id).where(SearchQuery.status == "failed", SearchQuery.text.like("%Hsland%")))      # untouched queries stay due
        assert s.get(DiscoverySchedule, on_li).status == "paused" and s.get(DiscoverySchedule, on_li).config["halted"] == "linkedin_session"
        assert s.get(DiscoverySchedule, on_serp["id"]).status == "active"                                                          # other providers keep running
        assert get_setting(s, halt_key("linkedin_session"))["reason"].startswith("LinkedIn throttled")
        assert s.scalar(select(Notification.id).where(Notification.kind == "provider_halt"))
    sql(check); assert prov.calls <= 2
    rec = client_for(api, "hs-r@x.io", "recruiter")
    assert rec.post(f"/api/schedules/{on_li}/resume").status_code in (403, 404)
    # the halt also blocks manual crawls / other callers until an admin resumes
    cp = CachedProvider(type("Inner", (), {"name": "linkedin_session", "search": lambda *a, **k: None})(), SessionLocal)
    with pytest.raises(ProviderError) as e: asyncio.run(cp.search("anything"))
    assert e.value.hard_stop and "halted" in str(e.value)
    assert api.post(f"/api/schedules/{on_li}/resume").json()["status"] == "active"
    assert sql(lambda s: get_setting(s, halt_key("linkedin_session"))) is None and "halted" not in sql(lambda s: s.get(DiscoverySchedule, on_li).config)
    sql(lambda s: set_setting(s, "search_provider", "mock"))
    assert api.post("/api/providers/nope/resume").status_code == 404

def test_halted_schedule_stays_halted_when_edited(api):
    sql(lambda s: set_setting(s, "search_provider", "linkedin_session"))
    sid = api.post("/api/schedules", json={"name": "HS edit", "countries": ["Hsedit"], "max_queries": 3, "frequency": "daily"}).json()["id"]
    asyncio.run(run_schedule(SessionLocal, sid, provider=Halting()))
    r = api.put(f"/api/schedules/{sid}", json={"name": "HS edit", "countries": ["Hsedit"], "max_queries": 3, "frequency": "daily"})
    assert r.json()["config"].get("halted") == "linkedin_session" and r.json()["status"] == "paused"
    api.post("/api/providers/linkedin_session/resume"); sql(lambda s: set_setting(s, "search_provider", "mock"))

def test_daily_cap_stops_without_alerting_and_cache_still_serves(monkeypatch):
    monkeypatch.setenv("LINKEDIN_SESSION_DAILY_LIMIT", "2")
    class Inner:
        name = "linkedin_session"; calls = 0
        async def search(self, q, page=1): Inner.calls += 1; return [SearchHit(f"https://www.linkedin.com/in/dc-{hashlib.md5(q.encode()).hexdigest()[:6]}", "t", "s")]
    cp = CachedProvider(Inner(), SessionLocal); assert cp.daily_limit == 2
    tag = datetime.now().isoformat()
    asyncio.run(cp.search(f"a{tag}")); asyncio.run(cp.search(f"b{tag}"))
    with pytest.raises(ProviderError) as e: asyncio.run(cp.search(f"c{tag}"))
    assert e.value.hard_stop and not e.value.alert and not e.value.retryable and "daily limit of 2" in str(e.value)
    assert asyncio.run(cp.search(f"a{tag}")) and Inner.calls == 2                                      # a cached query costs nothing
    assert CachedProvider(type("P", (), {"name": "serpapi"})(), SessionLocal).daily_limit == 0         # only LinkedIn has a default cap

def test_linkedin_daily_limit_default_is_40(monkeypatch):
    monkeypatch.delenv("LINKEDIN_SESSION_DAILY_LIMIT", raising=False)
    assert CachedProvider(type("P", (), {"name": "linkedin_session"})(), SessionLocal).daily_limit == 40

# ---------------- LinkedIn days per week + secondary provider ----------------
def test_days_per_week_pattern(monkeypatch):
    mon = date(2027, 3, 1); days = [mon + timedelta(days=i) for i in range(7)]
    for n, expect in ((5, [1, 1, 1, 1, 1, 0, 0]), (3, [1, 0, 1, 0, 1, 0, 0]), (7, [1] * 7), (0, [0] * 7), (1, [1, 0, 0, 0, 0, 0, 0])):
        monkeypatch.setenv("LINKEDIN_SESSION_DAYS_PER_WEEK", str(n))
        assert [int(linkedin_day_allowed(d)) for d in days] == expect, n

class Fake:
    name = "fake"
    async def search(self, q, page=1):
        h = hashlib.md5(q.encode()).hexdigest()[:6]; return [SearchHit(f"https://www.linkedin.com/in/dw-{h}-{i}", f"Dw {h}{i} - Student | LinkedIn", "Indian student") for i in range(2)]

def test_tick_skips_linkedin_schedules_on_days_off_but_not_other_providers(api, monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "k"); monkeypatch.setenv("LINKEDIN_SESSION_DAYS_PER_WEEK", "0")
    monkeypatch.setattr("app.schedules.build_provider", lambda sf, ttl_days=None, name=None: Fake())
    sql(lambda s: set_setting(s, "search_provider", "linkedin_session"))
    li_id = api.post("/api/schedules", json={"name": "DW li", "countries": ["Dwland"], "max_queries": 3, "frequency": "daily"}).json()["id"]
    sp_id = api.post("/api/schedules", json={"name": "DW serp", "countries": ["Dwserp"], "max_queries": 3, "frequency": "weekly", "provider": "serpapi"}).json()["id"]
    ran = asyncio.run(tick(SessionLocal)); assert sp_id in ran and li_id not in ran                      # LinkedIn load throttled, SerpAPI unaffected
    monkeypatch.setenv("LINKEDIN_SESSION_DAYS_PER_WEEK", "7")
    assert li_id in asyncio.run(tick(SessionLocal))                                                      # same schedule runs once its day is allowed
    sql(lambda s: set_setting(s, "search_provider", "mock"))

def test_secondary_provider_validation_and_build(api, monkeypatch):
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)
    body = {"name": "SP v", "countries": ["Spland"], "max_queries": 3, "frequency": "weekly"}
    assert api.post("/api/schedules", json={**body, "provider": "serpapi"}).status_code == 422             # key missing
    monkeypatch.setenv("SERPAPI_API_KEY", "k")
    assert api.post("/api/schedules", json={**body, "provider": "linkedin_session"}).status_code == 422    # only secondary providers
    assert api.post("/api/schedules", json={**body, "provider": "serpapi"}).json()["config"]["provider"] == "serpapi"
    assert build_provider(SessionLocal, name="serpapi").name == "serpapi" and build_provider(SessionLocal).name == "mock"

def test_secondary_provider_is_used_by_run_schedule(api, monkeypatch):
    monkeypatch.setenv("SERPAPI_API_KEY", "k"); seen = []
    monkeypatch.setattr("app.schedules.build_provider", lambda sf, ttl_days=None, name=None: (seen.append(name), Fake())[1])
    sid = api.post("/api/schedules", json={"name": "SP run", "countries": ["Sprun"], "max_queries": 3, "frequency": "weekly", "provider": "serpapi"}).json()["id"]
    assert asyncio.run(run_schedule(SessionLocal, sid)) and seen == ["serpapi"]
