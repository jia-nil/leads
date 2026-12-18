import json, logging, threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from app import cli
from app.db import SessionLocal
from app.enrichment_pdl import map_person
from app.models import ApiUsageRecord, AuditLog, Profile, ProfileSource

PERSON = {"full_name": "priya nair", "job_title": "data analyst", "job_company_name": "acme", "location_name": "toronto, ontario, canada", "summary": "Analyst focused on forecasting.",
          "skills": ["python", "sql", "tableau"],
          "education": [{"school": {"name": "anna university", "location": {"country": "india"}}, "degrees": ["bachelors"], "majors": ["information technology"], "start_date": "2019", "end_date": "2023"},
                        {"school": {"name": "university of toronto", "location": {"country": "canada"}}, "degrees": ["masters"], "majors": ["computer science"], "start_date": "2025-09", "end_date": "2027-06"}],
          "experience": [{"company": {"name": "acme"}, "title": {"name": "data analyst"}, "start_date": "2023-07", "end_date": None},
                         {"company": {"name": "zoho"}, "title": {"name": "intern"}, "start_date": "2022-05", "end_date": "2022-08"}]}

class Vendor(BaseHTTPRequestHandler):
    seen, flaky = [], {"n": 0}
    def log_message(self, *a): pass
    def do_GET(self):
        q = parse_qs(urlparse(self.path).query); Vendor.seen.append({"path": urlparse(self.path).path, "q": {k: v[0] for k, v in q.items()}, "key": self.headers.get("X-Api-Key")})
        slug = q.get("profile", [""])[0].rstrip("/").rsplit("/", 1)[-1]
        code, body = 200, {"status": 200, "likelihood": 8, "data": PERSON}
        if slug.startswith("nomatch"): code, body = 404, {"status": 404, "error": {"type": "not_found"}}
        elif slug.startswith("badkey"): code, body = 401, {"status": 401}
        elif slug.startswith("nocredit"): code, body = 402, {"status": 402}
        elif slug.startswith("flaky") and Vendor.flaky["n"] == 0: Vendor.flaky["n"] += 1; code, body = 429, {"status": 429}
        elif not slug.startswith(("priya", "flaky")): code, body = 404, {"status": 404}
        data = json.dumps(body).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

@pytest.fixture(scope="module")
def vendor():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Vendor); threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"; srv.shutdown()

@pytest.fixture(autouse=True)
def configured(vendor, monkeypatch):
    monkeypatch.setenv("PDL_API_KEY", "test-key-123"); monkeypatch.setenv("PDL_BASE_URL", vendor); Vendor.seen.clear(); Vendor.flaky["n"] = 0

def add(api, slug, **extra):
    api.post("/api/enrichment/import", json={"consent_reference": "vend-test", "rows": [{"linkedin_url": f"https://www.linkedin.com/in/{slug}", "name": f"Vend {slug}", **extra}]})
    return api.get(f"/api/profiles?q=Vend {slug}").json()["items"][0]["id"]
def run(api, ids, basis="Candidate applied through our website (consent form 7)", **kw):
    return api.post("/api/enrichment/vendor", json={"profile_ids": ids, "lawful_basis": basis, **kw})
def prof(api, pid): return api.get(f"/api/profiles/{pid}").json()

def test_mapping_fills_only_what_the_vendor_returned_and_never_nationality():
    f = map_person(PERSON, existing={}, likelihood=8, today=date(2026, 12, 14))
    v = {k: x.value for k, x in f.items()}
    assert v["university"] == "University of Toronto" and v["degree"] == "Master's" and v["field_of_study"] == "Computer Science" and v["country"] == "Canada" and v["graduation_year"] == 2027
    assert v["education_status"] == "student" and v["previous_university"] == "Anna University" and v["current_job_title"] == "Data Analyst" and v["location"] == "Toronto, Ontario, Canada" and v["skills"] == ["python", "sql", "tableau"]
    assert [(e["title"], e["current"]) for e in v["work_experience"]] == [("Data Analyst", True), ("Intern", False)] and v["work_experience"][0]["years"] == 3.4 and v["work_experience"][1]["years"] == 0.3
    assert "nationality_status" not in v and all(x.source_type == "licensed_vendor" and x.source_url == "vendor:pdl" and x.confidence == 0.8 for x in f.values())
    assert map_person({"full_name": "priya nair"}, {"name": "Priya N"}) == {} and map_person({}, {}) == {}                              # an existing name is kept; nothing is invented
    assert map_person({"education": [{"school": {"name": "x college"}, "degrees": ["weird"], "end_date": "2021"}]}, today=date(2026, 12, 14))["education_status"].value == "alumni"
    only_resident = map_person({"location_name": "london, united kingdom", "education": [{"school": {"name": "somewhere"}}]}); assert "country" not in only_resident and "degree" not in only_resident      # residence is not study country
    assert "education_status" not in map_person({"education": [{"school": {"name": "a"}, "end_date": "2026"}]}, today=date(2026, 12, 14))        # a bare year in the current year is ambiguous
    assert map_person({"education": [{"school": {"name": "a"}, "degrees": ["masters", "mba"], "end_date": "2027-05"}]}, today=date(2026, 1, 1))["degree"].value == "MBA"

