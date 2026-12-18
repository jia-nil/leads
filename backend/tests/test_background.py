import asyncio, os, uuid
from datetime import timedelta
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from app import jobs
from app.db import SessionLocal
from app.models import BackgroundJob, JobFile, now

def rows():
    return [{"linkedin_url": f"https://www.linkedin.com/in/bg-{n}", "name": f"BG {n}", "country": "Canada", "degree": d, "headline": h, "education_status": "student", "self_declared_indian": "yes"}
            for n, d, h in [("a", "MBA", "Python and SQL analyst"), ("b", "MBA", "Python developer"), ("c", "PhD", "Biologist")]]
VAC = {"employer": "Acme", "country": "Canada", "required_degrees": ["MBA"], "required_skills": ["python", "sql"]}

@pytest.fixture(scope="module")
def data(api):
    api.post("/api/enrichment/import", json={"consent_reference": "bg-test", "rows": rows()})
    return {"a": api.post("/api/vacancies", json={"title": "BG inline", **VAC}).json()["id"], "b": api.post("/api/vacancies", json={"title": "BG background", **VAC}).json()["id"]}

def done(api, job):
    j = api.get(f"/api/background-jobs/{job['id']}").json(); assert j["status"] == "done", j; return j
def bg_scores(api, vid):
    items = api.get(f"/api/vacancies/{vid}/matches?size=200").json()["items"]
    return sorted((i["profile"]["name"], i["match_score"]) for i in items if i["profile"]["name"].startswith("BG "))

def test_matching_in_the_background_gives_the_same_answer_as_matching_inline(api, data):
    inline = api.post(f"/api/vacancies/{data['a']}/match").json(); assert "evaluated" in inline
    r = api.post(f"/api/vacancies/{data['b']}/match?background=true"); assert r.status_code == 202
    j = done(api, r.json()["job"])
    assert j["kind"] == "match" and j["result"]["evaluated"] == inline["evaluated"] and j["done"] == j["total"] == inline["evaluated"]
    assert bg_scores(api, data["a"]) == bg_scores(api, data["b"]) and len(bg_scores(api, data["b"])) == 3

def test_big_jobs_switch_to_the_background_automatically(api, data, monkeypatch):
    monkeypatch.setenv("BACKGROUND_THRESHOLD", "2")
    assert api.get("/api/export?fmt=csv&q=BG").status_code == 202 and api.post(f"/api/vacancies/{data['a']}/match").status_code == 202
    monkeypatch.setenv("BACKGROUND_THRESHOLD", "100000")
    assert api.get("/api/export?fmt=csv&q=BG").status_code == 200 and "evaluated" in api.post(f"/api/vacancies/{data['a']}/match").json()

def test_background_export_matches_the_inline_file_and_stays_private(api, data):
    inline = api.get("/api/export?fmt=csv&q=BG"); assert inline.status_code == 200
    r = api.get("/api/export?fmt=csv&q=BG&background=true"); assert r.status_code == 202
    job = done(api, r.json()["job"]); assert job["has_file"] and job["result"]["rows"] == 3
    file = api.get(f"/api/background-jobs/{job['id']}/download"); assert file.status_code == 200 and file.headers["content-disposition"].startswith("attachment") and file.content == inline.content
    xlsx = api.get(f"/api/vacancies/{data['a']}/matches/export?fmt=xlsx&background=true"); assert done(api, xlsx.json()["job"])["has_file"]
    api.post("/api/users", json={"email": "bg-other@x.io", "password": "other-pass-12345", "role": "recruiter"}); api.post("/api/users", json={"email": "bg-view@x.io", "password": "view-pass-12345", "role": "viewer"})
    tok = lambda e, p: TestClient(api.app).post("/api/auth/login", json={"email": e, "password": p}).json()["token"]
    other = TestClient(api.app); other.headers["Authorization"] = "Bearer " + tok("bg-other@x.io", "other-pass-12345")
    assert other.get(f"/api/background-jobs/{job['id']}").status_code == 404 and other.get(f"/api/background-jobs/{job['id']}/download").status_code == 404
    assert job["id"] not in [x["id"] for x in other.get("/api/background-jobs").json()] and job["id"] in [x["id"] for x in api.get("/api/background-jobs").json()]
    viewer = TestClient(api.app); viewer.headers["Authorization"] = "Bearer " + tok("bg-view@x.io", "view-pass-12345")
    assert viewer.get("/api/export?background=true").status_code == 403

def test_saving_scoring_settings_can_rescore_in_the_background(api, data):
    prof = lambda: api.get("/api/profiles?q=BG a").json()["items"][0]["score"]; before = prof()
    try:
        r = api.put("/api/scoring/config?background=true", json={"config": {"relevant_degrees": ["PhD"]}}); assert r.status_code == 202 and r.json()["config"]["relevant_degrees"] == ["PhD"]
        j = done(api, r.json()["job"]); assert j["kind"] == "rescore" and j["result"]["rescored"] >= 3 and prof() == before - 15
    finally:
        assert api.put("/api/scoring/config", json={"config": {}}).status_code == 200
    assert prof() == before

