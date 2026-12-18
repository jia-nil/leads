from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from .auth import READ, WRITE, current_user
from .db import get_db
from .models import *
from .search import row

router = APIRouter(prefix="/api")
CHANNELS = ("email", "phone", "video", "event", "referral", "other")

def _p(db, pid) -> Profile:
    p = db.get(Profile, pid)
    if not p: raise HTTPException(404)
    return p

def consent_status(db, pid) -> str:
    c = db.scalar(select(ConsentRecord).where(ConsentRecord.profile_id == pid).order_by(ConsentRecord.id.desc()).limit(1))
    return c.status if c else "unknown"

def crm_extras(db, p: Profile) -> dict:
    email = lambda uid: (db.get(User, uid).email if uid else None)
    g = lambda m, *o: db.scalars(select(m).where(m.profile_id == p.id).order_by(*o)).all()
    return {"tags": [t.tag for t in g(ProfileTag, ProfileTag.tag)], "assigned_email": email(p.assigned_to), "consent_status": consent_status(db, p.id),
            "notes": [{"id": n.id, "body": n.body, "author": email(n.user_id), "created_at": n.created_at} for n in g(RecruiterNote, RecruiterNote.id.desc())],
            "consent": [{"status": c.status, "reference": c.reference, "notes": c.notes, "by": email(c.recorded_by), "at": c.recorded_at} for c in g(ConsentRecord, ConsentRecord.id.desc())],
            "contacts": [{"id": c.id, "channel": c.channel, "summary": c.summary, "lawful_basis": c.lawful_basis, "occurred_at": c.occurred_at, "by": email(c.recorded_by)} for c in g(ContactRecord, ContactRecord.occurred_at.desc())],
            "lists": [{"id": l.id, "name": l.name} for l in db.scalars(select(CandidateList).join(CandidateListMember, CandidateListMember.list_id == CandidateList.id).where(CandidateListMember.profile_id == p.id))]}

class NoteIn(BaseModel): body: str
class TagIn(BaseModel): tag: str
class AssignIn(BaseModel): user_id: int | None = None
class ConsentIn(BaseModel): status: str; reference: str; notes: str | None = None
class OptOutIn(BaseModel): reason: str | None = None
class ContactIn(BaseModel): channel: str; summary: str; lawful_basis: str; occurred_at: datetime | None = None

@router.post("/profiles/{pid}/notes", dependencies=WRITE)
def add_note(pid: int, b: NoteIn, db=Depends(get_db), user: User = Depends(current_user)):
    _p(db, pid)
    if not b.body.strip() or len(b.body) > 5000: raise HTTPException(422, "A note must be 1-5000 characters")
    n = RecruiterNote(profile_id=pid, user_id=user.id, body=b.body.strip()); db.add(n); db.commit(); return {"id": n.id}

@router.delete("/notes/{nid}", dependencies=WRITE)
def del_note(nid: int, db=Depends(get_db), user: User = Depends(current_user)):
    n = db.get(RecruiterNote, nid)
    if not n or (n.user_id != user.id and user.role != "admin"): raise HTTPException(404)
    db.delete(n); db.commit(); return {"deleted": nid}

@router.post("/profiles/{pid}/tags", dependencies=WRITE)
def add_tag(pid: int, b: TagIn, db=Depends(get_db)):
    _p(db, pid); tag = " ".join(b.tag.lower().split())[:40]
    if not tag: raise HTTPException(422, "Tag required")
    if not db.scalar(select(ProfileTag.id).where(ProfileTag.profile_id == pid, ProfileTag.tag == tag)): db.add(ProfileTag(profile_id=pid, tag=tag)); db.commit()
    return {"tag": tag}

@router.delete("/profiles/{pid}/tags/{tag}", dependencies=WRITE)
def del_tag(pid: int, tag: str, db=Depends(get_db)):
    for t in db.scalars(select(ProfileTag).where(ProfileTag.profile_id == pid, ProfileTag.tag == tag.lower())): db.delete(t)
    db.commit(); return {"removed": tag}

@router.get("/tags", dependencies=READ)
def tags(db=Depends(get_db)):
    return [{"tag": t, "count": c} for t, c in db.execute(select(ProfileTag.tag, func.count()).group_by(ProfileTag.tag).order_by(ProfileTag.tag))]

@router.get("/team", dependencies=READ)
def team(db=Depends(get_db)):
    return [{"id": u.id, "email": u.email} for u in db.scalars(select(User).where(User.is_active.is_(True), User.role.in_(("recruiter", "admin"))).order_by(User.email))]

@router.put("/profiles/{pid}/assign", dependencies=WRITE)
def assign(pid: int, b: AssignIn, db=Depends(get_db)):
    p = _p(db, pid)
    if b.user_id is not None:
        u = db.get(User, b.user_id)
        if not u or not u.is_active or u.role not in ("recruiter", "admin"): raise HTTPException(422, "Assignee must be an active recruiter or admin")
    db.add(ProfileHistory(profile_id=pid, field="assigned_to", old=None if p.assigned_to is None else str(p.assigned_to), new=None if b.user_id is None else str(b.user_id)))
    p.assigned_to = b.user_id; db.commit(); return {"assigned_to": b.user_id}

@router.post("/profiles/{pid}/consent", dependencies=WRITE)
def add_consent(pid: int, b: ConsentIn, db=Depends(get_db), user: User = Depends(current_user)):
    p = _p(db, pid)
    if b.status not in ("granted", "withdrawn") or not b.reference.strip(): raise HTTPException(422, "status must be granted or withdrawn, and a reference to the consent record is required")
    if p.opted_out and b.status == "granted": raise HTTPException(409, "This candidate has opted out")
    db.add(ConsentRecord(profile_id=pid, status=b.status, reference=b.reference.strip(), notes=b.notes, recorded_by=user.id)); db.commit()
    return {"consent_status": b.status}

