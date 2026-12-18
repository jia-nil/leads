import csv, io
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from app.matching import match_candidate, summarize

JOB = {"required_degrees": ["MBA"], "required_fields": [], "required_skills": ["python", "sql"], "min_experience_years": 2, "country": "Canada"}
def crit(r, k): return next(x for x in r["breakdown"] if x["criterion"] == k)

def test_matching_separates_contradicted_from_unevidenced():
    r = match_candidate(JOB, {"degree": "MSc", "headline": "Uses Python daily", "country": "Ireland", "current_job_title": "Analyst"})
    assert crit(r, "degree")["status"] == "not_met" and crit(r, "skills")["status"] == "partial" and "no evidence on record for sql" in crit(r, "skills")["reason"]
    assert crit(r, "experience")["status"] == "partial" and "length is not" in crit(r, "experience")["reason"]
    assert crit(r, "country")["status"] == "not_met" and "relocate" in crit(r, "country")["reason"]
    empty = match_candidate(JOB, {})
    assert {x["status"] for x in empty["breakdown"]} == {"not_evidenced"} and empty["score"] == 0       # missing data never counts as a match
    s = summarize(r["breakdown"]); assert len(s["matching"]) == 2 and len(s["missing"]) == 2

def test_not_applicable_criteria_are_excluded_from_the_score():
    only_skill = {"required_skills": ["python"]}
    assert match_candidate(only_skill, {"headline": "python dev"})["score"] == 100 and len(match_candidate(only_skill, {})["breakdown"]) == 1
    full = match_candidate(JOB, {"degree": "MBA", "headline": "Python and SQL", "country": "Canada", "work_experience": [{"years": 1.5}, {"years": 1}]})
    assert full["score"] == 100 and crit(full, "experience")["status"] == "met"

@pytest.fixture(scope="module")
def vac(api):
    mk = lambda n, **k: {"linkedin_url": f"https://www.linkedin.com/in/p5-{n}", "name": f"P5 {n}", "education_status": "student", "self_declared_indian": "yes", "country": "Canada", **k}
    rows = [mk("best", degree="MBA", headline="Python and SQL analyst", work_experience=[{"years": 3}]), mk("mid", degree="MBA", headline="Python"), mk("low", degree="PhD"),
            mk("optout", degree="MBA", headline="Python SQL"), mk("rejected", degree="MBA", headline="Python SQL"), mk("evil", degree="MBA", headline="P5 evil", name='=HYPERLINK("http://evil.example")')]
    assert api.post("/api/enrichment/import", json={"consent_reference": "p5", "rows": rows}).status_code == 200
    pid = lambda n: api.get(f"/api/profiles?q=P5 {n}").json()["items"][0]["id"]
    api.post(f"/api/profiles/{pid('optout')}/opt-out", json={})
    api.post(f"/api/profiles/{pid('rejected')}/verify", json={"status": "rejected", "evidence": "wrong person"})
    r = api.post("/api/vacancies", json={"title": "Data Analyst", "employer": "Acme", "country": "Canada", "employment_type": "graduate_scheme", "required_degrees": ["MBA"],
                                          "required_skills": ["Python", "python", "SQL"], "min_experience_years": 2})
    assert r.status_code == 200; v = r.json(); v["pid"] = pid; return v

def test_vacancy_validation_and_permissions(api, vac):
    ok = {"title": "t", "employer": "e", "required_skills": ["x"]}
    assert api.post("/api/vacancies", json={"title": "t", "employer": "e"}).status_code == 422                       # nothing to match on
    assert api.post("/api/vacancies", json={**ok, "employment_type": "slave"}).status_code == 422
    assert api.post("/api/vacancies", json={**ok, "title": " "}).status_code == 422
    assert vac["required_skills"] == ["Python", "SQL"]                                                          # deduplicated
    api.post("/api/users", json={"email": "p5v@x.io", "password": "viewer-pass-5", "role": "viewer"})
    v = TestClient(api.app); v.headers["Authorization"] = "Bearer " + v.post("/api/auth/login", json={"email": "p5v@x.io", "password": "viewer-pass-5"}).json()["token"]
    assert v.get("/api/vacancies").status_code == 200 and v.post("/api/vacancies", json=ok).status_code == 403
    assert v.post(f"/api/vacancies/{vac['id']}/match").status_code == 403 and v.get("/api/export").status_code == 403
    assert v.post(f"/api/vacancies/{vac['id']}/matches/1/review", json={"status": "approved"}).status_code == 403

