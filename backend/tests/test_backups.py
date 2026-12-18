import json, os, shutil, subprocess, sys, uuid
from datetime import timedelta
from pathlib import Path
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from app import backups
from app.models import now

# ---------- health assessment (no database server needed) ----------
def status(tmp, backup=None, restore=None):
    tmp.mkdir(parents=True, exist_ok=True)
    for name, d in (("status-backup.json", backup), ("status-restore.json", restore)):
        if d is not None: (tmp / name).write_text(json.dumps(d))
    return backups.read_status(str(tmp))
iso = lambda delta=timedelta(0): (now() - delta).strftime("%Y-%m-%dT%H:%M:%SZ")

def test_backup_health_states(tmp_path, monkeypatch):
    monkeypatch.delenv("BACKUP_DIR", raising=False)
    assert backups.assess(backups.read_status())["state"] == "not_configured"
    assert backups.assess(status(tmp_path / "x"))["state"] == "never"
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir(); (tmp_path / "c").mkdir(); (tmp_path / "d").mkdir(); (tmp_path / "e").mkdir()
    assert backups.assess(status(tmp_path / "a", {"ok": False, "at": iso(), "error": "pg_dump failed"}))["state"] == "backup_failed"
    assert backups.assess(status(tmp_path / "b", {"ok": True, "at": iso(timedelta(hours=40))}))["state"] == "stale"
    ok_b = {"ok": True, "at": iso(timedelta(hours=3))}
    assert backups.assess(status(tmp_path / "c", ok_b, {"ok": False, "at": iso(), "error": "schema version mismatch"}))["state"] == "restore_failed"
    assert backups.assess(status(tmp_path / "d", ok_b, {"ok": True, "at": iso(timedelta(days=12))}))["state"] == "restore_stale"
    a = backups.assess(status(tmp_path / "e", ok_b, {"ok": True, "at": iso(timedelta(days=2))})); assert a["state"] == "ok" and "restore test passed" in a["message"]
    assert backups.assess(status(tmp_path / "f", ok_b))["state"] == "untested"          # a fresh install is not an emergency

def test_admins_are_alerted_once_a_day_and_see_the_status(api, tmp_path, monkeypatch):
    from app.db import SessionLocal
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path))
    assert api.get("/api/admin/backups").json()["state"] == "never"
    (tmp_path / "status-backup.json").write_text(json.dumps({"ok": False, "at": iso(), "error": "disk full"}))
    r = api.get("/api/admin/backups").json(); assert r["state"] == "backup_failed" and "disk full" in r["message"] and r["backup"]["ok"] is False
    for _ in range(2):
        with SessionLocal() as s: backups.check_backups(s); s.commit()
    items = [n for n in api.get("/api/notifications").json()["items"] if n["kind"] == "backup"]; assert len(items) == 1 and "disk full" in items[0]["body"]
    monkeypatch.delenv("BACKUP_DIR"); assert api.get("/api/admin/backups").json()["state"] == "not_configured"

# ---------- the real scripts against a real PostgreSQL ----------
URL = make_url(os.environ["DATABASE_URL"]) if os.environ.get("DATABASE_URL", "").startswith("postgresql") else None
TOOLS = all(shutil.which(t) for t in ("pg_dump", "pg_restore", "psql", "openssl"))
pg = pytest.mark.skipif(not (URL and TOOLS), reason="needs PostgreSQL (TEST_DATABASE_URL) and the pg_dump/pg_restore/psql/openssl tools")
SCRIPTS = Path(__file__).resolve().parents[2] / "deploy" / "backup"
BACKEND = Path(__file__).resolve().parents[1]

def admin_engine(): return create_engine(URL.set(database="postgres"), isolation_level="AUTOCOMMIT")

