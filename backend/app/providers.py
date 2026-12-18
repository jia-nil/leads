import os
from dataclasses import dataclass
from typing import Protocol
import httpx

@dataclass
class SearchHit:
    url: str
    title: str
    snippet: str

class ProviderError(Exception):
    """hard_stop: the whole crawl must stop now and untouched queries stay due (throttle strikes, checkpoint, daily cap).
    alert: a person must look (admins are notified and schedules using the provider pause until an admin resumes)."""
    def __init__(self, msg, retryable=True, hard_stop=False, alert=False):
        super().__init__(msg); self.retryable, self.hard_stop, self.alert = retryable, hard_stop, alert

class SearchProvider(Protocol):
    name: str
    async def search(self, query: str, page: int = 1) -> list[SearchHit]: ...

class GoogleCSEProvider:
    """Google Programmable Search JSON API (licensed). Add other providers by implementing .search()."""
    name = "google_cse"
    def __init__(self, key: str, cx: str): self.key, self.cx = key, cx
    async def search(self, query, page=1):
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get("https://www.googleapis.com/customsearch/v1",
                            params={"key": self.key, "cx": self.cx, "q": query, "start": (page - 1) * 10 + 1, "num": 10})
        if r.status_code == 429 or r.status_code >= 500: raise ProviderError(f"HTTP {r.status_code}")
        if r.status_code >= 400: raise ProviderError(f"HTTP {r.status_code}: {r.text[:200]}", retryable=False)
        return [SearchHit(i["link"], i.get("title", ""), i.get("snippet", "")) for i in r.json().get("items", [])]

class SerpApiProvider:
    """SerpAPI (licensed). Uses the documented JSON endpoint; never scrapes result pages."""
    name = "serpapi"
    def __init__(self, key: str, transport=None): self.key, self.transport = key, transport
    async def search(self, query, page=1):
        async with httpx.AsyncClient(timeout=30, transport=self.transport) as c:
            r = await c.get("https://serpapi.com/search.json", params={"engine": "google", "q": query, "api_key": self.key, "num": 10, "start": (page - 1) * 10})
        if r.status_code == 429 or r.status_code >= 500: raise ProviderError(f"HTTP {r.status_code}")
        if r.status_code >= 400: raise ProviderError(f"HTTP {r.status_code}", retryable=False)
        j = r.json()
        if j.get("error") and "hasn't returned any results" not in j["error"]: raise ProviderError(str(j["error"])[:200], retryable=False)
        return [SearchHit(i["link"], i.get("title", ""), i.get("snippet", "")) for i in j.get("organic_results", []) if i.get("link")]

class _NotImplementedProvider:
    """Placeholder for adapters planned later (Brave Search, etc.). Implement .search() to enable."""
    def __init__(self, name): self.name = name
    async def search(self, query, page=1): raise ProviderError(f"{self.name} adapter is not implemented yet", retryable=False)

class MockProvider:
    """Deterministic sample data for tests/demo. Contains duplicates in different URL forms on purpose."""
    name = "mock"
    DATA = [
        SearchHit("https://www.linkedin.com/in/aarav-shah-1a2b3c", "Aarav Shah - MS Computer Science Student - University of Toronto | LinkedIn",
                  "Indian student pursuing Master's in Computer Science at University of Toronto, Canada. Class of 2026. IIT Bombay alum."),
        SearchHit("https://in.linkedin.com/in/Aarav-Shah-1A2B3C/?trk=public_profile", "Aarav Shah - MS Computer Science Student - University of Toronto | LinkedIn",
                  "Indian student pursuing Master's in Computer Science at University of Toronto, Canada. Class of 2026. IIT Bombay alum."),
        SearchHit("https://uk.linkedin.com/in/meera-iyer-77", "Meera Iyer - MSc Data Science Student - University of Manchester | LinkedIn",
                  "Student at University of Manchester, United Kingdom. BTech, VIT. Graduating 2027."),
        SearchHit("https://www.linkedin.com/in/jane-doe-5", "Jane Doe - Software Engineer | LinkedIn", "Berlin, Germany. Software engineer."),
        SearchHit("https://example.com/not-linkedin", "Nope", "ignored"),
    ]
    async def search(self, query, page=1): return self.DATA if page == 1 else []


import asyncio, html, json, random, re, time

