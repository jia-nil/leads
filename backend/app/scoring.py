"""Configurable scoring. Every point is explained; missing information never earns points."""
import re
from copy import deepcopy
from datetime import date

from .vocab import vocab

DEFAULT_CONFIG = {
    "weights": {"indian_background": 20, "studying_abroad": 25, "university": 15, "relevant_degree": 15,
                "graduation": 10, "work_experience": 10, "completeness": 5},
    "relevant_degrees": [],      # empty = any identified degree counts
    "relevant_fields": [],       # empty = any field counts
    "graduation_years": None,    # None = any known year, or [min_year, max_year]
    "alumni_credit": 0.0,        # 0-1 share of 'studying abroad' points for graduates who studied abroad
    "completeness_fields": ["name", "headline", "university", "country", "degree", "field_of_study", "graduation_year", "location"],
    "bands": {"high": 80, "medium": 60, "low": 40},
    # Additive, explainable rules on top of the weighted criteria (the total is capped at 100).
    # Admins edit them with PUT /api/scoring/config like every other scoring setting.
    "rules": {
        "grad_window": {"enabled": True, "semesters": 2, "boost": 5},          # graduating within the next N semesters (6 months each)
        "indian_undergrad": {"enabled": True, "credit": 0.5},                  # share of the indian_background points; evidence = the institution on record
        "program_match": {"enabled": True, "boost": 5},                        # exact specific programme beats a generic MS/MSc/MBA
        "intent": {"enabled": True, "boost": 3, "keywords": ["seeking", "open to work", "looking for opportunities"]},
    },
}
GENERIC_DEGREES = {"MS", "MSc", "MBA", "BTech", "Bachelor's", "PhD"}   # everything else in vocab.json "degrees" is a specific programme
FIELDS = {"name", "headline", "university", "country", "degree", "field_of_study", "graduation_year", "location",
          "current_job_title", "previous_university", "summary"}

def normalize_config(raw: dict | None) -> dict:
    """Merge with defaults and validate; raises ValueError with a message a recruiter can act on."""
    cfg = deepcopy(DEFAULT_CONFIG)
    for k, v in (raw or {}).items():
        if k not in cfg: raise ValueError(f"Unknown setting '{k}'")
        if k == "rules":
            if not isinstance(v, dict): raise ValueError("rules must be an object")
            for rk, rv in v.items():
                if rk not in cfg["rules"] or not isinstance(rv, dict): raise ValueError(f"Unknown scoring rule '{rk}'")
                if set(rv) - set(cfg["rules"][rk]): raise ValueError(f"Unknown option in rule '{rk}'")
                cfg["rules"][rk] = {**cfg["rules"][rk], **rv}
        else: cfg[k] = {**cfg[k], **v} if k in ("weights", "bands") and isinstance(v, dict) else v
    w = cfg["weights"]
    if set(w) != set(DEFAULT_CONFIG["weights"]) or any(not isinstance(x, (int, float)) or x < 0 for x in w.values()):
        raise ValueError("weights must be non-negative numbers for the standard criteria")
    if abs(sum(w.values()) - 100) > 0.01: raise ValueError(f"weights must total 100 so scores stay on a 0-100 scale (currently {sum(w.values()):g})")
    b = cfg["bands"]
    if not (100 >= b["high"] > b["medium"] > b["low"] > 0): raise ValueError("bands must satisfy 100 >= high > medium > low > 0")
    for k in ("relevant_degrees", "relevant_fields"):
        if not isinstance(cfg[k], list) or not all(isinstance(x, str) for x in cfg[k]): raise ValueError(f"{k} must be a list of text values")
    g = cfg["graduation_years"]
    if g is not None and not (isinstance(g, list) and len(g) == 2 and all(isinstance(x, int) for x in g) and g[0] <= g[1]): raise ValueError("graduation_years must be null or [min_year, max_year]")
    if not 0 <= cfg["alumni_credit"] <= 1: raise ValueError("alumni_credit must be between 0 and 1")
    if not cfg["completeness_fields"] or not set(cfg["completeness_fields"]) <= FIELDS: raise ValueError(f"completeness_fields must be a non-empty subset of {sorted(FIELDS)}")
    _validate_rules(cfg["rules"])
    return cfg

