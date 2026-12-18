import pytest
from fastapi.testclient import TestClient

def _imp(api, rows): assert api.post("/api/enrichment/import", json={"consent_reference": "p4", "rows": rows}).status_code == 200
def pid(api, name): return api.get(f"/api/profiles?q={name}").json()["items"][0]["id"]

@pytest.fixture(scope="module")
def data(api):
    mk = lambda n, **k: {"linkedin_url": f"https://www.linkedin.com/in/p4-{n}", "name": f"P4 {n}", "country": "Ireland", "education_status": "student", "self_declared_indian": "yes", **k}
    _imp(api, [mk("a"), mk("b"), mk("c", graduation_year=2026)])
    for n in "abc": api.post(f"/api/profiles/{pid(api, 'P4 ' + n)}/notes", json={"body": "seed"})

def viewer(api):
    api.post("/api/users", json={"email": "p4v@x.io", "password": "viewer-pass-4", "role": "viewer"})
    v = TestClient(api.app); v.headers["Authorization"] = "Bearer " + v.post("/api/auth/login", json={"email": "p4v@x.io", "password": "viewer-pass-4"}).json()["token"]
    return v

def test_analytics_reconciles_with_profiles(api, data):
    a = api.get("/api/analytics/overview").json(); d = a["distributions"]
    assert a["totals"]["unique_profiles"] == api.get("/api/stats").json()["total"]
    assert sum(x["value"] for x in d["score"]) == sum(x["value"] for x in d["monthly"]) == sum(x["value"] for x in d["pipeline"]) == a["totals"]["unique_profiles"]
    assert [x["name"] for x in d["pipeline"]][:3] == ["discovered", "under_review", "shortlisted"] and a["api"]["cost"] >= 0
    assert any(x["name"] == "Ireland" for x in d["countries"])
    empty = api.get("/api/analytics/overview?date_from=2999-01-01").json()
    assert empty["totals"]["unique_profiles"] == 0 and empty["totals"]["discovery_success_rate"] is None     # no data is not "0%"
    assert api.get("/api/analytics/overview?date_from=2000-01-01&date_to=2999-01-01").json()["totals"]["unique_profiles"] == a["totals"]["unique_profiles"]

def test_notes_tags_assignment(api, data):
    p = pid(api, "P4 a"); v = viewer(api)
    assert v.post(f"/api/profiles/{p}/notes", json={"body": "x"}).status_code == 403
    assert api.post(f"/api/profiles/{p}/notes", json={"body": "  "}).status_code == 422
    nid = api.post(f"/api/profiles/{p}/notes", json={"body": "Strong ML background"}).json()["id"]
    assert api.post(f"/api/profiles/{p}/tags", json={"tag": "  ML   Engineer "}).json()["tag"] == "ml engineer"
    api.post(f"/api/profiles/{p}/tags", json={"tag": "ml engineer"})
    d = api.get(f"/api/profiles/{p}").json()
    assert d["tags"] == ["ml engineer"] and d["notes"][0]["author"] == "admin@x.io" and d["consent_status"] == "unknown"
    assert api.get("/api/profiles?tag=ML Engineer").json()["total"] == 1
    assert api.get("/api/tags").json()[0]["count"] >= 1
    me = api.get("/api/auth/me").json()["id"]; vid = v.get("/api/auth/me").json()["id"]
    assert api.put(f"/api/profiles/{p}/assign", json={"user_id": vid}).status_code == 422          # viewers cannot own candidates
    assert api.put(f"/api/profiles/{p}/assign", json={"user_id": me}).status_code == 200
    assert api.get(f"/api/profiles?assigned_to={me}").json()["total"] >= 1 and api.get(f"/api/profiles/{p}").json()["assigned_email"] == "admin@x.io"
    assert api.delete(f"/api/notes/{nid}").status_code == 200 and api.delete(f"/api/profiles/{p}/tags/ml engineer").status_code == 200