def test_enrichment_end_to_end_with_provenance_trust_and_audit(api):
    pid = add(api, "priya1"); before = prof(api, pid); assert before["nationality_status"] == "unknown" and before["university"] is None
    r = run(api, [pid]); assert r.status_code == 200, r.text
    res = r.json()["results"][0]; assert res["outcome"] == "enriched" and {"university", "degree", "skills", "work_experience"} <= set(res["fields"]) and res["likelihood"] == 8
    after = prof(api, pid)
    assert after["university"] == "University of Toronto" and after["current_job_title"] == "Data Analyst" and after["skills"][:2] == ["python", "sql"] and after["score"] > before["score"]
    assert after["nationality_status"] == "unknown"                                                                       # the vendor never establishes Indian background
    assert after["field_sources"]["degree"] == {**after["field_sources"]["degree"], "source_type": "licensed_vendor", "source_url": "vendor:pdl"}
    assert any(s["provider"] == "pdl" and "Lawful basis: Candidate applied" in s["title"] for s in after["sources"]) and any(h["field"] == "university" for h in after["history"])
    req = Vendor.seen[-1]; assert req["path"] == "/v5/person/enrich" and req["key"] == "test-key-123" and req["q"]["profile"].endswith("/in/priya1") and req["q"]["min_likelihood"] == "6"
    with SessionLocal() as s:
        assert any("vendor enrichment" in a.action and "consent form 7" in a.target for a in s.scalars(select(AuditLog)))
        assert s.scalar(select(ApiUsageRecord).where(ApiUsageRecord.provider == "pdl", ApiUsageRecord.query == f"profile:{pid}")).status == "ok"

def test_what_a_person_told_us_is_not_overwritten_by_the_vendor(api):
    pid = add(api, "priya2", degree="MBA", university="McGill University", country="Canada")
    run(api, [pid]); p = prof(api, pid)
    assert p["degree"] == "MBA" and p["university"] == "McGill University" and p["field_sources"]["degree"]["source_type"] == "consented_import"       # consented import outranks the vendor
    assert p["current_job_title"] == "Data Analyst" and p["field_sources"]["current_job_title"]["source_type"] == "licensed_vendor"                    # but gaps are filled

def test_vendor_data_feeds_matching(api):
    pid = add(api, "priya3"); run(api, [pid])
    vid = api.post("/api/vacancies", json={"title": "Vendor match", "employer": "Acme", "required_skills": ["python", "sql"], "min_experience_years": 2}).json()["id"]
    api.post(f"/api/vacancies/{vid}/match")
    m = [i for i in api.get(f"/api/vacancies/{vid}/matches?size=200").json()["items"] if i["profile"]["id"] == pid][0]
    assert m["match_score"] == 100 and any("years on record (needs 2)" in x for x in m["matching"]) and any("Evidence for all skills" in x for x in m["matching"])

def test_guard_rails(api, monkeypatch):
    pid = add(api, "priya4")
    assert run(api, [pid], basis="  ").status_code == 422 and run(api, []).status_code == 422 and run(api, list(range(1, 600))).status_code == 422
    api.post("/api/users", json={"email": "vend-view@x.io", "password": "viewer-pass-9876", "role": "viewer"})
    v = TestClient(api.app); v.headers["Authorization"] = "Bearer " + v.post("/api/auth/login", json={"email": "vend-view@x.io", "password": "viewer-pass-9876"}).json()["token"]
    assert v.post("/api/enrichment/vendor", json={"profile_ids": [pid], "lawful_basis": "x"}).status_code == 403 and v.get("/api/enrichment/vendor/status").json()["configured"] is True
    optout, withdrawn = add(api, "priya5"), add(api, "priya6")
    api.post(f"/api/profiles/{optout}/opt-out", json={}); api.post(f"/api/profiles/{withdrawn}/consent", json={"status": "withdrawn", "reference": "email"})
    n = len(Vendor.seen); out = {x["id"]: x["outcome"] for x in run(api, [optout, withdrawn]).json()["results"]}
    assert out == {optout: "skipped_opted_out", withdrawn: "skipped_consent_withdrawn"} and len(Vendor.seen) == n                  # no request, so no data leaves and no money is spent
    monkeypatch.delenv("PDL_API_KEY"); assert run(api, [pid]).status_code == 409 and api.get("/api/enrichment/vendor/status").json()["configured"] is False

