"""Scoring rules (grad window, Indian-institution evidence, programme match, intent). No network."""
from datetime import date
import pytest
from app.scoring import DEFAULT_CONFIG, explain_score, normalize_config

TODAY = date(2026, 12, 18)
def rows(a, cfg=None): return {r["criterion"]: r for r in explain_score(a, cfg, TODAY)["breakdown"]}

def test_grad_window_uses_a_configurable_number_of_semesters():
    assert rows({"graduation_year": 2027})["grad_window"]["points"] == 5         # Dec 2026 + 2 semesters = Dec 2027
    assert rows({"graduation_year": 2028})["grad_window"]["points"] == 0
    assert rows({"graduation_year": 2025})["grad_window"]["points"] == 0         # already graduated
    wide = normalize_config({"rules": {"grad_window": {"semesters": 4, "boost": 8}}})
    r = rows({"graduation_year": 2028}, wide)["grad_window"]
    assert r["points"] == 8 and "2026-2028" in r["reason"]
    assert rows({})["grad_window"]["points"] == 0 and "No graduation year" in rows({})["grad_window"]["reason"]

def test_indian_institution_is_evidence_with_the_institution_as_provenance():
    a = {"previous_university": "IIT Bombay", "field_sources": {"previous_university": {"source_url": "https://www.linkedin.com/in/x", "source_type": "search_snippet"}}}
    r = rows(a)["indian_undergrad"]
    assert r["points"] == 10 and "IIT" in r["reason"] and "https://www.linkedin.com/in/x" in r["reason"] and "not marked verified" in r["reason"]
    assert rows({"previous_university": "Unity College"})["indian_undergrad"]["points"] == 0      # 'NIT' inside a word is not an institution
    assert rows({"previous_university": "iit bombay"})["indian_undergrad"]["points"] == 0         # acronyms match in capitals only
    assert rows({"previous_university": "Savitribai Phule Pune University"})["indian_undergrad"]["points"] == 10
    assert rows({"nationality_status": "explicit", "previous_university": "IIT Bombay"})["indian_undergrad"]["points"] == 0   # never counted twice
    assert rows({"name": "Aarav Shah"})["indian_undergrad"]["points"] == 0                       # names are never evidence

def test_indian_institution_never_marks_nationality_verified():
    r = explain_score({"previous_university": "IIT Delhi"}, None, TODAY)
    assert next(x for x in r["breakdown"] if x["criterion"] == "indian_background")["points"] == 0

def test_specific_programme_outranks_generic_ms():
    assert rows({"degree": "MS in Data Science"})["program_match"]["points"] == 5
    assert rows({"degree": "msba"})["program_match"]["points"] == 5
    for generic in ("MS", "MSc", "MBA", "Master's"): assert rows({"degree": generic})["program_match"]["points"] == 0
    assert explain_score({"degree": "MS in Data Science"}, None, TODAY)["score"] > explain_score({"degree": "MS"}, None, TODAY)["score"]

def test_intent_signals_and_custom_keywords():
    assert rows({"headline": "MS student | Open to work"})["intent"]["points"] == 3
    assert rows({"summary": "Looking for opportunities in ML"})["intent"]["points"] == 3
    assert rows({"headline": "Student"})["intent"]["points"] == 0
    cfg = normalize_config({"rules": {"intent": {"keywords": ["hiring"], "boost": 1}}})
    assert rows({"headline": "we are hiring"}, cfg)["intent"]["points"] == 1 and rows({"headline": "open to work"}, cfg)["intent"]["points"] == 0

def test_score_is_capped_at_100_and_the_cap_is_explained():
    full = dict(education_status="student", country="Canada", nationality_status="explicit", university="U", degree="MS in Data Science", field_of_study="CS",
                graduation_year=2027, name="A", headline="Open to work", location="T", current_job_title="Analyst")
    r = explain_score(full, None, TODAY)
    assert r["score"] == 100 and r["score"] == round(sum(x["points"] for x in r["breakdown"]), 1)
    assert any(x["criterion"] == "cap" for x in r["breakdown"])

def test_rules_can_be_disabled_and_are_validated():
    off = normalize_config({"rules": {k: {"enabled": False} for k in DEFAULT_CONFIG["rules"]}})
    assert not {"grad_window", "indian_undergrad", "program_match", "intent"} & set(rows({"graduation_year": 2027}, off))
    for bad in ({"rules": {"nope": {}}}, {"rules": {"intent": {"boost": 99}}}, {"rules": {"grad_window": {"semesters": 0}}},
                {"rules": {"indian_undergrad": {"credit": 2}}}, {"rules": {"intent": {"keywords": [1]}}}, {"rules": {"intent": {"extra": 1}}}, {"rules": []}):
        with pytest.raises(ValueError): normalize_config(bad)

def test_missing_information_earns_nothing():
    r = explain_score({"name": "X"}, None, TODAY)
    assert all(x["points"] == 0 for x in r["breakdown"] if x["criterion"] in ("grad_window", "indian_undergrad", "program_match", "intent"))
