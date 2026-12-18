import pytest
from fastapi.testclient import TestClient
from app.scoring import DEFAULT_CONFIG, explain_score, normalize_config
from app.extraction import extract_from_hit

BASE = dict(education_status="student", country="Canada", nationality_status="explicit", university="UofT", degree="MBA",
            field_of_study="Finance", graduation_year=2027, name="A", headline="h")

def test_explanation_adds_up_and_never_credits_missing_data():
    r = explain_score({"name": "X"})
    assert r["score"] == round(sum(x["points"] for x in r["breakdown"]), 1) and r["category"] == "Needs verification"
    assert all(x["met"] == "no" for x in r["breakdown"] if x["criterion"] != "completeness")
    assert "No explicit evidence" in r["breakdown"][0]["reason"]
    full = explain_score({**BASE, "location": "Toronto", "current_job_title": "Analyst"})
    assert full["score"] == 100 and full["completeness"] == 100

def test_recruiter_criteria_change_the_score():
    cfg = normalize_config({"relevant_degrees": ["MBA"], "relevant_fields": ["Finance"], "graduation_years": [2027, 2028]})
    assert next(x for x in explain_score(BASE, cfg)["breakdown"] if x["criterion"] == "relevant_degree")["points"] == 15
    no = explain_score({**BASE, "degree": "PhD"}, cfg)["breakdown"]
    assert next(x for x in no if x["criterion"] == "relevant_degree")["points"] == 0 and "not in the relevant degrees" in next(x for x in no if x["criterion"] == "relevant_degree")["reason"]
    late = explain_score({**BASE, "graduation_year": 2024}, cfg)["breakdown"]
    assert next(x for x in late if x["criterion"] == "graduation")["points"] == 0
    alum = normalize_config({"alumni_credit": 0.4})
    assert next(x for x in explain_score({**BASE, "education_status": "alumni"}, alum)["breakdown"] if x["criterion"] == "studying_abroad")["points"] == 10

def test_config_validation():
    for bad in ({"weights": {"university": 50}}, {"bands": {"high": 50}}, {"nope": 1}, {"alumni_credit": 2}, {"graduation_years": [2030, 2020]}, {"completeness_fields": ["ssn"]}):
        with pytest.raises(ValueError): normalize_config(bad)

def test_mba_is_its_own_degree():
    assert extract_from_hit("A - MBA Candidate | LinkedIn", "Indian student", "u", [], [])["degree"].value == "MBA"

def _imp(api, rows): assert api.post("/api/enrichment/import", json={"consent_reference": "p3", "rows": rows}).status_code == 200

@pytest.fixture(scope="module")
def data(api):
    mk = lambda n, **k: {"linkedin_url": f"https://www.linkedin.com/in/p3-{n}", "name": f"P3 {n}", "education_status": "student", "self_declared_indian": "yes", **k}
    _imp(api, [mk("uk-cs", country="United Kingdom", field_of_study="Computer Science", degree="Master's", university="U Leeds", graduation_year=2026),
               mk("ca-mba", country="Canada", degree="MBA", university="U Toronto", current_job_title="Analyst"),
               mk("de-eng", country="Germany", field_of_study="Mechanical Engineering", degree="Bachelor's", university="TU Munich"),
               mk("au-27", country="Australia", degree="Master's", university="U Melbourne", graduation_year=2027),
               {"linkedin_url": "https://www.linkedin.com/in/p3-unknown", "name": "P3 unknown", "country": "Ireland"}])

def n(api, q): return api.get(f"/api/profiles?{q}").json()["total"]

def test_advanced_filters_and_the_four_example_searches(api, data):
    assert n(api, "q=P3&country=United Kingdom&field=Computer Science&nationality=explicit") == 1      # Indian CS graduates in the UK
    assert n(api, "q=P3&degree=MBA&country=Canada") == 1                                            # Indian MBA students in Canada
    assert n(api, "q=P3&country=Germany&field=Mechanical Engineering") == 1                         # engineering in Germany
    assert n(api, "q=P3&year=2027&country=Australia") == 1                                          # graduating 2027 in Australia
    assert n(api, "q=P3&nationality=unknown") == 1 and n(api, "q=P3&nationality=explicit") == 4
    assert n(api, "q=P3&has_work_experience=true") == 1 and n(api, "q=P3&has_work_experience=false") == 4
    assert n(api, "q=P3&min_completeness=60") >= 1 and n(api, "q=P3&min_score=999") == 0
    assert n(api, "q=P3&discovered_from=2999-01-01") == 0 and n(api, "q=P3&discovered_from=2000-01-01&discovered_to=2999-01-01") == 5
    names = [p["name"] for p in api.get("/api/profiles?q=P3&sort=name&order=asc").json()["items"]]
    assert names == sorted(names)
    assert api.get("/api/profiles?sort=bogus").status_code == 422

