"""Seeds N synthetic profiles into an EMPTY migrated database and times the heavy endpoints.
Usage: BENCH_DATABASE_URL=postgresql+psycopg://... python scripts/benchmark.py [N]   (never run against real data)"""
import os, random, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATABASE_URL"] = os.environ["BENCH_DATABASE_URL"]
os.environ.update(JWT_SECRET="bench-secret-bench-secret-bench-secret", SCHEDULER_MODE="off", ENVIRONMENT="test")
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, func
from app.db import SessionLocal
from app.main import app
from app.models import Profile, User, ProfileTag, ConsentRecord, now
from app.scoring import explain_score
from app.security import hash_password

N = int(sys.argv[1]) if len(sys.argv) > 1 else 20000
random.seed(7)
COUNTRIES = ["United Kingdom", "United States", "Canada", "Australia", "Germany", "Ireland", "France", "Netherlands", "New Zealand", "Singapore"] * 2 + ["Sweden", "Italy", "Spain", "Japan", "UAE"]
UNIS = [f"University {i}" for i in range(80)]; DEGREES = ["Master's", "MBA", "Bachelor's", "PhD", None]; FIELDS = ["Computer Science", "Data Science", "Finance", "Mechanical Engineering", None]
SKILLS = ["python", "sql", "excel", "react", "finance"]

with SessionLocal() as s:
    assert s.scalar(select(func.count()).select_from(Profile)) == 0, "database must be empty"
    s.add(User(email="bench@x.io", password_hash=hash_password("bench-pass-123"), role="admin")); s.commit()
    rows = []
    for i in range(N):
        a = dict(name=f"Person {i}", headline=("Analyst using " + ", ".join(random.sample(SKILLS, 2))) if random.random() < .7 else None, university=random.choice(UNIS), country=random.choice(COUNTRIES),
                 degree=random.choice(DEGREES), field_of_study=random.choice(FIELDS), graduation_year=random.choice([2025, 2026, 2027, 2028, None]), education_status=random.choice(["student", "student", "alumni", "unknown"]),
                 nationality_status="explicit" if random.random() < .7 else "unknown", location=None, current_job_title="Analyst" if random.random() < .3 else None, summary=None, previous_university=None,
                 work_experience=[{"years": random.choice([1, 2, 3])}] if random.random() < .3 else None)
        r = explain_score(a)
        rows.append({**a, "url": f"https://www.linkedin.com/in/bench-{i}", "score": r["score"], "category": r["category"], "score_breakdown": r["breakdown"], "completeness": r["completeness"],
                     "verification_status": "discovered", "pipeline_status": random.choice(["discovered", "discovered", "shortlisted", "under_review"]), "field_sources": {}, "opted_out": False,
                     "first_seen": now(), "last_seen": now(), "updated_at": now(), "retention_until": now()})
    t = time.time(); [s.execute(insert(Profile), rows[i:i + 2000]) for i in range(0, N, 2000)]; s.commit()
    ids = s.scalars(select(Profile.id)).all()
    s.execute(insert(ProfileTag), [{"profile_id": i, "tag": "bench"} for i in ids[::3]]); s.execute(insert(ConsentRecord), [{"profile_id": i, "status": "granted", "reference": "b", "recorded_by": 1, "recorded_at": now()} for i in ids[::2]]); s.commit()
    print(f"seeded {N} profiles in {time.time() - t:.1f}s")

with TestClient(app) as c:
    c.headers["Authorization"] = "Bearer " + c.post("/api/auth/login", json={"email": "bench@x.io", "password": "bench-pass-123"}).json()["token"]
    vid = c.post("/api/vacancies", json={"title": "Analyst", "employer": "Bench", "country": "Canada", "required_degrees": ["MBA"], "required_skills": ["python", "sql"], "min_experience_years": 2}).json()["id"]
    def timed(label, fn):
        t = time.time(); r = fn(); ms = (time.time() - t) * 1000; ok = getattr(r, "status_code", 200) == 200
        print(f"{label:<44}{ms:>9.0f} ms  {'' if ok else 'HTTP ' + str(r.status_code) + ' ' + r.text[:120]}"); return r
    timed("list: filter country+score, sorted, page 1", lambda: c.get("/api/profiles?country=Canada&min_score=50&sort=score"))
    timed("list: text search", lambda: c.get("/api/profiles?q=Person 12"))
    timed("list: tag filter + work experience", lambda: c.get("/api/profiles?tag=bench&has_work_experience=true"))
    timed("filter options", lambda: c.get("/api/filters"))
    timed("stats", lambda: c.get("/api/stats"))
    timed("analytics overview", lambda: c.get("/api/analytics/overview"))
    timed(f"export CSV, all {N} rows", lambda: c.get("/api/export?fmt=csv"))
    timed(f"match {N} candidates to a vacancy", lambda: c.post(f"/api/vacancies/{vid}/match"))
    timed("matches page 1", lambda: c.get(f"/api/vacancies/{vid}/matches"))
    timed(f"export all {N} job matches", lambda: c.get(f"/api/vacancies/{vid}/matches/export?fmt=csv&min_score=0"))
    timed(f"rescore {N} profiles (scoring config save)", lambda: c.put("/api/scoring/config", json={"config": {"relevant_degrees": ["MBA", "Master's"]}}))
    timed("bulk action on 5000 filtered profiles", lambda: c.post("/api/profiles/bulk", json={"filters": {"country": "Canada"}, "action": "pipeline_status", "value": "under_review"}))
