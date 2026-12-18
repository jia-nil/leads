"""Extracts fields ONLY from what a search API returned (title/snippet). Never guesses."""
import re
from .vocab import vocab, ALIASES

DEGREE_RX = [("PhD", r"\bph\.?d\b|doctorate"),
             ("MBA", r"\bmba\b"),
             ("Master's", r"\bmaster'?s?\b|\bm\.?s\.?\b|\bmsc\b|\bm\.?eng\b|\bm\.?tech\b"),
             ("Bachelor's", r"\bbachelor'?s?\b|\bb\.?tech\b|\bb\.?sc\b|\bb\.?eng\b|\bb\.?e\b")]

def _find_all(text: str, names: list[str]) -> list[tuple[int, str]]:
    found = []
    for n in names:
        flags = 0 if n.isupper() else re.I
        m = re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text, flags)
        if m: found.append((m.start(), n))
    return sorted(found)

def parse_hit(title: str, snippet: str, universities: list[str], countries: list[str]) -> dict:
    v = vocab()
    title = re.sub(r"\s*[|\-–]\s*LinkedIn\s*$", "", title or "").strip()
    parts = [p.strip() for p in re.split(r"\s+[-–]\s+", title) if p.strip()]
    name = parts[0] if parts and "linkedin" not in parts[0].lower() else None
    headline = " - ".join(parts[1:]) or None
    text = f"{title}. {snippet or ''}"

    unis = _find_all(text, universities)
    university = max(unis, key=lambda u: len(u[1]))[1] if unis else None
    if not university:
        m = re.search(r"(University of [A-Z][\w&' ]*?|[A-Z][\w']+ (?:University|Institute of Technology))(?=[,·|.\-]|\s*$|\s+(?:in|at)\b)", text)
        university = m.group(1).strip() if m else None

    indian_inst = [n for _, n in _find_all(text, v["indian_institutions"]) if n.lower() not in (university or "").lower()]
    cands = {**{c: c for c in countries}, **ALIASES}
    abroad = [cands[n] for _, n in _find_all(text, list(cands)) if cands[n] != "India"]
    country = abroad[0] if abroad else None

    degree = next((d for d, rx in DEGREE_RX if re.search(rx, text, re.I)), None)
    field = next((f for f in v["fields"] if re.search(re.escape(f), text, re.I)), None)
    m = re.search(r"(?:class of|graduat\w*|expected|batch)\D{0,12}(20\d\d)", text, re.I)
    year = int(m.group(1)) if m else None

    alumni = bool(re.search(r"\balumn|\bgraduated\b|\bformer student\b", text, re.I))
    student = any(re.search(rf"\b{k}\b", text, re.I) for k in v["student_keywords"])
    status = "alumni" if alumni else "student" if student else "unknown"

    explicit = bool(re.search(r"\bindian\b|🇮🇳", text, re.I)) or bool(indian_inst)
    return dict(name=name, headline=headline, university=university,
                previous_university=indian_inst[0] if indian_inst else None,
                degree=degree, field_of_study=field, country=country, education_status=status,
                graduation_year=year, nationality_status="explicit" if explicit else "unknown")