def _validate_rules(r: dict):
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    for k, v in r.items():
        if not isinstance(v["enabled"], bool): raise ValueError(f"rules.{k}.enabled must be true or false")
    if not (isinstance(r["grad_window"]["semesters"], int) and 1 <= r["grad_window"]["semesters"] <= 8): raise ValueError("rules.grad_window.semesters must be a whole number from 1 to 8")
    for k in ("grad_window", "program_match", "intent"):
        if not (num(r[k]["boost"]) and 0 <= r[k]["boost"] <= 30): raise ValueError(f"rules.{k}.boost must be between 0 and 30")
    if not (num(r["indian_undergrad"]["credit"]) and 0 <= r["indian_undergrad"]["credit"] <= 1): raise ValueError("rules.indian_undergrad.credit must be between 0 and 1")
    kw = r["intent"]["keywords"]
    if not (isinstance(kw, list) and all(isinstance(x, str) and x.strip() for x in kw)): raise ValueError("rules.intent.keywords must be a list of text values")

def category(score: float, bands: dict | None = None) -> str:
    b = bands or DEFAULT_CONFIG["bands"]
    return "High relevance" if score >= b["high"] else "Medium relevance" if score >= b["medium"] else "Low relevance" if score >= b["low"] else "Needs verification"

def _institution_hit(text: str | None) -> str | None:
    """An Indian institution from vocab.json named in the text. Short acronyms (IIT, NIT, VIT...) must match as whole words in capitals, so 'Unity' never matches 'NIT'."""
    for inst in vocab().get("indian_institutions", []):
        pat = r"\b%s\b" % re.escape(inst)
        if re.search(pat, text or "", 0 if len(inst) <= 5 else re.I): return inst
    return None

def _window_years(today: date, semesters: int) -> tuple[int, int]:
    months = today.month - 1 + 6 * semesters
    return today.year, today.year + months // 12

def explain_score(a: dict, cfg: dict | None = None, today: date | None = None) -> dict:
    cfg = cfg or DEFAULT_CONFIG; w, rows = cfg["weights"], []
    def add(key, label, frac, reason):
        rows.append({"criterion": key, "label": label, "max": w[key], "points": round(w[key] * frac, 2),
                     "met": "yes" if frac >= 1 else "partial" if frac > 0 else "no", "reason": reason})
    country, status = a.get("country"), a.get("education_status")
    add("indian_background", "Indian background", 1 if a.get("nationality_status") == "explicit" else 0,
        "Explicit evidence on record" if a.get("nationality_status") == "explicit" else "No explicit evidence on record (names and photos are never used)")
    if status == "student" and country and country != "India": add("studying_abroad", "Studying abroad", 1, f"Student in {country}")
    elif status == "alumni" and country and country != "India" and cfg["alumni_credit"] > 0: add("studying_abroad", "Studying abroad", cfg["alumni_credit"], f"Graduate who studied in {country} (partial credit)")
    else: add("studying_abroad", "Studying abroad", 0, "Country of study not known" if not country else "Not recorded as a current student abroad" if country != "India" else "Studying in India")
    add("university", "University identified", 1 if a.get("university") else 0, a.get("university") or "No university on record")
    deg, fld = a.get("degree"), a.get("field_of_study")
    if not deg: add("relevant_degree", "Relevant degree", 0, "No degree on record")
    elif cfg["relevant_degrees"] and deg not in cfg["relevant_degrees"]: add("relevant_degree", "Relevant degree", 0, f"{deg} is not in the relevant degrees")
    elif cfg["relevant_fields"] and fld not in cfg["relevant_fields"]: add("relevant_degree", "Relevant degree", 0, f"Field '{fld or 'unknown'}' is not in the relevant fields")
    else: add("relevant_degree", "Relevant degree", 1, f"{deg}" + (f" in {fld}" if fld else ""))
    y, g = a.get("graduation_year"), cfg["graduation_years"]
    if not y: add("graduation", "Graduation information", 0, "No graduation year on record")
    elif g and not g[0] <= y <= g[1]: add("graduation", "Graduation information", 0, f"{y} is outside {g[0]}-{g[1]}")
    else: add("graduation", "Graduation information", 1, f"Graduation year {y}")
    has_work = bool(a.get("work_experience")) or bool(a.get("current_job_title"))
    add("work_experience", "Work experience", 1 if has_work else 0, "Work experience on record" if has_work else "None on record (needs an enrichment source)")
    cf = cfg["completeness_fields"]; filled = [f for f in cf if a.get(f) not in (None, "", [])]
    add("completeness", "Profile completeness", len(filled) / len(cf), f"{len(filled)} of {len(cf)} tracked fields filled")
    _rules(a, cfg, rows, today or date.today())
    total = sum(r["points"] for r in rows)
    if total > 100: rows.append({"criterion": "cap", "label": "Capped at 100", "max": 0, "points": round(100 - total, 2), "met": "yes", "reason": "Scores never exceed 100"})
    score = round(sum(r["points"] for r in rows), 1)
    return {"score": score, "category": category(score, cfg["bands"]), "breakdown": rows, "completeness": round(100 * len(filled) / len(cf), 1)}

