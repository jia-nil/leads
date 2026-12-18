"""Candidate-to-job matching. Decision support: evidence-based, explainable, never automatic.
'not_evidenced' (nothing on record) is kept distinct from 'not_met' (record contradicts the requirement)."""
import json, re
from datetime import date

WEIGHTS = {"degree": 25, "field": 15, "skills": 30, "experience": 20, "country": 10}
LABELS = {"degree": "Degree", "field": "Field of study", "skills": "Skills", "experience": "Experience", "country": "Country"}

def _n(x) -> str: return (x or "").strip().lower()

def _text(a: dict) -> str:
    we = a.get("work_experience")
    parts = [a.get("headline"), a.get("summary"), a.get("current_job_title"), a.get("field_of_study"), " ".join(a.get("skills") or []), json.dumps(we) if isinstance(we, (list, dict)) else we]
    return " ".join(str(p) for p in parts if p).lower()

def _month(s):
    try:
        p = str(s).split("-"); return int(p[0]) * 12 + (int(p[1]) - 1 if len(p) > 1 else 0)
    except (ValueError, IndexError, TypeError): return None

def _years(we, today=None):
    """Total experience. With start/end dates, overlapping jobs count each month once; with only a length per job (imports), the lengths are added."""
    if not (isinstance(we, list) and we and all(isinstance(x, dict) for x in we)): return None
    today = today or date.today(); now_m = today.year * 12 + today.month - 1
    spans = [(_month(x.get("start")), _month(x["end"]) if x.get("end") else now_m) for x in we if x.get("start")]
    if spans and len(spans) == len(we) and all(a is not None and b is not None for a, b in spans):
        total, last = 0, None
        for a, b in sorted(spans):
            if last is None or a > last: total += max(0, b - a); last = max(b, a)
            elif b > last: total += b - last; last = b
        return round(total / 12 + 1e-9, 1)
    if all(isinstance(x.get("years"), (int, float)) for x in we): return float(sum(x["years"] for x in we))
    return None

def has_requirements(job: dict) -> bool:
    return bool(job.get("required_degrees") or job.get("required_fields") or job.get("required_skills") or job.get("min_experience_years") or job.get("country"))

def match_candidate(job: dict, a: dict) -> dict:
    rows = []
    def add(key, status, frac, reason):
        rows.append({"criterion": key, "label": LABELS[key], "status": status, "max": WEIGHTS[key], "points": round(WEIGHTS[key] * frac, 2), "reason": reason})
    deg = a.get("degree")
    if job.get("required_degrees"):
        want = [_n(d) for d in job["required_degrees"]]
        if deg and _n(deg) in want: add("degree", "met", 1, f"{deg} is a required degree")
        elif deg: add("degree", "not_met", 0, f"{deg} is not among the required degrees ({', '.join(job['required_degrees'])})")
        else: add("degree", "not_evidenced", 0, "No degree on record")
    fld = a.get("field_of_study")
    if job.get("required_fields"):
        want = [_n(x) for x in job["required_fields"]]
        if fld and _n(fld) in want: add("field", "met", 1, f"{fld} is a required field")
        elif fld: add("field", "not_met", 0, f"{fld} is not among the required fields")
        else: add("field", "not_evidenced", 0, "No field of study on record")
    if job.get("required_skills"):
        text = _text(a); hit = [s for s in job["required_skills"] if re.search(rf"(?<!\w){re.escape(s.lower())}(?!\w)", text)]
        miss = [s for s in job["required_skills"] if s not in hit]
        if len(hit) == len(job["required_skills"]): add("skills", "met", 1, f"Evidence for all skills: {', '.join(hit)}")
        elif hit: add("skills", "partial", len(hit) / len(job["required_skills"]), f"Evidence for {', '.join(hit)}; no evidence on record for {', '.join(miss)}")
        else: add("skills", "not_evidenced", 0, f"No evidence on record for {', '.join(miss)} (absence of evidence is not absence of skill)")
    need = job.get("min_experience_years")
    if need:
        we, title = a.get("work_experience"), a.get("current_job_title"); yrs = _years(we)
        if yrs is not None and yrs >= need: add("experience", "met", 1, f"{yrs:g} years on record (needs {need})")
        elif yrs is not None: add("experience", "partial" if yrs else "not_met", min(yrs / need, 1), f"{yrs:g} years on record (needs {need})")
        elif we or title: add("experience", "partial", 0.5, f"Experience on record but its length is not (needs {need} years)")
        else: add("experience", "not_evidenced", 0, f"No work experience on record (needs {need} years)")
    if job.get("country"):
        c, loc = a.get("country"), a.get("location")
        if (c and _n(c) == _n(job["country"])) or (loc and _n(job["country"]) in _n(loc)): add("country", "met", 1, f"Studying or located in {job['country']}")
        elif c: add("country", "not_met", 0, f"Studying in {c}; willingness to relocate to {job['country']} is not on record")
        else: add("country", "not_evidenced", 0, "No country on record")
    total = sum(r["max"] for r in rows)
    return {"score": round(100 * sum(r["points"] for r in rows) / total, 1) if total else 0.0, "breakdown": rows}

def summarize(breakdown: list[dict]) -> dict:
    line = lambda r: f"{r['label']}: {r['reason']}"
    return {"matching": [line(r) for r in breakdown if r["status"] in ("met", "partial")],
            "missing": [line(r) for r in breakdown if r["status"] in ("not_met", "not_evidenced")]}