class LinkedInSessionProvider:
    """Searches LinkedIn People via YOUR OWN logged-in browser session (LINKEDIN_COOKIES).

    NOT a licensed API. This violates LinkedIn's User Agreement; LinkedIn answers automation
    with HTTP 999 throttling, security checkpoints (CAPTCHA) and account restriction.
    Production rules baked in here:
      * one request at a time, with jittered human-like pacing (LINKEDIN_MIN_INTERVAL_SECONDS)
      * three consecutive throttles => hard stop (non-retryable) so a crawl never escalates
        a soft throttle into an account ban
      * session health is verified before every page: any login redirect, checkpoint page,
        or 401/403 raises an immediate, explicit error instead of burning retries
    Use a dedicated secondary account and keep the monthly budget low."""

    name = "linkedin_session"
    BASE = "https://www.linkedin.com/search/results/people/"
    FEED = "https://www.linkedin.com/feed/"
    UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

    # LinkedIn geoUrn ids for the common study-abroad destinations (extend freely; the id
    # appears in the URL when you apply the Location filter on linkedin.com/search).
    GEO = {"united states": "101165590", "usa": "101165590", "us": "101165590",
           "canada": "101174742", "india": "102713980",
           "germany": "101282230", "australia": "101452733",
           "netherlands": "102890719", "singapore": "102454443",
           "france": "105015875", "ireland": "104738515"}

    # markers that mean "not a search-results page" even with HTTP 200
    _AUTHWALL = ("authwall", "Sign in to view", "security verification",
                 "quick security check", "captcha", "/checkpoint/")

    def __init__(self, cookies: str, transport=None, min_interval=None, max_throttle_strikes=3):
        self.cookie_header, self.transport = cookies.strip(), transport
        self.min_interval = float(min_interval if min_interval is not None
                                  else os.environ.get("LINKEDIN_MIN_INTERVAL_SECONDS", 15))
        self.max_throttle_strikes = int(os.environ.get("LINKEDIN_MAX_THROTTLE_STRIKES", max_throttle_strikes))
        self._lock = asyncio.Lock()
        self._next, self._strikes = 0.0, 0

    # ---------- query translation ----------
    @staticmethod
    def _phrases(query: str) -> list[str]:
        """Quoted phrases in order; unquoted tail words appended. 'site:' tokens dropped."""
        quoted = re.findall(r'"([^"]+)"', query)
        rest = re.sub(r'"[^"]+"', " ", query)
        words = [w for w in rest.split() if not w.lower().startswith("site:")]
        return quoted + [" ".join(words)] if words else quoted

    def _params(self, query: str, page: int) -> dict:
        phrases, geo = self._phrases(query), None
        kw = []
        for ph in phrases:
            key = ph.strip().lower()
            # "India/Indian" always means the student's origin -> keep as keyword;
            # any other known country is the study destination -> geo filter
            if key in ("india", "indian"):
                kw.append(ph)
            elif key in self.GEO and geo is None:
                geo = self.GEO[key]
            else:
                kw.append(ph)
        params = {"keywords": " ".join(kw), "page": page, "origin": "SWITCH_SEARCH_VERTICAL"}
        if geo: params["geoUrn"] = f"urn:li:fs_geo:{geo}"
        return params

    # ---------- HTTP ----------
    def _headers(self) -> dict:
        return {"User-Agent": self.UA, "Cookie": self.cookie_header,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
                "Upgrade-Insecure-Requests": "1",
                "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none"}

    async def healthy(self) -> bool:
        """True if the session cookie currently yields a logged-in page."""
        try:
            async with httpx.AsyncClient(timeout=20, transport=self.transport,
                                         follow_redirects=False) as c:
                r = await c.get(self.FEED, headers=self._headers())
            if r.status_code != 200: return False
            body = r.text[:40000].lower()
            return (not any(m in body for m in self._AUTHWALL)
                    and ('"isloggedin":true' in body or "feed-identity" in body or "sign out" in body))
        except Exception:
            return False

    async def _get(self, url: str, params: dict) -> httpx.Response:
        # serialized + paced: LinkedIn sessions must never fire concurrent requests
        async with self._lock:
            d = self._next - time.monotonic()
            if d > 0: await asyncio.sleep(d)
            self._next = time.monotonic() + self.min_interval * random.uniform(0.75, 1.5)
            async with httpx.AsyncClient(timeout=30, transport=self.transport,
                                         follow_redirects=False) as c:
                return await c.get(url, params=params, headers=self._headers())

    @staticmethod
    def _authwall_error(r: httpx.Response) -> ProviderError | None:
        if r.status_code in (301, 302, 303, 307, 308, 401, 403):
            return ProviderError("LinkedIn rejected the session (login redirect / 401/403). "
                                 "Cookies expired or account restricted - refresh LINKEDIN_COOKIES.", retryable=False, hard_stop=True, alert=True)
        if r.status_code == 200 and any(m in r.text[:30000].lower() for m in LinkedInSessionProvider._AUTHWALL):
            return ProviderError("LinkedIn served a checkpoint/CAPTCHA page. Log in via browser "
                                 "once to clear it, then refresh LINKEDIN_COOKIES.", retryable=False, hard_stop=True, alert=True)
        return None

    async def search(self, query, page=1):
        r = await self._get(self.BASE, self._params(query, page))
        if err := self._authwall_error(r): raise err
        if r.status_code in (429, 999):
            self._strikes += 1
            if self._strikes >= self.max_throttle_strikes:
                raise ProviderError(f"LinkedIn throttled {self._strikes}x in a row (HTTP {r.status_code}). "
                                    "Hard stop: continuing would risk the account.", retryable=False, hard_stop=True, alert=True)
            raise ProviderError(f"LinkedIn throttled (HTTP {r.status_code}); backing off "
                                f"({self._strikes}/{self.max_throttle_strikes}).", retryable=True)
        if r.status_code >= 500: raise ProviderError(f"HTTP {r.status_code}")
        if r.status_code != 200: raise ProviderError(f"HTTP {r.status_code}", retryable=False)
        self._strikes = 0
        return self._parse(r.text)

    # ---------- result parsing (two strategies, newest first) ----------
    _JSONLD = re.compile(r"<script[^>]*type=[\'\"]application/ld\+json[\'\"][^>]*>(.*?)</script>", re.S)
    _PUB = re.compile(r'"publicIdentifier":"([^"]+)"')
    _F = staticmethod(lambda k: re.compile(r'"%s":"((?:[^"\\]|\\.)*)"' % k))

    def _parse(self, text: str) -> list[SearchHit]:
        # pages embed JSON with &quot; or \" escapes depending on nesting depth
        text = html.unescape(text).replace('\\"', '"')
        hits, seen = [], set()

        def add(slug: str, name: str, headline: str, loc: str):
            slug = slug.strip().strip("/")
            if not slug or slug in seen or slug.startswith(("urn:", "ACo", "anon")): return
            seen.add(slug)
            title = f"{name} - {headline} | LinkedIn".strip(" -|")
            snippet = f"{headline}. Location: {loc}".strip(". ") if loc else headline
            hits.append(SearchHit(f"https://www.linkedin.com/in/{slug}", title, snippet))

        # strategy 1: JSON-LD person blocks (SEO prerender)
        for block in self._JSONLD.findall(text):
            try: d = json.loads(html.unescape(block))
            except ValueError: continue
            for it in (d if isinstance(d, list) else [d]):
                if not isinstance(it, dict) or it.get("@type") != "Person": continue
                m = re.search(r"linkedin\.com/in/([^/?\"]+)", it.get("url", ""))
                if m: add(m.group(1), (it.get("name") or "").strip(),
                          it.get("jobTitle") or it.get("description") or "", "")

        # strategy 2: embedded result JSON next to each publicIdentifier
        for m in self._PUB.finditer(text):
            slug = m.group(1)
            if slug in seen: continue
            win = html.unescape(text[max(0, m.start() - 2000):m.start() + 4000])
            g = lambda k: (self._F(k).search(win) or [None, ""])[1].replace('\\"', '"').replace("\\\\", "\\")
            add(slug, f"{g('firstName')} {g('lastName')}".strip(), g("headline"),
                g("secondarySubtitle") or g("primarySubtitle"))
        return hits

PROVIDERS = {"mock": {"implemented": True, "env": []}, "serpapi": {"implemented": True, "env": ["SERPAPI_API_KEY"]},
             "google_cse": {"implemented": True, "env": ["GOOGLE_CSE_API_KEY", "GOOGLE_CSE_CX"]}, "brave": {"implemented": False, "env": ["BRAVE_API_KEY"]},
             "linkedin_session": {"implemented": True, "env": ["LINKEDIN_COOKIES"]}}

def credentials_present(name: str) -> bool:
    return all(os.environ.get(k) for k in PROVIDERS[name]["env"])

def make_provider(kind: str) -> SearchProvider:
    if kind == "serpapi": return SerpApiProvider(os.environ["SERPAPI_API_KEY"])
    if kind == "google_cse": return GoogleCSEProvider(os.environ["GOOGLE_CSE_API_KEY"], os.environ["GOOGLE_CSE_CX"])
    if kind == "brave": return _NotImplementedProvider("brave")
    if kind == "linkedin_session": return LinkedInSessionProvider(os.environ["LINKEDIN_COOKIES"])
    return MockProvider()

def get_provider() -> SearchProvider:
    return make_provider(os.environ.get("SEARCH_PROVIDER", "mock"))
