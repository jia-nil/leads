# Architecture

```
Browser ─► nginx (static React app, /api proxy, security headers)
              └─► FastAPI (JWT auth, roles, audit) ─► PostgreSQL (36 tables, Alembic)
                         │                              ▲
                         └──► Redis ◄── ARQ worker ─────┘   scheduler tick (every minute), retention sweep (daily)
                                         │
                                         └─► search provider (SerpAPI / Google CSE / mock), via cache + budget guard
```

## Backend modules (`backend/app`)
| Area | Modules |
|---|---|
| Discovery | `queries.py` (query generator) → `providers.py` (adapters) → `cache.py` (cache, monthly budget, usage records) → `pipeline.py` (async crawl, retries, pagination, resumable jobs, reconciled counts) |
| Extraction & enrichment | `parser.py`, `extraction.py` (text → provenance-tagged fields), `enrichment.py` (consented imports), `enrichment_pdl.py` + `enrich_service.py` (licensed vendor, guard rails), `profiles.py` (merge by source trust: snippet < consented import < manual verification) |
| Scoring & matching | `scoring.py` (configurable, explainable), `matching.py` (vacancy fit with `met / partial / not_met / not_evidenced`) |
| CRM & search | `routes_crm.py` (notes, tags, assignment, consent, contact log, opt-out, lists), `search.py` + `routes_search.py` (filters, saved searches, history, bulk actions, scoring config) |
| Jobs & exports | `routes_jobs.py` (vacancies, matching, human review), `exports.py` (CSV/XLSX, formula-safe, history) |
| Background tasks | `jobs.py` (job table, atomic claim, ARQ or in-process execution, stale-job recovery), `routes_background.py` (status, download) |
| Automation | `schedules.py` (recurring discovery, atomic claim, notifications), `worker.py` (ARQ), `notify.py` |
| Admin & compliance | `auth.py`, `routes_admin.py`, `compliance.py` (deletion, retention sweep), `settings_store.py`, `cli.py` |
| Platform | `observability.py` (JSON logs, request IDs, health), `security.py`, `db.py`, `models.py` |

## Data model (36 tables)
- **Identity & governance:** users, audit_logs, app_settings, notifications, suppression_list, deletion_requests, consent_records, contact_records, export_history.
- **Reference & discovery:** countries, universities, search_queries, search_cache, crawl_jobs, crawl_job_results, api_usage_records, discovery_schedules.
- **Candidates:** profiles, profile_sources, profile_history, verification_records, profile_tags, recruiter_notes.
- **Scoring & search:** scoring_configs, saved_searches, search_history.
- **Recruitment:** candidate_lists, candidate_list_members, vacancies, candidate_job_matches.

Every profile field has a source (`profiles.field_sources`), and every change is in `profile_history`.

## Key flows
- **Discovery:** generate queries → check cache and budget → call provider (rate-limited, retried with backoff) → normalise URLs → drop suppressed/non-profile hits → extract fields from the snippet → merge by source trust → score → record per-query counts. `discovered = rejected + duplicates + new + updated` always holds.
- **Scheduled discovery:** the worker ticks each minute → due schedules are claimed with an atomic 2-hour lock → untried queries first, then stale ones → results, notifications and the next run time are recorded; a crashed run's lock expires.
- **Matching:** column-only reads, bulk writes; review decisions survive re-matching; nothing moves a candidate's pipeline stage.
