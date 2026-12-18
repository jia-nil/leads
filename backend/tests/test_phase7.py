import json, logging
import pytest
from fastapi.testclient import TestClient
from app import cli
from app.db import SessionLocal
from app.models import User
from app.observability import JsonFormatter
from app.security import assert_production_ready

def test_health_and_readiness(api):
    anon = TestClient(api.app)
    assert anon.get("/api/health").json() == {"status": "ok"} and anon.get("/api/ready").json() == {"status": "ready"}      # no auth needed for probes

def test_request_ids_and_error_responses_leak_nothing(api):
    assert api.get("/api/health", headers={"X-Request-ID": "trace-42"}).headers["X-Request-ID"] == "trace-42"
    assert len(api.get("/api/health").headers["X-Request-ID"]) == 12
    def boom(): raise RuntimeError("secret database password is hunter2")
    api.app.add_api_route("/api/_boom", boom)
    r = api.get("/api/_boom")
    assert r.status_code == 500 and r.json()["detail"] == "Internal server error" and r.json()["request_id"] == r.headers["X-Request-ID"] and "hunter2" not in r.text

def test_logs_are_json_and_never_contain_query_strings(api, caplog):
    with caplog.at_level(logging.INFO, logger="app.request"): api.get("/api/profiles?q=Jane Secretname")
    rec = [r for r in caplog.records if r.name == "app.request" and r.fields["path"] == "/api/profiles"][-1]
    line = json.loads(JsonFormatter().format(rec))
    assert line["status"] == 200 and line["method"] == "GET" and "ms" in line and "Secretname" not in json.dumps(line)

def test_login_throttling(api):
    anon = TestClient(api.app); bad = lambda e: anon.post("/api/auth/login", json={"email": e, "password": "wrong-password-1"}).status_code
    api.post("/api/users", json={"email": "p7t@x.io", "password": "right-password-7", "role": "viewer"})
    assert [bad("p7t@x.io") for _ in range(5)] == [401] * 5
    assert bad("p7t@x.io") == 429
    assert anon.post("/api/auth/login", json={"email": "p7t@x.io", "password": "right-password-7"}).status_code == 429       # even the right password waits out the window
    assert anon.post("/api/auth/login", json={"email": "admin@x.io", "password": "pw-12345678"}).status_code == 200            # other accounts unaffected

def test_production_guards(api, monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    for bad in ("", "short", "change-me-to-a-long-random-string", "dev-only-change-me"):
        monkeypatch.setenv("JWT_SECRET", bad)
        with pytest.raises(RuntimeError): assert_production_ready()
    monkeypatch.setenv("JWT_SECRET", "x" * 40); assert_production_ready()
    assert TestClient(api.app).post("/api/auth/bootstrap", json={"email": "evil@x.io", "password": "pw-12345678"}).status_code == 404   # no open admin creation in production

def test_cli_creates_admin_without_http(api):
    assert cli.create_admin("Cli.Admin@X.io", "long-enough-pw-1") == "cli.admin@x.io"
    with SessionLocal() as s: assert s.query(User).filter_by(email="cli.admin@x.io", role="admin").count() == 1
    for args in (("cli.admin@x.io", "long-enough-pw-1"), ("bad", "long-enough-pw-1"), ("ok@x.io", "short")):
        with pytest.raises(ValueError): cli.create_admin(*args)
    assert TestClient(api.app).post("/api/auth/login", json={"email": "cli.admin@x.io", "password": "long-enough-pw-1"}).status_code == 200

def test_provider_api_keys_never_reach_logs(api, caplog):
    import asyncio, httpx
    from app.providers import SerpApiProvider
    caplog.set_level(logging.DEBUG)
    asyncio.run(SerpApiProvider("SECRETKEY123", httpx.MockTransport(lambda r: httpx.Response(200, json={"organic_results": []}))).search("Jane Secretname"))
    assert "SECRETKEY123" not in caplog.text and "Secretname" not in caplog.text       # httpx logs full request URLs at INFO by default

def test_check_provider_command_reports_success_and_failure(api, capsys, monkeypatch):
    assert cli.main(["check-provider"]) == 0 and "OK: 5 results" in capsys.readouterr().out
    class Boom:
        name, limit = "boom", 0
        async def search(self, q, page=1): raise RuntimeError("HTTP 401 for key SECRETKEY999")
    monkeypatch.setattr("app.cache.build_provider", lambda sf, ttl_days=None: Boom())
    assert cli.main(["check-provider", "x"]) == 1 and "FAILED" in capsys.readouterr().out
    assert cli.main(["nonsense"]) == 2