def test_consent_contact_and_optout_rules(api, data):
    p = pid(api, "P4 b"); lst = api.post("/api/lists", json={"name": "optout-list"}).json()["id"]
    api.post(f"/api/lists/{lst}/members", json={"profile_ids": [p]})
    contact = {"channel": "email", "summary": "Intro call booked via university careers fair", "lawful_basis": "Consent (form #12)"}
    assert api.post(f"/api/profiles/{p}/contacts", json={**contact, "lawful_basis": " "}).status_code == 422
    assert api.post(f"/api/profiles/{p}/contacts", json={**contact, "channel": "linkedin_dm"}).status_code == 422
    assert api.post(f"/api/profiles/{p}/consent", json={"status": "granted", "reference": ""}).status_code == 422
    assert api.post(f"/api/profiles/{p}/consent", json={"status": "granted", "reference": "form-12"}).status_code == 200
    assert api.post(f"/api/profiles/{p}/contacts", json=contact).status_code == 200
    api.post(f"/api/profiles/{p}/consent", json={"status": "withdrawn", "reference": "email 2026-12-04"})
    assert api.post(f"/api/profiles/{p}/contacts", json=contact).status_code == 409                    # withdrawn consent blocks logging contact
    d = api.get(f"/api/profiles/{p}").json(); assert d["consent_status"] == "withdrawn" and len(d["contacts"]) == 1 and len(d["consent"]) == 2
    api.post(f"/api/profiles/{p}/opt-out", json={"reason": "candidate request"})
    d = api.get(f"/api/profiles/{p}").json()
    assert d["opted_out"] and d["pipeline_status"] == "archived" and d["lists"] == []
    assert api.post(f"/api/profiles/{p}/consent", json={"status": "granted", "reference": "x"}).status_code == 409
    r = api.post("/api/profiles/bulk", json={"ids": [p], "action": "pipeline_status", "value": "shortlisted"}).json()
    assert r["changed"] == 0 and r["skipped"] == 1
    assert api.post(f"/api/lists/{lst}/members", json={"profile_ids": [p]}).json()["opted_out"] == 1

def test_lists(api, data):
    a, c = pid(api, "P4 a"), pid(api, "P4 c")
    assert api.post("/api/lists", json={"name": "UK engineers"}).status_code == 200 and api.post("/api/lists", json={"name": "UK engineers"}).status_code == 409
    lid = [l for l in api.get("/api/lists").json() if l["name"] == "UK engineers"][0]["id"]
    assert api.post(f"/api/lists/{lid}/members", json={"profile_ids": [a, c, c, 999999]}).json() == {"added": 2, "already": 0, "opted_out": 0, "missing": 1}
    assert api.post(f"/api/lists/{lid}/members", json={"profile_ids": [a]}).json()["already"] == 1
    assert {i["id"] for i in api.get(f"/api/lists/{lid}").json()["items"]} == {a, c}
    assert [l for l in api.get("/api/lists").json() if l["id"] == lid][0]["count"] == 2 and {"id": lid, "name": "UK engineers"} in api.get(f"/api/profiles/{a}").json()["lists"]
    api.delete(f"/api/lists/{lid}/members/{a}"); assert [l for l in api.get("/api/lists").json() if l["id"] == lid][0]["count"] == 1
    assert viewer(api).delete(f"/api/lists/{lid}").status_code == 403
    assert api.delete(f"/api/lists/{lid}").status_code == 200 and api.get(f"/api/lists/{lid}").status_code == 404

def test_suppression_removes_crm_data(api, data):
    p = pid(api, "P4 c"); api.post(f"/api/profiles/{p}/tags", json={"tag": "gone"}); api.post(f"/api/profiles/{p}/consent", json={"status": "granted", "reference": "r"})
    assert api.post("/api/suppress", params={"url": "https://www.linkedin.com/in/p4-c"}).status_code == 200
    assert api.get(f"/api/profiles/{p}").status_code == 404 and all(t["tag"] != "gone" for t in api.get("/api/tags").json())
