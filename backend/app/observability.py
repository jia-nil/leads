"""Structured JSON logs, request IDs, health checks and optional Sentry. Request logs record the path only, never query strings or tokens (searches contain people's names)."""
import json, logging, os, time, uuid
from fastapi.responses import JSONResponse

log = logging.getLogger("app.request")

class JsonFormatter(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        d = {"ts": self.formatTime(r, "%Y-%m-%dT%H:%M:%S"), "level": r.levelname, "logger": r.name, "msg": r.getMessage(), **getattr(r, "fields", {})}
        if r.exc_info: d["exc"] = self.formatException(r.exc_info)
        return json.dumps(d, default=str)

def setup_logging():
    h = logging.StreamHandler()
    if os.environ.get("LOG_FORMAT", "json") == "json": h.setFormatter(JsonFormatter())
    root = logging.getLogger(); root.handlers[:] = [h]; root.setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
    for noisy in ("httpx", "httpcore"): logging.getLogger(noisy).setLevel(logging.WARNING)   # httpx logs full request URLs, which carry provider API keys and the names being searched
    dsn = os.environ.get("SENTRY_DSN")
    if dsn:
        try:
            import sentry_sdk; sentry_sdk.init(dsn=dsn, send_default_pii=False, traces_sample_rate=0.0)
        except ImportError: logging.getLogger("app").warning("SENTRY_DSN is set but sentry-sdk is not installed")

def install(app, session_factory):
    from sqlalchemy import text

    @app.middleware("http")
    async def request_log(request, call_next):
        rid, t = request.headers.get("x-request-id") or uuid.uuid4().hex[:12], time.perf_counter()
        try:
            resp = await call_next(request)
        except Exception:
            log.exception("unhandled error", extra={"fields": {"request_id": rid, "method": request.method, "path": request.url.path}})
            return JSONResponse({"detail": "Internal server error", "request_id": rid}, status_code=500, headers={"X-Request-ID": rid})
        resp.headers["X-Request-ID"] = rid
        log.info("request", extra={"fields": {"request_id": rid, "method": request.method, "path": request.url.path, "status": resp.status_code, "ms": round((time.perf_counter() - t) * 1000)}})
        return resp

    @app.get("/api/health")
    def health(): return {"status": "ok"}                       # liveness: the process is up

    @app.get("/api/ready")
    def ready():                                                 # readiness: the database answers
        try:
            with session_factory() as s: s.execute(text("select 1"))
            return {"status": "ready"}
        except Exception:
            return JSONResponse({"status": "database unavailable"}, status_code=503)