def test_matching_ranks_excludes_ineligible_and_keeps_human_review(api, vac):
    vid = vac["id"]; r = api.post(f"/api/vacancies/{vid}/match").json(); assert r["created"] >= 4
    m = api.get(f"/api/vacancies/{vid}/matches?size=200").json(); names = [i["profile"]["name"] for i in m["items"]]
    assert "P5 optout" not in names and "P5 rejected" not in names                                              # opted-out and rejected never matched
    top = {n: i for n, i in zip(names, m["items"])}
    assert top["P5 best"]["match_score"] > top["P5 mid"]["match_score"] > top["P5 low"]["match_score"] and names.index("P5 best") < names.index("P5 mid")
    assert top["P5 best"]["matching"] and top["P5 low"]["missing"] and not m["stale"]
    stage = top["P5 best"]["profile"]["pipeline_status"]; bid = top["P5 best"]["profile"]["id"]
    assert api.post(f"/api/vacancies/{vid}/matches/{bid}/review", json={"status": "approved", "note": "call next week"}).status_code == 200
    assert api.post(f"/api/vacancies/{vid}/matches/{bid}/review", json={"status": "hired"}).status_code == 422
    assert api.get(f"/api/profiles/{bid}").json()["pipeline_status"] == stage                                  # approval never moves a candidate
    api.post(f"/api/vacancies/{vid}/match")
    again = api.get(f"/api/vacancies/{vid}/matches?review=approved").json()
    assert again["total"] == 1 and again["items"][0]["review_note"] == "call next week"
    upd = {k: vac[k] for k in ("title", "employer", "country", "employment_type", "required_degrees", "required_skills", "min_experience_years")}
    api.put(f"/api/vacancies/{vid}", json={**upd, "required_skills": ["Python"]})
    assert api.get(f"/api/vacancies/{vid}/matches").json()["stale"]                                             # edited requirements -> scores are stale
    api.post(f"/api/vacancies/{vid}/match"); assert not api.get(f"/api/vacancies/{vid}/matches").json()["stale"]

def test_job_linked_list(api, vac):
    assert api.post("/api/lists", json={"name": "bad", "job_id": 99999}).status_code == 422
    lid = api.post("/api/lists", json={"name": "Data Analyst shortlist", "job_id": vac["id"]}).json()["id"]
    assert [l for l in api.get("/api/lists").json() if l["id"] == lid][0]["job_id"] == vac["id"]
    api.post(f"/api/lists/{lid}/members", json={"profile_ids": [vac["pid"]("best")]})
    vac["list_id"] = lid

def _rows(resp): return list(csv.reader(io.StringIO(resp.text)))

def test_exports_are_safe_scoped_and_logged(api, vac):
    r = api.get("/api/export?fmt=csv&q=P5"); rows = _rows(r)
    assert "P5 optout" not in r.text and len(rows) - 1 == 5                                                      # opted-out candidate never leaves the system
    assert "'=HYPERLINK" in r.text and '"=HYPERLINK' not in r.text and "\n=HYPERLINK" not in r.text            # formulas neutralised
    assert {"consent_status", "tags", "assigned_to"} <= set(rows[0])
    assert all(row[rows[0].index("category")] == "High relevance" for row in _rows(api.get("/api/export?high_only=true&q=P5"))[1:])
    ids = [vac["pid"]("best"), vac["pid"]("optout"), vac["pid"]("mid")]
    sel = api.post("/api/export/selected", json={"ids": ids, "fmt": "csv"}); assert len(_rows(sel)) - 1 == 2
    lst = api.get(f"/api/lists/{vac['list_id']}/export?fmt=xlsx"); assert load_workbook(io.BytesIO(lst.content)).active.max_row == 2
    mt = _rows(api.get(f"/api/vacancies/{vac['id']}/matches/export?min_score=1")); assert mt[0][:4] == ["rank", "match_score", "review_status", "review_note"] and mt[1][0] == "1"
    assert api.get("/api/export?fmt=pdf").status_code == 422 and api.post("/api/export/selected", json={"ids": []}).status_code == 422
    h = api.get("/api/exports/history").json(); kinds = [x["kind"] for x in h]
    assert {"filtered", "high_relevance", "selected", "list", "job_matches"} <= set(kinds)
    assert [x for x in h if x["kind"] == "selected"][0]["rows"] == 2 and h[0]["by"] == "admin@x.io"

def test_delete_and_suppress_clean_up(api, vac):
    pid = vac["pid"]("low"); assert api.post("/api/suppress", params={"url": "https://www.linkedin.com/in/p5-low"}).status_code == 200
    assert pid not in [i["profile"]["id"] for i in api.get(f"/api/vacancies/{vac['id']}/matches?size=200").json()["items"]]
    assert api.delete(f"/api/vacancies/{vac['id']}").status_code == 200 and api.get(f"/api/vacancies/{vac['id']}").status_code == 404
    assert [l for l in api.get("/api/lists").json() if l["id"] == vac["list_id"]][0]["job_id"] is None           # list survives, unlinked
