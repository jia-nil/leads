import os
# Tests ALWAYS use TEST_DATABASE_URL (default: a throwaway SQLite file), never a DATABASE_URL from your shell.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite:///./test_leads.db")
os.environ.update(RATE_LIMIT_SECONDS="0", JWT_SECRET="test-secret-test-secret-test-secret", SCHEDULER_MODE="off", ENVIRONMENT="test")
if os.environ["DATABASE_URL"].startswith("sqlite") and os.path.exists("test_leads.db"): os.remove("test_leads.db")
import pytest
from fastapi.testclient import TestClient
from app.db import engine
from app.models import Base
if not os.environ.get("SKIP_CREATE_ALL"):          # set when the schema was built by `alembic upgrade head`
    Base.metadata.drop_all(engine); Base.metadata.create_all(engine)

@pytest.fixture(scope="session")
def api():
    from app.main import app
    with TestClient(app) as c:
        c.post("/api/auth/bootstrap", json={"email": "admin@x.io", "password": "pw-12345678"})
        t = c.post("/api/auth/login", json={"email": "admin@x.io", "password": "pw-12345678"}).json()["token"]
        c.headers["Authorization"] = f"Bearer {t}"
        yield c