@pytest.fixture
def source(tmp_path):
    """A throwaway database with the real schema (built by the migrations) and some data."""
    name = f"bk_src_{uuid.uuid4().hex[:8]}"
    with admin_engine().connect() as c: c.execute(text(f'create database "{name}"'))
    url = URL.set(database=name).render_as_string(hide_password=False)
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env={**os.environ, "DATABASE_URL": url}, check=True, capture_output=True)
    e = create_engine(url)
    with e.begin() as c:
        for i in range(6): c.execute(text("insert into users(email,password_hash,role,is_active,created_at,email_notifications,token_version,mfa_enabled) values(:e,'h','viewer',true,now(),true,0,false)"), {"e": f"u{i}@x.io"})
        for i in range(40): c.execute(text("insert into profiles(url,education_status,nationality_status,verification_status,pipeline_status,completeness,score,category,first_seen,last_seen,updated_at,opted_out) values(:u,'unknown','unknown','discovered','discovered',0,0,'x',now(),now(),now(),false)"), {"u": f"https://www.linkedin.com/in/bk-{i}"})
    env = {**os.environ, "PGHOST": URL.host or "localhost", "PGPORT": str(URL.port or 5432), "PGUSER": URL.username, "PGPASSWORD": URL.password or "", "PGDATABASE": name, "BACKUP_DIR": str(tmp_path / "bk")}
    for k in ("BACKUP_PASSPHRASE", "BACKUP_UPLOAD_COMMAND"): env.pop(k, None)
    yield env, e, name
    e.dispose()
    with admin_engine().connect() as c:
        for db in [r[0] for r in c.execute(text("select datname from pg_database where datname like :p"), {"p": f"{name}%"})] + [r[0] for r in c.execute(text("select datname from pg_database where datname like 'restore_check_%'"))]:
            c.execute(text(f'drop database if exists "{db}" with (force)'))

def run(script, env, *args, **extra):
    return subprocess.run(["sh", str(SCRIPTS / script), *args], env={**env, **extra}, capture_output=True, text=True, timeout=120)
def jfile(env, name): return json.loads((Path(env["BACKUP_DIR"]) / name).read_text())
def dumps(env): return sorted(p for p in Path(env["BACKUP_DIR"]).glob("*.dump*") if not p.name.endswith(".manifest"))
def count(e, table): 
    with e.connect() as c: return c.execute(text(f"select count(*) from {table}")).scalar()

@pg
def test_backup_then_restore_test_proves_the_data_comes_back(source):
    env, e, name = source; r = run("backup.sh", env); assert r.returncode == 0, r.stderr
    st = jfile(env, "status-backup.json"); (dump,) = dumps(env)
    assert st["ok"] and st["tables"] >= 30 and st["encrypted"] is False and st["alembic_version"] != "unknown" and dump.read_bytes()[:5] == b"PGDMP"
    manifest = Path(str(dump) + ".manifest").read_text(); assert "users|6" in manifest and "profiles|40" in manifest and f"alembic_version={st['alembic_version']}" in manifest
    t = run("restore-test.sh", env); assert t.returncode == 0, t.stderr
    rs = jfile(env, "status-restore.json"); assert rs["ok"] and rs["tables_checked"] >= 30 and rs["file"] == dump.name
    with admin_engine().connect() as c: assert c.execute(text("select count(*) from pg_database where datname like 'restore_check_%'")).scalar() == 0   # scratch database cleaned up

