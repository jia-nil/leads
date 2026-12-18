# Privacy and compliance design

This describes how the software behaves. It is not legal advice: confirm your lawful basis, notices and retention periods with qualified counsel (GDPR in the UK/EU, India's DPDP Act, and local rules where candidates study), and review each search or data provider's terms.

## Principles built in
- **Public, licensed sources only.** No LinkedIn page fetching, no login or CAPTCHA bypass, no automated messaging.
- **No inference.** Nationality is never derived from a name, photo or appearance. It earns points only with explicit evidence (a statement in the result, a self-declaration in a consented import, or a recruiter's verification with a source URL).
- **No fabrication.** Missing data stays empty. Matching distinguishes "contradicted" from "not on record".
- **Provenance.** Every field stores its source URL, source type and confidence; every change is in the profile history.
- **Human decisions.** Scores and matches are decision support. Approving a match never changes a candidate's stage, and nothing contacts anyone.

- **Vendor enrichment** needs a recorded lawful basis, skips opted-out and consent-withdrawn candidates, never infers nationality, and keeps its source on every field it fills.

## Scoring rules and routing
- **Indian-institution evidence.** An institution from `vocab.json` (`indian_institutions`) named in the education history earns a configurable share (default 50%) of the Indian-background points. The explanation names the institution and its source URL. It never sets nationality to "explicit" and never uses names or photos.
- **Routing and tasks.** Auto-routing needs a human-verified profile, no opt-out and no withdrawn consent, and only assigns work to people. Tasks cannot be created for opted-out candidates and are deleted with the profile. Digest emails carry counts, never names or task text.

## Lifecycle controls
| Control | Behaviour |
|---|---|
| Consent | Recorded per candidate with a reference to where it is documented (granted/withdrawn). |
| Contact log | Records contact that happened elsewhere; requires a lawful basis; blocked after opt-out or withdrawn consent. |
| Opt-out | Archives the candidate, removes them from lists, blocks shortlisting and matching, and excludes them from exports. |
| Deletion request | Any recruiter can request; an admin approves (profile and all attached data are deleted and the URL is suppressed so it cannot be re-collected) or rejects with a reason. |
| Suppression list | URLs never collected. Admins can view and remove entries. |
| Retention | `retention_until` on every profile (default 365 days, configurable). A daily sweep deletes expired profiles unless a recruiter extended retention with a documented reason, and purges cached search results after `cache_retention_days`. |
| Exports | Recruiter/admin only, capped at 20,000 rows, logged, and spreadsheet formulas in scraped text are neutralised. Large exports run as background tasks visible only to their creator (and admins); the finished file is deleted after 24 hours. |

## Roles
| | Viewer | Recruiter | Admin |
|---|---|---|---|
| Browse, search, analytics, lists, vacancies, matches | ✓ | ✓ | ✓ |
| Import, verify, notes, tags, lists, vacancies, run matching, review matches, schedules (own), exports, deletion requests, extend retention | | ✓ | ✓ |
| Users, providers and budgets, retention settings and sweep, audit log, suppression list, approve deletions, edit others' schedules | | | ✓ |

## Operational privacy
- Request logs record method, path, status and timing only: never query strings (searches contain names), tokens or bodies.
- Failed sign-ins are audited; five failures per account in 15 minutes lock that account for the window (same for wrong two-factor codes).
- Two-factor authentication (authenticator app, TOTP): secrets are encrypted at rest, a code works only once, recovery codes are stored hashed and work once, and admins can be required to use it. Password resets and two-factor changes sign out every other session.
- Password reset links are emailed, expire after an hour, work once, and are stored only as hashes; the form never reveals whether an address has an account.
- Production refuses to start with a weak `JWT_SECRET`, and the HTTP first-admin endpoint is disabled (use the CLI).
- Credentials live only in the environment.
