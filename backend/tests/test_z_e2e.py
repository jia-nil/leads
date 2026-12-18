"""One continuous scenario across every module. Runs last so it cannot disturb the focused tests."""
import asyncio, csv, hashlib, io
from fastapi.testclient import TestClient
from app.db import SessionLocal
from app.providers import SearchHit
from app.schedules import tick

class Fake:
    name = "fake"
    async def search(self, q, page=1):
        h = hashlib.md5(q.encode()).hexdigest()[:6]
        return [SearchHit(f"https://www.linkedin.com/in/e2e-sched-{h}-{i}", f"E2E Sched {h}{i} - MS Student - University of Leeds | LinkedIn", "Indian student at University of Leeds, United Kingdom. Class of 2027.") for i in range(2)]

def team_client(api, email, role):
    api.post("/api/users", json={"email": email, "password": "e2e-password-1", "role": role})
    c = TestClient(api.app); c.headers["Authorization"] = "Bearer " + c.post("/api/auth/login", json={"email": email, "password": "e2e-password-1"}).json()["token"]; return c
def rows(resp): return list(csv.DictReader(io.StringIO(resp.text)))

def test_complete_recruitment_workflow(api, monkeypatch):
    rec, viewer = team_client(api, "e2e-rec@x.io", "recruiter"), team_client(api, "e2e-view@x.io", "viewer")

    # 1. Discovery through the search-provider layer: reconciled counts, and repeating it never duplicates profiles
    assert rec.post("/api/crawl", json={"max_queries": 2}).status_code == 200
    job = rec.get("/api/jobs").json()[0]; assert job["status"] == "completed" and job["trigger"] == "manual"
    for r in rec.get("/api/jobs/%d/results" % job["id"]).json(): assert r["discovered"] == r["rejected"] + r["duplicates"] + r["new_profiles"] + r["updated_profiles"]
    total = api.get("/api/stats").json()["total"]; rec.post("/api/crawl", json={"max_queries": 2})
    assert api.get("/api/stats").json()["total"] == total and rec.get("/api/profiles?q=Aarav Shah").json()["total"] == 1

    # 2. Consented import, then evidence-based verification of Indian background
    imp = [{"linkedin_url": f"https://www.linkedin.com/in/e2e-{n}", "name": f"E2E {n}", "country": c, "university": u, "degree": d, "education_status": "student", "headline": h, "self_declared_indian": ind}
           for n, c, u, d, h, ind in [("ana", "Canada", "U Toronto", "MBA", "Python and SQL analyst", "yes"), ("raj", "Canada", "McGill", "MBA", "Python developer", "yes"),
                                       ("lee", "United Kingdom", "U Leeds", "Master's", "Marketing", "yes"), ("sam", "Canada", "U Toronto", "MBA", "Python SQL", "")]]
    assert rec.post("/api/enrichment/import", json={"consent_reference": "e2e-form-1", "rows": imp}).json()["created"] == 4
    sam = rec.get("/api/profiles?q=E2E sam").json()["items"][0]; assert sam["nationality_status"] == "unknown"
    assert rec.post(f"/api/profiles/{sam['id']}/verify", json={"status": "verified", "evidence": "States 'Indian national'", "source_url": "https://www.linkedin.com/in/e2e-sam", "fields": ["nationality_status"]}).json()["score"] == sam["score"] + 20

    # 3. Search, save, shortlist in bulk, tag, assign, note
    flt = {"q": "E2E", "country": "Canada", "nationality": "explicit"}
    assert rec.get("/api/profiles", params=flt).json()["total"] == 3
    rec.post("/api/saved-searches", json={"name": "E2E Canada", "filters": flt}); sid = [s for s in rec.get("/api/saved-searches").json() if s["name"] == "E2E Canada"][0]["id"]
    assert rec.get(f"/api/saved-searches/{sid}/run").json()["total"] == 3
    assert rec.post("/api/profiles/bulk", json={"filters": flt, "action": "pipeline_status", "value": "shortlisted"}).json()["changed"] == 3
    me = rec.get("/api/auth/me").json()["id"]; ana = rec.get("/api/profiles?q=E2E ana").json()["items"][0]["id"]
    rec.post(f"/api/profiles/{ana}/tags", json={"tag": "priority"}); rec.put(f"/api/profiles/{ana}/assign", json={"user_id": me}); rec.post(f"/api/profiles/{ana}/notes", json={"body": "Great fit"})
    assert rec.get("/api/profiles?tag=priority&q=E2E").json()["total"] == 1 and rec.get(f"/api/profiles/{ana}").json()["assigned_email"] == "e2e-rec@x.io"

    # 4. Vacancy, matching, human review, job shortlist, exports
    v = rec.post("/api/vacancies", json={"title": "E2E Analyst", "employer": "Acme", "country": "Canada", "required_degrees": ["MBA"], "required_skills": ["python", "sql"]}).json()
    assert rec.post(f"/api/vacancies/{v['id']}/match").json()["evaluated"] >= 4
    m = rec.get(f"/api/vacancies/{v['id']}/matches?size=200").json()["items"]; mine = [x for x in m if x["profile"]["name"].startswith("E2E ") and x["profile"]["name"] in ("E2E ana", "E2E raj", "E2E lee")]
    assert [x["profile"]["name"] for x in mine][0] == "E2E ana" and mine[0]["match_score"] > mine[-1]["match_score"]
    assert rec.post(f"/api/vacancies/{v['id']}/matches/{ana}/review", json={"status": "approved"}).status_code == 200
    assert rec.get(f"/api/profiles/{ana}").json()["pipeline_status"] == "shortlisted"                                 # approving moved nobody
    lid = rec.post("/api/lists", json={"name": "E2E shortlist", "job_id": v["id"]}).json()["id"]; rec.post(f"/api/lists/{lid}/members", json={"profile_ids": [ana]})
    exp = rows(rec.get(f"/api/vacancies/{v['id']}/matches/export?review=approved")); assert [r["name"] for r in exp] == ["E2E ana"] and exp[0]["review_status"] == "approved"
    assert len(rows(rec.get("/api/export?q=E2E"))) >= 4 and rec.get(f"/api/lists/{lid}/export").status_code == 200

    # 5. Recurring discovery: scheduled run finds profiles, notifies the owner, skips duplicates next time
    monkeypatch.setattr("app.schedules.build_provider", lambda sf, ttl_days=None: Fake())
    rec.post("/api/schedules", json={"name": "E2E Leeds", "countries": ["United Kingdom"], "degrees": ["MS"], "frequency": "weekly", "max_queries": 5})
    asyncio.run(tick(SessionLocal))
    assert rec.get("/api/profiles?q=E2E Sched").json()["total"] == 4 and any("E2E Leeds" in n["title"] for n in rec.get("/api/notifications").json()["items"])
    asyncio.run(tick(SessionLocal)); assert rec.get("/api/profiles?q=E2E Sched").json()["total"] == 4

    # 6. Opt-out removes a candidate from lists, matches and exports
    rec.post(f"/api/profiles/{ana}/opt-out", json={"reason": "asked by email"})
    assert not rec.get(f"/api/lists/{lid}").json()["items"] and "E2E ana" not in rec.get("/api/export?q=E2E").text
    rec.post(f"/api/vacancies/{v['id']}/match"); assert "E2E ana" not in [x["profile"]["name"] for x in rec.get(f"/api/vacancies/{v['id']}/matches?size=200").json()["items"]]

    # 7. Deletion: request -> admin approval -> gone everywhere and cannot be re-collected
    raj = rec.get("/api/profiles?q=E2E raj").json()["items"][0]["id"]
    rid = rec.post("/api/deletion-requests", json={"profile_id": raj, "reason": "Candidate asked for erasure"}).json()["id"]
    assert rec.post(f"/api/deletion-requests/{rid}/approve", json={}).status_code == 403 and api.post(f"/api/deletion-requests/{rid}/approve", json={}).status_code == 200
    assert api.get(f"/api/profiles/{raj}").status_code == 404 and rec.post("/api/enrichment/import", json={"consent_reference": "again", "rows": [imp[1]]}).json()["rejected"] == 1

    # 8. Governance: viewers are read-only, retention is previewable, and everything above left an audit trail
    assert viewer.get("/api/profiles").status_code == 200 and viewer.post("/api/profiles/bulk", json={"ids": [ana], "action": "pipeline_status", "value": "placed"}).status_code == 403
    assert viewer.get("/api/export").status_code == 403 and viewer.get("/api/audit/search").status_code == 403
    assert api.post("/api/admin/retention/sweep?dry_run=true").json()["dry_run"] is True
    trail = " ".join(a["action"] for a in api.get("/api/audit/search?size=200").json()["items"])
    for needle in ("login", "/api/enrichment/import", "/api/profiles/bulk", "opt-out", "/api/export", "deletion completed"): assert needle in trail, needle
