import os
from datetime import timedelta
from sqlalchemy import select, update
from .extraction import Field
from .models import Profile, ProfileHistory, ScoringConfig, now
from .settings_store import get_setting
from .scoring import DEFAULT_CONFIG, explain_score, normalize_config

RANK = {"search_snippet": 1, "licensed_vendor": 2, "consented_import": 3, "manual_verification": 4}   # what a person told us outranks what a vendor says, which outranks a search snippet
SCORED = ["name", "headline", "university", "country", "degree", "field_of_study", "education_status", "graduation_year",
          "nationality_status", "location", "current_job_title", "previous_university", "summary", "work_experience", "skills"]
SCORE_INPUTS = SCORED + ["field_sources"]   # provenance is read by the scoring rules (never scored itself)

def active_config(s) -> dict:
    cfg = s.info.get("scoring_cfg")
    if cfg is None:
        row = s.scalar(select(ScoringConfig).where(ScoringConfig.is_active.is_(True)).order_by(ScoringConfig.id.desc()))
        cfg = s.info["scoring_cfg"] = normalize_config(row.config) if row else DEFAULT_CONFIG
    return cfg

def apply_score(p: Profile, cfg: dict):
    r = explain_score({k: getattr(p, k) for k in SCORE_INPUTS}, cfg)
    p.score, p.category, p.score_breakdown, p.completeness = r["score"], r["category"], r["breakdown"], r["completeness"]

def rescore_all(s, cfg: dict | None = None, only_missing=False, progress=None) -> int:
    cfg, n = cfg or active_config(s), 0
    ids = s.scalars(select(Profile.id).where(Profile.score_breakdown.is_(None)) if only_missing else select(Profile.id)).all()
    for i in range(0, len(ids), 5000):
        rows = s.execute(select(Profile.id, *[getattr(Profile, k) for k in SCORE_INPUTS]).where(Profile.id.in_(ids[i:i + 5000]))).all()
        batch = []
        for row in rows:
            r = explain_score(dict(zip(SCORE_INPUTS, row[1:])), cfg)
            batch.append({"id": row[0], "score": r["score"], "category": r["category"], "score_breakdown": r["breakdown"], "completeness": r["completeness"]})
        s.execute(update(Profile), batch); n += len(batch)
        if progress: s.commit(); progress(n, len(ids))
    s.commit(); return n

def create_profile(s, url: str) -> Profile:
    p = Profile(url=url, verification_status="discovered", pipeline_status="discovered",
                retention_until=now() + timedelta(days=int(get_setting(s, "retention_days"))))
    s.add(p); s.flush(); return p

def merge_fields(s, p: Profile, fields: dict[str, Field], record_history=True) -> list[str]:
    """Lower-trust sources never overwrite higher-trust ones; every accepted field keeps its source."""
    prov, changed = dict(p.field_sources or {}), []
    for k, f in fields.items():
        if f.value is None: continue
        cur = prov.get(k)
        if cur and RANK[cur["source_type"]] > RANK[f.source_type]: continue
        old = getattr(p, k)
        if old != f.value:
            if record_history: s.add(ProfileHistory(profile_id=p.id, field=k, old=None if old is None else str(old), new=str(f.value)))
            setattr(p, k, f.value); changed.append(k)
        prov[k] = {"source_url": f.source_url, "source_type": f.source_type, "confidence": f.confidence, "at": now().isoformat()}
    p.field_sources = prov
    apply_score(p, active_config(s))
    return changed

def confirm_field(s, p: Profile, field: str, source_url: str):
    value = "explicit" if field == "nationality_status" else getattr(p, field, None)
    if value is None or field not in SCORED:
        raise ValueError(f"'{field}' has no value to verify")
    merge_fields(s, p, {field: Field(value, source_url, "manual_verification", 1.0)})
