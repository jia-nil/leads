from datetime import date, datetime, time, timezone
from pydantic import BaseModel
from sqlalchemy import and_, or_, select
from .models import Profile, ProfileTag

class FilterSpec(BaseModel):
    q: str | None = None
    country: str | None = None
    university: str | None = None
    degree: str | None = None
    field: str | None = None
    year: int | None = None
    min_score: float | None = None
    max_score: float | None = None
    category: str | None = None
    nationality: str | None = None          # explicit | unknown
    verification: str | None = None
    pipeline_status: str | None = None
    has_work_experience: bool | None = None
    min_completeness: float | None = None
    discovered_from: date | None = None
    discovered_to: date | None = None
    tag: str | None = None
    assigned_to: int | None = None

    def active(self) -> dict:
        return {k: v for k, v in self.model_dump(mode="json", exclude_none=True).items() if v != ""}

SORTS = {"score": Profile.score, "name": Profile.name, "discovered": Profile.first_seen, "graduation_year": Profile.graduation_year,
         "completeness": Profile.completeness, "updated": Profile.last_seen}

def filtered(f: FilterSpec, sort: str = "score", order: str = "desc"):
    st = select(Profile)
    for col, val in [(Profile.country, f.country), (Profile.university, f.university), (Profile.degree, f.degree),
                     (Profile.field_of_study, f.field), (Profile.graduation_year, f.year), (Profile.category, f.category),
                     (Profile.nationality_status, f.nationality), (Profile.verification_status, f.verification),
                     (Profile.pipeline_status, f.pipeline_status)]:
        if val not in (None, ""): st = st.where(col == val)
    if f.min_score is not None: st = st.where(Profile.score >= f.min_score)
    if f.max_score is not None: st = st.where(Profile.score <= f.max_score)
    if f.min_completeness is not None: st = st.where(Profile.completeness >= f.min_completeness)
    if f.has_work_experience is True: st = st.where(or_(Profile.work_experience.is_not(None), Profile.current_job_title.is_not(None)))
    if f.has_work_experience is False: st = st.where(and_(Profile.work_experience.is_(None), Profile.current_job_title.is_(None)))
    if f.discovered_from: st = st.where(Profile.first_seen >= datetime.combine(f.discovered_from, time.min, tzinfo=timezone.utc))
    if f.discovered_to: st = st.where(Profile.first_seen <= datetime.combine(f.discovered_to, time.max, tzinfo=timezone.utc))
    if f.tag: st = st.where(Profile.id.in_(select(ProfileTag.profile_id).where(ProfileTag.tag == f.tag.lower())))
    if f.assigned_to is not None: st = st.where(Profile.assigned_to == f.assigned_to)
    if f.q: st = st.where(Profile.name.ilike(f"%{f.q}%") | Profile.headline.ilike(f"%{f.q}%"))
    col = SORTS[sort]
    return st.order_by(col.is_(None), col.desc() if order == "desc" else col.asc(), Profile.id)

def row(p: Profile):
    return {c.name: getattr(p, c.name) for c in Profile.__table__.columns if c.name != "content_hash"}