def _rules(a: dict, cfg: dict, rows: list, today: date):
    """Additive rules. Each row says exactly why it fired; missing data never earns anything."""
    R, w = cfg.get("rules") or DEFAULT_CONFIG["rules"], cfg["weights"]
    def row(key, label, mx, pts, reason): rows.append({"criterion": key, "label": label, "max": mx, "points": round(pts, 2), "met": "yes" if pts > 0 else "no", "reason": reason})
    g = R["grad_window"]
    if g["enabled"]:
        lo, hi, y = *_window_years(today, g["semesters"]), a.get("graduation_year")
        hit = bool(y) and lo <= y <= hi
        row("grad_window", "Graduating soon", g["boost"], g["boost"] if hit else 0,
            f"Graduation year {y} is within the next {g['semesters']} semesters ({lo}-{hi})" if hit else "No graduation year on record" if not y else f"{y} is outside the next {g['semesters']} semesters ({lo}-{hi})")
    u = R["indian_undergrad"]
    if u["enabled"]:
        inst = _institution_hit(a.get("previous_university"))
        if a.get("nationality_status") == "explicit": row("indian_undergrad", "Indian undergraduate institution", 0, 0, "Explicit nationality evidence already counted above")
        elif inst:
            src = ((a.get("field_sources") or {}).get("previous_university") or {}).get("source_url")
            row("indian_undergrad", "Indian undergraduate institution", w["indian_background"] * u["credit"], w["indian_background"] * u["credit"],
                f"Education history names {inst} (\"{a.get('previous_university')}\"; source {src or 'on record'}). Nationality itself is not marked verified")
        else: row("indian_undergrad", "Indian undergraduate institution", w["indian_background"] * u["credit"], 0, "No Indian institution in the education history on record")
    p = R["program_match"]
    if p["enabled"]:
        deg = (a.get("degree") or "").strip()
        specific = {d.lower() for d in vocab().get("degrees", []) if d not in GENERIC_DEGREES}
        hit = deg.lower() in specific
        row("program_match", "Target programme", p["boost"], p["boost"] if hit else 0,
            f"{deg} is one of the target programmes" if hit else "No degree on record" if not deg else f"{deg} is a generic or non-target degree")
    i = R["intent"]
    if i["enabled"]:
        text = f"{a.get('headline') or ''} {a.get('summary') or ''}".lower()
        kw = next((k for k in i["keywords"] if k.lower() in text), None)
        row("intent", "Stated intent", i["boost"], i["boost"] if kw else 0, f"Headline or summary says '{kw}'" if kw else "No intent signal in the headline or summary")

def score_profile(a: dict, cfg: dict | None = None) -> tuple[float, str]:
    r = explain_score(a, cfg); return r["score"], r["category"]