def test_no_repeat_charges_and_a_monthly_budget(api):
    a, b, c = add(api, "priya7"), add(api, "priya8"), add(api, "priya9")
    assert run(api, [a]).json()["results"][0]["outcome"] == "enriched"
    n = len(Vendor.seen); assert run(api, [a]).json()["results"][0]["outcome"] == "skipped_recent" and len(Vendor.seen) == n                # enriched within 30 days
    assert run(api, [a], force=True).json()["results"][0]["outcome"] == "enriched"
    used = api.get("/api/enrichment/vendor/status").json()["used_this_month"]
    api.put("/api/admin/providers/pdl", json={"monthly_limit": used + 1, "cost_per_search": 0.25})
    try:
        out = [x["outcome"] for x in run(api, [b, c]).json()["results"]]; assert out == ["enriched", "budget_reached"]
        st = api.get("/api/enrichment/vendor/status").json(); assert st["used_this_month"] == used + 1 and st["monthly_limit"] == used + 1 and st["cost_per_match"] == 0.25
    finally: api.put("/api/admin/providers/pdl", json={"monthly_limit": 0, "cost_per_search": 0})
    nm = add(api, "nomatch1"); assert run(api, [nm]).json()["results"][0]["outcome"] == "no_match"
    with SessionLocal() as s: assert s.scalar(select(ApiUsageRecord).where(ApiUsageRecord.query == f"profile:{nm}")).status == "nomatch"      # a miss is recorded but not billed

def test_vendor_errors_are_explained_and_stop_the_run(api):
    first, second = add(api, "badkey1"), add(api, "priya10")
    r = run(api, [first, second]).json()["results"]; assert r[0]["outcome"] == "error" and "API key was rejected" in r[0]["message"] and r[1]["outcome"] == "not_run"
    r = run(api, [add(api, "nocredit1"), add(api, "priya11")]).json()["results"]; assert "out of credits" in r[0]["message"] and r[1]["outcome"] == "not_run"
    assert run(api, [add(api, "flaky1")]).json()["results"][0]["outcome"] == "enriched"                                            # one 429, then success

def test_large_batches_run_as_a_background_task(api, monkeypatch):
    monkeypatch.setenv("ENRICH_INLINE_MAX", "1"); ids = [add(api, f"priya2{n}") for n in range(3)]
    r = run(api, ids); assert r.status_code == 202
    j = api.get(f"/api/background-jobs/{r.json()['job']['id']}").json(); assert j["status"] == "done" and j["kind"] == "enrich" and j["result"] == {"enriched": 3} and j["done"] == j["total"] == 3

def test_cli_previews_without_saving_and_secrets_stay_out_of_logs(api, capsys, caplog):
    pid = add(api, "priya30"); before = prof(api, pid)["updated_at"]
    caplog.set_level(logging.DEBUG)
    assert cli.main(["check-enrichment", "https://www.linkedin.com/in/priya30"]) == 0
    out = capsys.readouterr().out; assert "Match likelihood 8/10" in out and "University of Toronto" in out
    assert prof(api, pid)["updated_at"] == before and prof(api, pid)["university"] is None                                       # nothing was saved
    run(api, [pid]); assert "test-key-123" not in caplog.text and "priya30" not in caplog.text
    assert cli.main(["check-enrichment", "https://www.linkedin.com/in/nomatch9"]) == 0 and "No confident match" in capsys.readouterr().out

def test_overlapping_jobs_are_not_double_counted_in_total_experience():
    from app.matching import _years
    d = date(2026, 12, 14)
    assert _years([{"start": "2020-01", "end": "2022-01"}, {"start": "2021-01", "end": "2023-01"}], d) == 3.0          # a 1-year overlap counts once
    assert _years([{"start": "2020-01", "end": "2021-01"}, {"start": "2022-01", "end": "2023-01"}], d) == 2.0          # a gap is not counted
    assert _years([{"start": "2025-01", "end": None}, {"start": "2025-06", "end": "2026-01"}], d) == 1.9               # a current job runs to today; the nested one adds nothing
    assert _years([{"years": 2}, {"years": 1.5}], d) == 3.5                                                           # imports that only give lengths are added
    assert _years([{"start": "bad", "years": 2}, {"years": 1}], d) == 3.0 and _years([], d) is None and _years("text", d) is None
