"""People Data Labs person-enrichment adapter (licensed vendor). Built against PDL's documented v5 `person/enrich` API.
Rules this adapter keeps: it only fills fields the vendor actually returned; it NEVER sets nationality; study country comes from the school, never from where the person lives."""
import asyncio, os
from dataclasses import dataclass, field
from datetime import date
import httpx
from .extraction import CONFIDENCE, Field
from .providers import ProviderError

SMALL = {"of", "and", "the", "de", "in", "for", "at", "la", "du", "des", "von", "van"}
ACRONYMS = {"iit", "nit", "iiit", "mit", "ucl", "lse", "nyu", "usc", "ucla", "eth", "bits", "vit", "srm", "rmit", "unsw", "uts", "ubc", "kth", "tu"}
DEGREES = {"bachelors": "Bachelor's", "masters": "Master's", "doctorates": "PhD", "mba": "MBA"}

def nice(s: str) -> str:
    """The vendor lower-cases everything; restore normal capitalisation."""
    return " ".join(w.upper() if w.lower() in ACRONYMS else w.lower() if (i and w.lower() in SMALL) else w[:1].upper() + w[1:].lower() for i, w in enumerate(s.split()))

def _ym(s):
    try:
        p = str(s).split("-"); return int(p[0]), (int(p[1]) if len(p) > 1 else None)
    except (ValueError, IndexError, TypeError): return None

def _years(start, end, today):
    a, b = _ym(start), (_ym(end) if end else (today.year, today.month))
    if not a or not b: return None
    return round(max(0.0, ((b[0] - a[0]) * 12 + (b[1] or 1) - (a[1] or 1)) / 12) + 1e-9, 1)      # halves round up

def map_person(data: dict, existing: dict | None = None, likelihood: int | float = 0, today: date | None = None) -> dict[str, Field]:
    today, existing = today or date.today(), existing or {}
    conf = round(min(max(likelihood, 1), 10) / 10, 2) if likelihood else CONFIDENCE["licensed_vendor"]
    f = lambda v: Field(v, "vendor:pdl", "licensed_vendor", conf)
    out: dict[str, Field] = {}
    if data.get("job_title"): out["current_job_title"] = f(nice(data["job_title"]))
    if data.get("location_name"): out["location"] = f(nice(data["location_name"]))
    if data.get("summary"): out["summary"] = f(data["summary"])
    if data.get("skills"): out["skills"] = f([s for s in data["skills"] if isinstance(s, str)][:50])
    if data.get("full_name") and not existing.get("name"): out["name"] = f(nice(data["full_name"]))      # a name we already have is not replaced
    edu = [e for e in data.get("education") or [] if (e.get("school") or {}).get("name")]
    edu.sort(key=lambda e: (_ym(e.get("end_date")) or (9999, 12)), reverse=True)                            # ongoing or latest first
    if edu:
        e = edu[0]; school = e["school"]
        out["university"] = f(nice(school["name"]))
        degs = [d.lower() for d in e.get("degrees") or []]
        deg = "MBA" if "mba" in degs else next((DEGREES[d] for d in degs if d in DEGREES), None)
        if deg: out["degree"] = f(deg)
        if e.get("majors"): out["field_of_study"] = f(nice(e["majors"][0]))
        if (school.get("location") or {}).get("country"): out["country"] = f(nice(school["location"]["country"]))   # where they STUDY; residence is not used
        end = _ym(e.get("end_date"))
        if end:
            out["graduation_year"] = f(end[0])
            if end[1] is not None: out["education_status"] = f("student" if (end[0], end[1]) >= (today.year, today.month) else "alumni")
            elif end[0] != today.year: out["education_status"] = f("student" if end[0] > today.year else "alumni")   # year alone is ambiguous in the current year
        prev = next((nice(x["school"]["name"]) for x in edu[1:] if nice(x["school"]["name"]) != nice(school["name"])), None)
        if prev: out["previous_university"] = f(prev)
    exp = []
    for x in data.get("experience") or []:
        company, title = (x.get("company") or {}).get("name"), (x.get("title") or {}).get("name")
        if not (company or title): continue
        item = {"company": nice(company) if company else None, "title": nice(title) if title else None, "current": not x.get("end_date"), "start": x.get("start_date"), "end": x.get("end_date")}
        yrs = _years(x.get("start_date"), x.get("end_date"), today)
        if yrs is not None: item["years"] = yrs
        exp.append(item)
    if exp: out["work_experience"] = f(exp)
    return out

@dataclass
class PdlResult:
    matched: bool
    likelihood: int = 0
    fields: dict = field(default_factory=dict)

class PdlProvider:
    name = "pdl"
    def __init__(self, key: str, base: str | None = None, min_likelihood: int | None = None, transport=None, sleep=asyncio.sleep):
        self.key, self.transport, self.sleep = key, transport, sleep
        self.base = (base or os.environ.get("PDL_BASE_URL") or "https://api.peopledatalabs.com").rstrip("/")
        self.min_likelihood = min_likelihood if min_likelihood is not None else int(os.environ.get("PDL_MIN_LIKELIHOOD", 6))

    async def enrich(self, profile_url: str, existing: dict | None = None) -> PdlResult:
        for attempt in range(3):
            async with httpx.AsyncClient(timeout=30, transport=self.transport) as c:
                r = await c.get(f"{self.base}/v5/person/enrich", params={"profile": profile_url, "min_likelihood": self.min_likelihood, "pretty": "false"}, headers={"X-Api-Key": self.key})
            if r.status_code == 404: return PdlResult(False)                                   # no confident match: not charged, not an error
            if r.status_code in (401, 403): raise ProviderError("The enrichment API key was rejected. Check PDL_API_KEY.", retryable=False)
            if r.status_code == 402: raise ProviderError("The enrichment account is out of credits.", retryable=False)
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < 2: await self.sleep(2 ** attempt); continue
                raise ProviderError(f"The enrichment service is busy or down (HTTP {r.status_code}).")
            if r.status_code != 200: raise ProviderError(f"Unexpected response from the enrichment service (HTTP {r.status_code}).", retryable=False)
            j = r.json(); lk = int(j.get("likelihood") or 0)
            return PdlResult(True, lk, map_person(j.get("data") or {}, existing, lk))

def get_enricher() -> "PdlProvider | None":
    key = os.environ.get("PDL_API_KEY")
    return PdlProvider(key) if key and os.environ.get("ENRICHMENT_PROVIDER", "pdl") == "pdl" else None
