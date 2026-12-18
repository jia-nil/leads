"""Auto-routing of hot candidates to a CRM list with round-robin assignment. Nothing is sent to anyone.

A profile is routed only when ALL of these hold (a human decision always stays possible afterwards):
  * score >= HOT_LIST_THRESHOLD (default 75)
  * a person has verified the profile (verification_status == "verified")
  * not opted out and consent not withdrawn
  * never routed before (a recruiter who removes someone from the list is not overruled on the next run)
Every decision is written to ProfileHistory.
"""
import os
from sqlalchemy import select
from .models import AppSetting, CandidateList, CandidateListMember, ConsentRecord, Profile, ProfileHistory, User

CURSOR_KEY = "routing:last_assignee"

def hot_threshold() -> float: return float(os.environ.get("HOT_LIST_THRESHOLD", 75))
def hot_list_name() -> str: return (os.environ.get("HOT_LIST_NAME") or "Hot leads").strip()[:120]

def _assignees(s) -> list[int]:
    """Active recruiters; if a team has none, active admins. Ordered so round-robin is stable."""
    for roles in (("recruiter",), ("admin",)):
        ids = s.scalars(select(User.id).where(User.is_active.is_(True), User.role.in_(roles)).order_by(User.id)).all()
        if ids: return list(ids)
    return []

def _next_assignee(s, ids: list[int]) -> int:
    row = s.get(AppSetting, CURSOR_KEY); last = row.value if row else None
    nxt = next((i for i in ids if last is None or i > last), ids[0])
    if row: row.value = nxt
    else: s.add(AppSetting(key=CURSOR_KEY, value=nxt))
    return nxt

def _withdrawn(s, pid: int) -> bool:
    c = s.scalar(select(ConsentRecord).where(ConsentRecord.profile_id == pid).order_by(ConsentRecord.id.desc()).limit(1))
    return bool(c and c.status == "withdrawn")

def route_hot_profiles(s, profile_ids: list[int] | None = None) -> dict:
    thr, name = hot_threshold(), hot_list_name()
    out = {"routed": 0, "assigned": 0, "skipped_consent": 0}
    q = select(Profile).where(Profile.score >= thr, Profile.opted_out.is_(False), Profile.verification_status == "verified").order_by(Profile.id)
    if profile_ids is not None: q = q.where(Profile.id.in_(profile_ids))
    already = set(s.scalars(select(ProfileHistory.profile_id).where(ProfileHistory.field == "auto_routed")))
    todo = [p for p in s.scalars(q) if p.id not in already]
    if not todo: return out
    team = _assignees(s)
    lst = s.scalar(select(CandidateList).where(CandidateList.name == name))
    if lst is None:
        owner = s.scalar(select(User.id).where(User.role == "admin", User.is_active.is_(True)).order_by(User.id))
        if owner is None: return out                      # nobody to own the list yet
        lst = CandidateList(name=name, description="Filled automatically from high-scoring, human-verified profiles", owner_id=owner); s.add(lst); s.flush()
    for p in todo:
        if _withdrawn(s, p.id): out["skipped_consent"] += 1; continue
        if not s.scalar(select(CandidateListMember.id).where(CandidateListMember.list_id == lst.id, CandidateListMember.profile_id == p.id)):
            s.add(CandidateListMember(list_id=lst.id, profile_id=p.id, added_by=lst.owner_id))
        s.add(ProfileHistory(profile_id=p.id, field="auto_routed", old=None, new=f"added to list '{name}' (score {p.score:g} >= {thr:g}, verified)"))
        if p.assigned_to is None and team:                # a manual assignment is never overwritten
            uid = _next_assignee(s, team)
            s.add(ProfileHistory(profile_id=p.id, field="assigned_to", old=None, new=str(uid))); p.assigned_to = uid; out["assigned"] += 1
        out["routed"] += 1
    s.flush(); return out