@router.post("/profiles/{pid}/opt-out", dependencies=WRITE)
def opt_out(pid: int, b: OptOutIn, db=Depends(get_db), user: User = Depends(current_user)):
    p = _p(db, pid)
    if not p.opted_out:
        p.opted_out, p.opted_out_at = True, now()
        db.add(ProfileHistory(profile_id=pid, field="opted_out", old="false", new=b.reason or "true"))
        if p.pipeline_status != "archived": db.add(ProfileHistory(profile_id=pid, field="pipeline_status", old=p.pipeline_status, new="archived")); p.pipeline_status = "archived"
        for m in db.scalars(select(CandidateListMember).where(CandidateListMember.profile_id == pid)): db.delete(m)
        db.add(AuditLog(user_id=user.id, action="opt-out", target=f"profile {pid}")); db.commit()
    return {"opted_out": True}

@router.post("/profiles/{pid}/contacts", dependencies=WRITE)
def add_contact(pid: int, b: ContactIn, db=Depends(get_db), user: User = Depends(current_user)):
    p = _p(db, pid)
    if b.channel not in CHANNELS or not b.summary.strip() or not b.lawful_basis.strip(): raise HTTPException(422, f"channel must be one of {CHANNELS}; summary and lawful basis are required")
    if p.opted_out: raise HTTPException(409, "This candidate has opted out; contact cannot be recorded")
    if consent_status(db, pid) == "withdrawn": raise HTTPException(409, "Consent was withdrawn; contact cannot be recorded")
    c = ContactRecord(profile_id=pid, channel=b.channel, summary=b.summary.strip(), lawful_basis=b.lawful_basis.strip(), occurred_at=b.occurred_at or now(), recorded_by=user.id)
    db.add(c); db.commit(); return {"id": c.id}

class ListIn(BaseModel): name: str; description: str | None = None; job_id: int | None = None
class MembersIn(BaseModel): profile_ids: list[int]

@router.post("/lists", dependencies=WRITE)
def create_list(b: ListIn, db=Depends(get_db), user: User = Depends(current_user)):
    if not b.name.strip(): raise HTTPException(422, "Name required")
    if db.scalar(select(CandidateList.id).where(CandidateList.name == b.name.strip())): raise HTTPException(409, "A list with that name exists")
    if b.job_id is not None and not db.get(Vacancy, b.job_id): raise HTTPException(422, "Unknown job")
    l = CandidateList(name=b.name.strip(), description=b.description, owner_id=user.id, job_id=b.job_id); db.add(l); db.commit(); return {"id": l.id, "name": l.name}

@router.get("/lists", dependencies=READ)
def lists(db=Depends(get_db)):
    counts = dict(db.execute(select(CandidateListMember.list_id, func.count()).group_by(CandidateListMember.list_id)).all())
    return [{"id": l.id, "name": l.name, "description": l.description, "job_id": l.job_id, "count": counts.get(l.id, 0), "created_at": l.created_at} for l in db.scalars(select(CandidateList).order_by(CandidateList.name))]

@router.get("/lists/{lid}", dependencies=READ)
def get_list(lid: int, db=Depends(get_db)):
    l = db.get(CandidateList, lid)
    if not l: raise HTTPException(404)
    ps = db.scalars(select(Profile).join(CandidateListMember, CandidateListMember.profile_id == Profile.id).where(CandidateListMember.list_id == lid).order_by(Profile.score.desc())).all()
    return {"id": l.id, "name": l.name, "description": l.description, "job_id": l.job_id, "items": [row(p) for p in ps]}

@router.post("/lists/{lid}/members", dependencies=WRITE)
def add_members(lid: int, b: MembersIn, db=Depends(get_db), user: User = Depends(current_user)):
    if not db.get(CandidateList, lid): raise HTTPException(404)
    if not b.profile_ids or len(b.profile_ids) > 500: raise HTTPException(422, "Add 1-500 profiles at a time")
    out = dict(added=0, already=0, opted_out=0, missing=0)
    for pid in dict.fromkeys(b.profile_ids):
        p = db.get(Profile, pid)
        if not p: out["missing"] += 1
        elif p.opted_out: out["opted_out"] += 1
        elif db.scalar(select(CandidateListMember.id).where(CandidateListMember.list_id == lid, CandidateListMember.profile_id == pid)): out["already"] += 1
        else: db.add(CandidateListMember(list_id=lid, profile_id=pid, added_by=user.id)); out["added"] += 1
    db.commit(); return out

@router.delete("/lists/{lid}/members/{pid}", dependencies=WRITE)
def remove_member(lid: int, pid: int, db=Depends(get_db)):
    for m in db.scalars(select(CandidateListMember).where(CandidateListMember.list_id == lid, CandidateListMember.profile_id == pid)): db.delete(m)
    db.commit(); return {"removed": pid}

@router.delete("/lists/{lid}", dependencies=WRITE)
def delete_list(lid: int, db=Depends(get_db), user: User = Depends(current_user)):
    l = db.get(CandidateList, lid)
    if not l or (l.owner_id != user.id and user.role != "admin"): raise HTTPException(404)
    for m in db.scalars(select(CandidateListMember).where(CandidateListMember.list_id == lid)): db.delete(m)
    db.flush()   # children first: PostgreSQL enforces the foreign key
    db.delete(l); db.commit(); return {"deleted": lid}