@pg
def test_the_restore_test_catches_a_damaged_or_mismatched_backup(source):
    env, e, name = source; run("backup.sh", env); (dump,) = dumps(env)
    manifest = Path(str(dump) + ".manifest"); original = manifest.read_text()
    manifest.write_text(original.replace("profiles|40", "profiles|4000"))                                       # backup claims far more data than it holds
    r = run("restore-test.sh", env); assert r.returncode == 1 and "profiles(backup=4000,restored=40)" in r.stderr and jfile(env, "status-restore.json")["ok"] is False
    manifest.write_text(original.replace("# alembic_version=", "# alembic_version=zzz"))
    r = run("restore-test.sh", env); assert r.returncode == 1 and "schema version mismatch" in r.stderr
    manifest.write_text(original); dump.write_bytes(dump.read_bytes()[: dump.stat().st_size // 2])              # truncated file
    r = run("restore-test.sh", env); assert r.returncode == 1 and "pg_restore failed" in r.stderr
    dump.unlink(); r = run("restore-test.sh", env); assert r.returncode == 1 and "no backup to test" in r.stderr

@pg
def test_encrypted_backups_are_unreadable_without_the_passphrase(source):
    env, e, name = source; env = {**env, "BACKUP_PASSPHRASE": "correct horse battery staple"}
    assert run("backup.sh", env).returncode == 0; (dump,) = dumps(env)
    assert dump.name.endswith(".dump.enc") and dump.read_bytes()[:5] != b"PGDMP" and b"linkedin" not in dump.read_bytes() and jfile(env, "status-backup.json")["encrypted"] is True
    assert run("restore-test.sh", env).returncode == 0
    no_key = {k: v for k, v in env.items() if k != "BACKUP_PASSPHRASE"}; r = run("restore-test.sh", no_key); assert r.returncode == 1 and "BACKUP_PASSPHRASE" in r.stderr
    r = run("restore-test.sh", env, BACKUP_PASSPHRASE="wrong passphrase"); assert r.returncode == 1 and jfile(env, "status-restore.json")["ok"] is False

@pg
def test_manual_restore_goes_to_a_new_database_and_replacing_live_needs_confirmation(source):
    env, e, name = source; run("backup.sh", env); (dump,) = dumps(env)
    r = run("restore.sh", env, str(dump)); assert r.returncode == 0, r.stderr
    restored = create_engine(URL.set(database=f"{name}_restored").render_as_string(hide_password=False)); assert count(restored, "profiles") == 40 and count(restored, "users") == 6; restored.dispose()
    with e.begin() as c: c.execute(text("delete from profiles"))                                                 # disaster
    r = run("restore.sh", env, str(dump), name); assert r.returncode == 2 and "Refusing to overwrite" in r.stderr and count(e, "profiles") == 0
    r = run("restore.sh", env, str(dump), name, RESTORE_CONFIRM="yes"); assert r.returncode == 0, r.stderr
    e.dispose(); assert count(create_engine(URL.set(database=name).render_as_string(hide_password=False)), "profiles") == 40       # recovered

@pg
def test_old_backups_are_pruned_but_the_newest_three_always_survive(source):
    env, e, name = source; d = Path(env["BACKUP_DIR"]); d.mkdir()
    for i in range(6):
        f = d / f"{name}-2026010{i + 1}T020000Z.dump"; f.write_bytes(b"old"); Path(str(f) + ".manifest").write_text("#"); old = 1_700_000_000 + i; os.utime(f, (old, old))
    assert run("backup.sh", env, BACKUP_KEEP_DAYS="14").returncode == 0
    left = [p.name for p in dumps(env)]; assert len(left) == 3 and left[0].endswith("20260105T020000Z.dump") and left[1].endswith("20260106T020000Z.dump")
    assert len(list(d.glob("*.manifest"))) == 3                                                                   # manifests are pruned with their backups

@pg
def test_upload_hook_and_failures_are_reported_honestly(source, tmp_path):
    env, e, name = source; out = tmp_path / "offsite"; out.mkdir()
    assert run("backup.sh", env, BACKUP_UPLOAD_COMMAND=f'cp "$BACKUP_FILE" {out}/').returncode == 0 and jfile(env, "status-backup.json")["upload"] == "ok" and len(list(out.glob("*.dump"))) == 1
    assert run("backup.sh", env, BACKUP_UPLOAD_COMMAND="false").returncode == 0 and jfile(env, "status-backup.json")["upload"] == "failed"      # backup is kept, the failed copy is flagged
    r = run("backup.sh", env, PGPORT="1"); st = jfile(env, "status-backup.json")
    assert r.returncode == 1 and st["ok"] is False and "could not read the database" in st["error"] and not list(Path(env["BACKUP_DIR"]).glob(".*.part"))

@pg
def test_scheduler_pass_backs_up_once_a_day_and_restore_tests_once_on_its_day(source):
    import datetime as dt
    env, e, name = source; env = {**env, "BACKUP_HOUR": "0", "RESTORE_TEST_DAY": dt.datetime.now(dt.timezone.utc).strftime("%w")}
    assert run("loop.sh", env, "--once").returncode == 0; first = [p.name for p in dumps(env)]; rs = (Path(env["BACKUP_DIR"]) / "status-restore.json").read_text()
    assert len(first) == 1 and json.loads(rs)["ok"] is True
    run("loop.sh", env, "--once"); assert [p.name for p in dumps(env)] == first and (Path(env["BACKUP_DIR"]) / "status-restore.json").read_text() == rs   # nothing repeats the same day
    env2 = {**env, "RESTORE_TEST_DAY": str((int(env["RESTORE_TEST_DAY"]) + 1) % 7)}; shutil.rmtree(env["BACKUP_DIR"]); run("loop.sh", env2, "--once")
    assert len(dumps(env2)) == 1 and not (Path(env["BACKUP_DIR"]) / "status-restore.json").exists()               # restore test waits for its weekday
