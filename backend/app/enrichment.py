"""Enrichment: licensed vendors (implement EnrichmentProvider) and consented imports. Never fetches LinkedIn pages."""
from typing import Protocol
from sqlalchemy import select
from .extraction import Field, CONFIDENCE
from .models import Profile, ProfileHistory, ProfileSource, Suppression
from .profiles import create_profile, merge_fields
from .urls import normalize_linkedin_url

ALLOWED = {"name", "headline", "university", "previous_university", "degree", "field_of_study", "country", "graduation_year",
           "location", "current_job_title", "work_experience", "education_status", "summary", "skills"}

class EnrichmentProvider(Protocol):
    """Adapter slot for a licensed people-data vendor. Must return provenance-tagged fields, or {} when it knows nothing."""
    name: str
    async def enrich(self, profile_url: str) -> dict[str, Field]: ...

def import_consented(s, rows: list[dict], consent_reference: str) -> dict:
    out = dict(created=0, updated=0, unchanged=0, rejected=0)
    src = f"consent:{consent_reference}"
    for r in rows:
        url = normalize_linkedin_url(str(r.get("linkedin_url", "")))
        if not url or s.scalar(select(Suppression.id).where(Suppression.url == url)): out["rejected"] += 1; continue
        fields = {}
        for k, v in r.items():
            if k in ALLOWED and v not in (None, "", []):
                if k == "graduation_year":
                    try: v = int(v)
                    except (TypeError, ValueError): continue
                if k == "skills" and isinstance(v, str): v = [x.strip() for x in v.split(",") if x.strip()]
                fields[k] = Field(v, src, "consented_import", CONFIDENCE["consented_import"])
        if str(r.get("self_declared_indian", "")).lower() in ("true", "1", "yes"):
            fields["nationality_status"] = Field("explicit", src, "consented_import", CONFIDENCE["consented_import"])
        if not fields: out["rejected"] += 1; continue
        p = s.scalar(select(Profile).where(Profile.url == url)); new = p is None
        if new: p = create_profile(s, url)
        changed = merge_fields(s, p, fields, record_history=not new)
        if new: s.add(ProfileHistory(profile_id=p.id, field="discovered", old=None, new=url))
        s.add(ProfileSource(profile_id=p.id, provider="consented_import", source_url=src))
        out["created" if new else "updated" if changed else "unchanged"] += 1
    s.commit(); return out