def test_saved_searches_and_history(api, data):
    body = {"name": "UK CS", "filters": {"country": "United Kingdom", "field": "Computer Science", "nationality": "explicit"}, "sort": "name", "order": "asc"}
    assert api.post("/api/saved-searches", json=body).status_code == 200
    assert api.post("/api/saved-searches", json=body).status_code == 409
    assert api.post("/api/saved-searches", json={**body, "name": "x", "sort": "bogus"}).status_code == 422
    sid = [s for s in api.get("/api/saved-searches").json() if s["name"] == "UK CS"][0]["id"]
    run = api.get(f"/api/saved-searches/{sid}/run").json()
    assert run["total"] == 1 and run["items"][0]["name"] == "P3 uk-cs"
    assert [s for s in api.get("/api/saved-searches").json() if s["id"] == sid][0]["last_count"] == 1
    for _ in range(2): api.get("/api/profiles?country=Canada&track=true")
    api.get("/api/profiles?country=Germany&track=true"); api.get("/api/profiles?page=2")
    hist = api.get("/api/search-history").json()
    assert [h["filters"] for h in hist[:2]] == [{"country": "Germany"}, {"country": "Canada"}]       # deduped, page changes untracked
    assert api.delete(f"/api/saved-searches/{sid}").status_code == 200

def test_bulk_actions_and_permissions(api, data):
    ids = [p["id"] for p in api.get("/api/profiles?q=P3&nationality=explicit").json()["items"]]
    r = api.post("/api/profiles/bulk", json={"ids": ids[:2], "action": "pipeline_status", "value": "shortlisted"}).json()
    assert r == {"matched": 2, "changed": 2, "skipped": 0} and n(api, "pipeline_status=shortlisted&q=P3") == 2
    assert api.post("/api/profiles/bulk", json={"ids": ids[:2], "action": "pipeline_status", "value": "shortlisted"}).json()["changed"] == 0
    r = api.post("/api/profiles/bulk", json={"filters": {"q": "P3", "country": "Germany"}, "action": "verification_status", "value": "needs_verification"}).json()
    assert r["changed"] == 1
    assert api.post("/api/profiles/bulk", json={"ids": ids, "action": "verification_status", "value": "verified"}).status_code == 422   # needs a source
    assert api.post("/api/profiles/bulk", json={"ids": ids, "filters": {}, "action": "pipeline_status", "value": "placed"}).status_code == 422
    assert api.post("/api/profiles/bulk", json={"ids": ids, "action": "pipeline_status", "value": "hired!"}).status_code == 422
    api.post("/api/users", json={"email": "bulkv@x.io", "password": "viewer-pass-2", "role": "viewer"})
    v = TestClient(api.app); v.headers["Authorization"] = "Bearer " + v.post("/api/auth/login", json={"email": "bulkv@x.io", "password": "viewer-pass-2"}).json()["token"]
    assert v.post("/api/profiles/bulk", json={"ids": ids, "action": "pipeline_status", "value": "placed"}).status_code == 403
    assert "bulk pipeline_status" in [a["action"] for a in api.get("/api/audit").json()]

def test_scoring_config_endpoint_rescores_and_preview_is_side_effect_free(api, data):
    top = lambda: api.get("/api/profiles?q=P3 ca-mba").json()["items"][0]
    before = top()["score"]
    prev = api.post("/api/scoring/preview", json={"config": {"weights": {"indian_background": 0, "studying_abroad": 25, "university": 15, "relevant_degree": 15, "graduation": 10, "work_experience": 10, "completeness": 25}}}).json()
    assert prev["total"] >= 5 and top()["score"] == before                      # preview saved nothing
    assert api.put("/api/scoring/config", json={"config": {"weights": {"university": 90}}}).status_code == 422
    try:
        r = api.put("/api/scoring/config", json={"config": {"relevant_degrees": ["PhD"]}}).json()
        assert r["rescored"] >= 5
        p = top(); assert p["score"] == before - 15
        assert [x for x in p["score_breakdown"] if x["criterion"] == "relevant_degree"][0]["reason"] == "MBA is not in the relevant degrees"
    finally:
        assert api.put("/api/scoring/config", json={"config": {}}).status_code == 200
    assert top()["score"] == before
