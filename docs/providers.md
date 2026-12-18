# Search providers and enrichment sources

Discovery uses **licensed search APIs only**; the platform never requests linkedin.com pages and never scrapes search-result pages. A result gives a URL, a title and a snippet, which usually yields a name, headline and sometimes a university or location. Anything richer (work history, skills) needs an enrichment source below.

| Provider | Status | Environment | Notes |
|---|---|---|---|
| `mock` | ready | none | Deterministic sample data for development and tests. |
| `serpapi` | ready | `SERPAPI_API_KEY` | Google results via SerpAPI's JSON API; pagination supported (`PAGES_PER_QUERY`). Retries on 429/5xx; auth or quota errors stop immediately. |
| `google_cse` | ready | `GOOGLE_CSE_API_KEY`, `GOOGLE_CSE_CX` | Google Programmable Search JSON API. The search engine must be configured to include linkedin.com results; check Google's current terms and quotas. |
| `brave` | **not implemented** | `BRAVE_API_KEY` | Registered placeholder; selecting it is refused. |
| `linkedin_session` | ready (opt-in) | `LINKEDIN_COOKIES` | Authenticated LinkedIn People search with your own session cookies. **Not a licensed API**: violates LinkedIn's User Agreement; throttling (HTTP 999), checkpoints and account restriction are likely. Built-in protections: serialized + jittered pacing (`LINKEDIN_MIN_INTERVAL_SECONDS`), hard stop after `LINKEDIN_MAX_THROTTLE_STRIKES` consecutive throttles, session health check before every page. Use a dedicated account, a low `LINKEDIN_SESSION_MONTHLY_LIMIT`, and validate with `python -m app.cli check-session`. Graduation years are not exposed in search cards; use PDL enrichment or manual verification. |

**LinkedIn safety stops.** A hard stop (`LINKEDIN_MAX_THROTTLE_STRIKES` consecutive 429/999, a checkpoint/CAPTCHA page even on HTTP 200, or a rejected session) ends the run at once and leaves the remaining queries due (they are not marked failed). It also blocks the provider, pauses every schedule that uses it, and notifies all admins immediately (in the app and by email). Nothing runs on it again until an admin resumes: **Resume** on a paused schedule (admins only for safety stops) or `POST /api/providers/linkedin_session/resume`. Editing a halted schedule never clears the stop.
**Daily cap and weekly pattern.** `LINKEDIN_SESSION_DAILY_LIMIT` (default 40) caps live requests per UTC day; reaching it stops the run quietly and it continues the next day. `LINKEDIN_SESSION_DAYS_PER_WEEK` (default 5) limits the weekdays on which schedules may touch the session (5 = Monday-Friday, 3 = Mon/Wed/Fri); a schedule that is due on a day off simply runs on the next allowed day.
**Secondary provider.** A schedule can run on SerpAPI or Google CSE instead of the active provider (`provider` on `POST /api/schedules`; the key must be configured). It draws from the same query queue, so a weekly SerpAPI schedule re-runs queries that LinkedIn already completed while the LinkedIn session is used on fewer days.

The SerpAPI and Google adapters are tested against simulated HTTP responses, not live accounts. Try your own key with a small `*_MONTHLY_LIMIT` first.

**Cost controls.** Every call passes through the cache (`CACHE_TTL_DAYS`) and a monthly budget (`<PROVIDER>_MONTHLY_LIMIT`, editable by admins). At the limit, paid calls stop while cached queries are still served; admins are notified at 80% and 100%. Usage and spend appear in Analytics. Scheduled runs shorten the cache lifetime to 90% of their interval so reruns fetch fresh results.

**Switching providers.** Put the key in the environment, then choose the provider under Administration → Providers. The app refuses to activate a provider whose key is missing.

## Adding a search provider
Implement `async search(query: str, page: int = 1) -> list[SearchHit]` (see `app/providers.py`), raise `ProviderError(msg, retryable=...)` for failures, add an entry to `PROVIDERS` with its environment variable names, and return it from `make_provider`. Caching, budgets, retries, usage records and the admin screen then work automatically.

## Enrichment
1. **Consented import** (ready). Candidates who submitted details to you, or data from a source you are licensed to use: Discover Candidates → CSV import, or `POST /api/enrichment/import`. A **consent reference** (form ID, agreement) is required and stored as the source of every imported field. Columns: `linkedin_url` (required), `name, headline, summary, university, previous_university, degree, field_of_study, country, graduation_year, location, current_job_title, work_experience, education_status, self_declared_indian`. For experience length used in matching, supply `work_experience` as JSON like `[{"years": 2}]`.
2. **Licensed data vendor: People Data Labs** (ready; needs your own account). Set `PDL_API_KEY`, then use **Enrich from data vendor** in a candidate's panel, or **Enrich selected** on All Profiles (batches over `ENRICH_INLINE_MAX` run as background tasks).
   - **What it fills** (only what the vendor returns): current job title, location, summary, skills, latest education (university, degree, field, graduation year, study country from the *school*, student/alumni status), previous university, and work experience with start and end dates. Overlapping jobs count each month once when matching.
   - **What it never does:** set nationality or Indian background (a previous Indian university is shown to help a recruiter verify, nothing more), replace a name you already have, or overwrite something a person told you or a recruiter verified (trust order: snippet < vendor < consented import < manual verification).
   - **Guard rails:** a lawful basis must be entered for every run and is stored with the source; opted-out candidates and those who withdrew consent are never looked up; profiles enriched in the last 30 days are skipped unless forced; a monthly match limit stops the run; a miss ("no confident match") is not billed; an invalid key or empty account stops the whole run with a clear message.
   - **Try it safely:** `python -m app.cli check-enrichment https://www.linkedin.com/in/someone` asks the vendor about one profile (a match uses one credit) and prints what it would fill in without saving anything.
   - **Before you rely on it:** the adapter follows the vendor's documented v5 person-enrichment API and was tested against a local simulator of it, not a live account. Confirm that your licence covers recruitment use, and give candidates the notice that GDPR Article 14 or the DPDP Act requires.
   - **Another vendor:** implement `async enrich(profile_url, existing) -> PdlResult`-style results in a module like `app/enrichment_pdl.py` (return fields tagged with `source_type="licensed_vendor"`) and add it to `get_enricher()`.

## Scoring rules (explainable, admin-editable)
`PUT /api/scoring/config` accepts a `rules` object next to the weights; every rule appears in the score breakdown with the reason it fired. Rule points are added on top of the weighted criteria and the total is capped at 100 (a `cap` row shows any reduction).

| Rule | Default | What it does |
|---|---|---|
| `grad_window` | on, 2 semesters, +5 | Graduation year within the next N semesters (6 months each, counted from today). |
| `indian_undergrad` | on, credit 0.5 | Share of the Indian-background weight for an `indian_institutions` entry in the previous university. Skipped when nationality is already explicit. |
| `program_match` | on, +5 | The degree is one of the specific programmes in `vocab.json` (everything except generic MS, MSc, MBA, BTech, Bachelor's, PhD). |
| `intent` | on, +3, keywords | Headline or summary contains a keyword such as "open to work". |