def test_a_failed_job_says_so_without_leaking_internals(api, monkeypatch):
    def boom(): raise RuntimeError("password=hunter2 at /srv/secret/path")
    monkeypatch.setattr(jobs, "_handlers", boom)
    with SessionLocal() as s: j, _ = jobs.create_job(s, "export", 1, {}); jid = j.id
    jobs.run_job(jid)
    got = api.get(f"/api/background-jobs/{jid}").json()
    assert got["status"] == "failed" and "RuntimeError" in got["error"] and "hunter2" not in got["error"] and "/srv" not in got["error"]

def test_identical_queued_requests_share_one_job_and_a_job_runs_only_once(api, data):
    with SessionLocal() as s:
        a, created_a = jobs.create_job(s, "match", 1, {"vacancy_id": data["a"]}, dedupe_key="dup-test"); b, created_b = jobs.create_job(s, "match", 1, {"vacancy_id": data["a"]}, dedupe_key="dup-test")
        assert created_a and not created_b and a.id == b.id; jid = a.id
    jobs.run_job(jid); first = api.get(f"/api/background-jobs/{jid}").json(); assert first["status"] == "done"
    jobs.run_job(jid); assert api.get(f"/api/background-jobs/{jid}").json()["finished_at"] == first["finished_at"]          # a duplicate delivery is ignored
    with SessionLocal() as s: c, created_c = jobs.create_job(s, "match", 1, {"vacancy_id": data["a"]}, dedupe_key="dup-test"); assert created_c   # finished jobs do not block new ones

def test_stuck_jobs_are_failed_instead_of_waiting_forever(api):
    with SessionLocal() as s:
        running, _ = jobs.create_job(s, "match", 1, {}); queued, _ = jobs.create_job(s, "match", 1, {})
        r = s.get(BackgroundJob, running.id); r.status, r.heartbeat_at = "running", now() - timedelta(minutes=45)
        q = s.get(BackgroundJob, queued.id); q.created_at = now() - timedelta(minutes=30); s.commit(); ids = (running.id, queued.id)
    assert jobs.recover_stale_background_jobs(SessionLocal) >= 2
    assert [api.get(f"/api/background-jobs/{i}").json()["status"] for i in ids] == ["failed", "failed"]
    assert "worker stopped" in api.get(f"/api/background-jobs/{ids[0]}").json()["error"] and "No worker picked up" in api.get(f"/api/background-jobs/{ids[1]}").json()["error"]

def test_finished_exports_are_purged_because_they_hold_personal_data(api, data):
    job = done(api, api.get("/api/export?fmt=csv&q=BG&background=true").json()["job"])
    assert api.post("/api/admin/retention/sweep?dry_run=true").json()["job_files"] == 0                                   # fresh files stay
    with SessionLocal() as s: s.get(JobFile, job["id"]).created_at = now() - timedelta(hours=25); s.commit()
    assert api.post("/api/admin/retention/sweep?dry_run=true").json()["job_files"] >= 1 and api.get(f"/api/background-jobs/{job['id']}/download").status_code == 200
    assert api.post("/api/admin/retention/sweep?dry_run=false").json()["job_files"] >= 1
    r = api.get(f"/api/background-jobs/{job['id']}/download"); assert r.status_code == 404 and "expired" in r.json()["detail"]

def _redis_up():
    try:
        import redis; redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379")).ping(); return True
    except Exception: return False

@pytest.mark.skipif(not _redis_up(), reason="needs a Redis server (REDIS_URL)")
def test_job_goes_through_a_real_redis_queue_and_arq_worker(api, data, monkeypatch):
    from arq.worker import Worker
    from app.worker import background_job, WorkerSettings
    q = f"test-{uuid.uuid4().hex[:8]}"; monkeypatch.setenv("SCHEDULER_MODE", "arq"); monkeypatch.setenv("ARQ_QUEUE", q)
    r = api.post(f"/api/vacancies/{data['b']}/match?background=true"); assert r.status_code == 202
    jid = r.json()["job"]["id"]; assert api.get(f"/api/background-jobs/{jid}").json()["status"] == "queued"                # waiting in Redis, not run by the API
    async def burst():
        w = Worker(functions=[background_job], redis_settings=WorkerSettings.redis_settings, queue_name=q, burst=True, poll_delay=0.1, handle_signals=False)
        await w.main(); await w.close()
    asyncio.run(burst())
    j = api.get(f"/api/background-jobs/{jid}").json(); assert j["status"] == "done" and j["result"]["evaluated"] >= 3

def test_without_redis_the_api_process_runs_the_job_itself(api, data, monkeypatch):
    monkeypatch.setenv("SCHEDULER_MODE", "arq"); monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1")                    # nothing listens here
    r = api.post(f"/api/vacancies/{data['b']}/match?background=true"); assert r.status_code == 202 and done(api, r.json()["job"])["status"] == "done"
