from datetime import date
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from .auth import READ, WRITE, current_user
from .db import get_db
from .models import Profile, Task, User

router = APIRouter(prefix="/api")

class TaskIn(BaseModel):
    profile_id: int
    text: str
    due_date: date
    assigned_to: int | None = None      # default: yourself

def _out(db, t: Task) -> dict:
    p, u = db.get(Profile, t.profile_id), db.get(User, t.assigned_to)
    return {"id": t.id, "profile_id": t.profile_id, "profile_name": p.name if p else None, "assigned_to": t.assigned_to, "assigned_email": u.email if u else None,
            "text": t.text, "due_date": t.due_date, "done": t.done, "overdue": (not t.done) and t.due_date < date.today(), "created_at": t.created_at}

def _mine(db, tid: int, user: User) -> Task:
    t = db.get(Task, tid)
    if not t or (t.assigned_to != user.id and user.role != "admin"): raise HTTPException(404)
    return t

@router.post("/tasks", dependencies=WRITE)
def create(b: TaskIn, db=Depends(get_db), user: User = Depends(current_user)):
    p = db.get(Profile, b.profile_id)
    if not p: raise HTTPException(404, "Profile not found")
    if p.opted_out: raise HTTPException(409, "This candidate opted out: follow-ups cannot be created")
    text = " ".join(b.text.split())
    if not 1 <= len(text) <= 500: raise HTTPException(422, "A task needs 1-500 characters of text")
    uid = b.assigned_to or user.id
    a = db.get(User, uid)
    if not a or not a.is_active or a.role not in ("recruiter", "admin"): raise HTTPException(422, "Assignee must be an active recruiter or admin")
    t = Task(profile_id=p.id, assigned_to=uid, text=text, due_date=b.due_date); db.add(t); db.commit()
    return _out(db, t)

@router.get("/tasks", dependencies=READ)
def list_(scope: str = "mine", status: str = "open", due: str | None = None, db=Depends(get_db), user: User = Depends(current_user)):
    """scope=mine (default) or all (admins); status=open|done|all; due=today|overdue."""
    if scope not in ("mine", "all") or status not in ("open", "done", "all") or due not in (None, "today", "overdue"): raise HTTPException(422, "Invalid filter")
    if scope == "all" and user.role != "admin": raise HTTPException(403, "Only admins can see everyone's tasks")
    st = select(Task).order_by(Task.due_date, Task.id)
    if scope == "mine": st = st.where(Task.assigned_to == user.id)
    if status != "all": st = st.where(Task.done.is_(status == "done"))
    if due == "today": st = st.where(Task.due_date == date.today())
    if due == "overdue": st = st.where(Task.due_date < date.today(), Task.done.is_(False))
    return [_out(db, t) for t in db.scalars(st.limit(500))]

@router.get("/profiles/{pid}/tasks", dependencies=READ)
def for_profile(pid: int, db=Depends(get_db)):
    return [_out(db, t) for t in db.scalars(select(Task).where(Task.profile_id == pid).order_by(Task.done, Task.due_date))]

@router.post("/tasks/{tid}/complete", dependencies=WRITE)
def complete(tid: int, db=Depends(get_db), user: User = Depends(current_user)):
    t = _mine(db, tid, user); t.done = True; db.commit(); return _out(db, t)

@router.post("/tasks/{tid}/reopen", dependencies=WRITE)
def reopen(tid: int, db=Depends(get_db), user: User = Depends(current_user)):
    t = _mine(db, tid, user); t.done = False; db.commit(); return _out(db, t)

@router.delete("/tasks/{tid}", dependencies=WRITE)
def delete(tid: int, db=Depends(get_db), user: User = Depends(current_user)):
    t = _mine(db, tid, user); db.delete(t); db.commit(); return {"deleted": tid}
