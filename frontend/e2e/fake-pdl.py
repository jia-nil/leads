"""Local stand-in for the data vendor's person-enrichment API, used by the browser tests (port 8026)."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PERSON = {"full_name": "priya nair", "job_title": "data analyst", "job_company_name": "acme", "location_name": "toronto, ontario, canada", "skills": ["python", "sql", "tableau"],
          "education": [{"school": {"name": "university of toronto", "location": {"country": "canada"}}, "degrees": ["masters"], "majors": ["computer science"], "start_date": "2025-09", "end_date": "2027-06"}],
          "experience": [{"company": {"name": "acme"}, "title": {"name": "data analyst"}, "start_date": "2023-07", "end_date": None}]}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        slug = parse_qs(urlparse(self.path).query).get("profile", [""])[0].rstrip("/").rsplit("/", 1)[-1]
        ok = self.headers.get("X-Api-Key") == "e2e-key" and slug.startswith("enrich-")
        code, body = (200, {"status": 200, "likelihood": 8, "data": PERSON}) if ok else (404, {"status": 404})
        data = json.dumps(body).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

print("fake vendor ready", flush=True)
ThreadingHTTPServer(("127.0.0.1", 8026), H).serve_forever()
