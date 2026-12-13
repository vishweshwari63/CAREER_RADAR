# CareerRadar Technical Implementation Audit

**Audit Date:** 2026-12-12  
**Project Root:** `C:\Users\vishw\CareerRadar`  
**Audit Scope:** Full read-only technical inspection of backend, frontend, PostgreSQL database state, background scheduler, matching engine, Gmail integration, and cloud/Render deployment readiness prior to 24/7 autonomous agent integration.

---

## 1. PROJECT STRUCTURE

CareerRadar is a monolithic workspace containing a Python FastAPI backend (`backend/`), a React + TypeScript + Vite frontend (`frontend/`), standalone CLI/migration scripts at the repository root and `scripts/`, a `mcp_server/` directory, JSON caches/artifacts under `data/`, OAuth secrets/tokens (`secrets/`, `data/gmail_oauth_token.json`), and unit/integration tests (`tests/`).

### Key Directories & Files

| Path | Role & Status |
|---|---|
| `backend/app/main.py` | FastAPI application entrypoint, CORS middleware, lifespan APScheduler registration, `/health`, `/locations`, `/api/monitor/scheduler`. |
| `backend/app/core/database.py`, `core/config.py` | SQLAlchemy engine (`pool_pre_ping=True`), `SessionLocal`, `Base`, `get_db`, `.env` DB URL resolution. |
| `backend/app/models/models.py` | Consolidated SQLAlchemy ORM models (`Company`, `Job`, `JobSource`, `JobSkill`, `ScanHistory`, `JobApplication`, `LinkedInOpportunity`, `CompanySource`, `VerificationHistory`, `NotificationOutbox`). |
| `backend/app/models/company.py`, `job.py`, `scan_history.py` | Legacy 0-byte empty placeholder files (unused). |
| `backend/app/routers/` | Active FastAPI routers: `jobs.py`, `companies.py`, `dashboard.py`, `activity.py`, `sources.py`, `discovery.py`, `applications.py`, `linkedin_opportunities.py`, `profile.py`, `verification.py`, `collection_notifications.py`. |
| `backend/app/services/ats_persistence.py` | ATS normalization, company resolution, deduplication, verification, `Job`/`JobSource`/`JobSkill` persistence, and `NotificationOutbox` queuing. |
| `backend/app/services/notification_service.py` | Outbound Gmail MIME construction, `NotificationOutbox` lifecycle (`PENDING` / `SENT` / `FAILED`), exponential-backoff retries, and configuration summary. |
| `backend/app/services/company_service.py`, `job_service.py` | 0-byte empty placeholder files (unused). |
| `backend/app/verification/` | Modular pipeline: `source_classifier.py`, `url_resolver.py`, `status_evaluator.py`, `data_validator.py`, `duplicate_detector.py`, `confidence.py`, `service.py`. |
| `backend/app/scraper/` | Adapters (`greenhouse_adapter.py`, `lever_adapter.py`, `workday_adapter.py`), engines (`ats_collection_engine.py`, `job_board_collection_engine.py`, `company_monitor.py`), discovery/extraction (`career_finder.py`, `ats_detector.py`, `spa_renderer.py`, `job_content_extractor.py`, `job_page_verifier.py`). |
| `backend/app/discovery/` | Registry discovery (`company_discovery.py`, `google_places.py`), review (`job_review_pipeline.py`), shortlisting (`fresher_shortlist_pipeline.py`), coverage (`verified_coverage_audit.py`). |
| `backend/app/matching/` | Candidate profile (`profile.py`), universal classification (`job_classifier.py`), normalization (`job_normalizer.py`), CLI batch tools (`eligibility_classifier.py`, `candidate_matcher.py`); `matching_engine.py` is a 0-byte empty file. |
| `backend/app/linkedin_intel/` | Authorized Gmail alert collector (`collector.py`), field extractor (`extractor.py`), classifier (`classifier.py`), validator (`validator.py`), pipeline (`pipeline.py`). |
| `backend/app/scheduler/scanner.py` | 0-byte empty placeholder file (unused). |
| `frontend/src/` | React 19 + TypeScript UI (`App.tsx`, explorers, reusable `components/`, `services/api.ts`, `types.ts`, `styles/redesign.css`, `index.css`). |
| `scripts/` & Root Scripts | `migrate_*.py` scripts, `import_*.py` CLI importers, `scripts/audit_linkedin_backfill.py`, `scripts/validate_linkedin_backfill.py`. |
| `tests/` | `13` `unittest` test files (`78` passing tests as of this audit). |
| `mcp_server/` | Local MCP tooling package (`server.py`, `tools/*`), outside main FastAPI runtime. |

---

## 2. DATABASE AUDIT

- **Database Engine & ORM:** PostgreSQL (running PostgreSQL 17 locally via `pg_dump` binary availability) connected through SQLAlchemy `2.1.9` + `psycopg[binary]==3.3.9`.
- **Connection Architecture:** Configured in `backend/app/core/database.py`:
  - Supports `DATABASE_URL` (normalizing `postgres://` and `postgresql://` to `postgresql+psycopg://`) or falls back to `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_NAME`.
  - Uses synchronous `create_engine(..., pool_pre_ping=True)` and `SessionLocal` (`autoflush=False`, `autocommit=False`). No explicit SSL mode configuration helper exists beyond embedding query params in `DATABASE_URL`.
- **Migration Architecture:** No Alembic configuration exists (`alembic.ini` / `alembic/` absent). Schema updates rely on idempotent Python SQL scripts (`migrate_*.py`).

### Live Schema, Relationships & Observed Row Counts (Read-Only Query)

| Table | Present in PostgreSQL | Observed Row Count | Key Relationships & Role |
|---|---|---|---|
| `companies` | Yes | `765` | Parent of `jobs` (`1:N`), `company_sources` (`1:N`). Stores website, `career_url`, `ats_platform`, `verification_status`, `last_scanned_at`, `next_scan_at`, `last_scan_status`. |
| `jobs` | Yes | `249` | FK `company_id -> companies.id` (`NOT NULL`). Stores role metadata, experience bounds, industry, eligibility, publication/review status, URLs, flags. |
| `job_sources` | Yes | `263` | FK `job_id -> jobs.record_id` (`CASCADE`). `UniqueConstraint(job_id, source_url)`. |
| `job_skills` | Yes | `1,290` | FK `job_id -> jobs.record_id` (`CASCADE`). `UniqueConstraint(job_id, skill_name)`. |
| `scan_history` | Yes | `19` | Tracks background scan runs (`scan_type`, `status`, `records_discovered`, `records_saved`, `records_failed`, timestamps). |
| `job_applications` | Yes | `1` | User application tracker (`application_key` unique, nullable FKs to `jobs.record_id` and `companies.id`, `status`: `SAVED`/`APPLIED`/`INTERVIEW`/`OFFER`/`REJECTED`/`WITHDRAWN`). |
| `linkedin_opportunities` | Yes | `192` | Gmail/LinkedIn post opportunities (`opportunity_uid` unique, nullable FKs to `companies.id` and `jobs.record_id`, user tracker status). |
| `verification_history` | Yes | `2` | Audit log for URL/status verification checks (`target_type`, `target_id`, confidence score & evidence, retry count). |
| `notification_outbox` | Yes | `0` | Outbound Gmail queue (`job_record_id -> jobs.record_id` `CASCADE`), `UniqueConstraint(job_record_id, recipient_email, notification_type)`. |
| `company_sources` | **No (Unmigrated)** | N/A | Defined in `models.py` and `migrate_company_sources.py`, but relation does not exist in live PostgreSQL; callers handle `UndefinedTable` with fallback catches. |
| **Candidate Profile** | **Not a DB Table** | File (`1` JSON) | Stored locally in `data/candidate_profile.json` via `backend/app/matching/profile.py` (ephemeral risk in cloud environments). |

---

## 3. JOB DISCOVERY AUDIT

### Registered Sources & Adapter Status

1. **Company Registry Direct Career Monitoring (`companies` table — `765` rows):**
   - `CAREER_PAGE_FOUND`: `340`, `MANUAL_REVIEW`: `181`, `NO_CAREER_PAGE_FOUND`: `118`, `NEEDS_RESEARCH`: `64`, `WEBSITE_UNAVAILABLE`: `62`.
   - Company ATS breakdown: `Greenhouse` (`2`), `Workday` (`4`), `Ashby` (`1`), `Workable` (`1`), `Keka` (`3`), `Darwinbox` (`3`), `SAP SuccessFactors` (`3`), unspecified/custom (`748`).
2. **Supported ATS Collection Adapters (`ATSCollectionEngine` — implemented):**
   - **Greenhouse** (`GreenhouseAdapter`): Public JSON boards API (`boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true`). **Implemented and verified with mocked HTTP.**
   - **Lever** (`LeverAdapter`): Public postings API (`api.lever.co/v0/postings/{site}?mode=json`). **Implemented and verified with mocked HTTP.**
   - **Workday** (`WorkdayAdapter`): CXS JSON endpoint (`/wday/cxs/{tenant}/{site}/jobs`) with bounded `429`/`503` retry-after handling and `1.5s` pacing. **Implemented and verified with mocked HTTP; historical run against Temenos returned HTTP 429 (`data/ats_collection_report.json` on `2026-12-02`, `0` jobs collected).**
   - *Board Resolution Gap:* Registered Workday/Greenhouse companies in DB often store marketing career pages (e.g. `https://www.temenos.com/about-us/careers/`, `https://zoomrx.com/careers`) rather than direct ATS API host URLs; runtime resolution depends on `discover_embedded_ats_board_url` succeeding over public HTML without WAF blocks. Live DB has `0` `ATS_JOB_COLLECTION` runs in `scan_history` yet.
3. **Other ATS Platforms (`Ashby`, `Workable`, `Keka`, `Darwinbox`, `SAP SuccessFactors`, `Zoho Recruit`, `SmartRecruiters`, `Recruitee`, etc.):**
   - URL detection exists (`ats_detector.py`), **no API collection adapters exist**.
4. **Job Boards (`data/source_registry.json` & `JobBoardCollectionEngine`):**
   - `SimplyHired`, `Cutshort`, `Internshala`, `Glassdoor`, `Wellfound`, `LinkedIn`, `Naukri`, `Indeed`: all `8` have `status: "NOT_CONNECTED"` in `source_registry.json` and `self.adapters = {}` (`0` ready sources in `data/job_board_collection_report.json`). Correctly blocked/unconnected to avoid unauthorized scraping.

### Workflow Characteristics

- **Collection Frequency:** Configured intervals: Company Monitoring `6h`, ATS Job Collection `3h`, Company Discovery `168h` (disabled by default via `DISCOVERY_ENABLED=false`).
- **Extraction & Normalization:** `ats_persistence.py` passes collected ATS jobs through `classify_job_universal` (`job_classifier.py`), `extract_qualifications`, `extract_graduation_years`, `resolve_application_url`, `evaluate_verification_status`, and `validate_job_metadata` before creating `CR-NNNNN` `Job`, `JobSource`, `JobSkill`, and `VerificationHistory` rows.
- **Duplicate Detection:** Multi-key lookup across ATS `external_id` (`extract_ats_job_id`), canonical listing `application_url` / `JobSource` URLs (`board_url` excluded from job dedup keys), and `(company_id, normalized_title)`.
- **Expired Job Handling:** Supports HTTP `404`/`410`, HTTP `200` soft-close text inspection (`evaluate_application_response`), and non-destructive closure (`is_expired=True`, `publication_status="CLOSED"`) when a previously active job disappears from a *successful, non-empty* ATS board response. Preserves `JobApplication` foreign keys (`ON DELETE SET NULL`).
- **Collection Failures & Limitations:** Per-board try/except prevents one company error from halting others. Live collection has never executed cleanly against all registered Greenhouse/Workday companies yet, and `data/ats_collected_jobs.json` currently holds an empty array (`2` bytes).

---

## 4. SCHEDULER AUDIT

- **Engine:** `APScheduler==3.11.3` (`BackgroundScheduler(timezone="Asia/Kolkata")`) defined in `backend/app/main.py`.
- **Startup & Lifecycle:** Started inside FastAPI's `@asynccontextmanager async def lifespan(app: FastAPI)` and shut down on app teardown (`scheduler.shutdown(wait=False)`).
- **Registered Scheduled Tasks (`AUTOMATION_ENABLED=true` default):**
  1. `company_monitor`: `scheduled_company_scan()` → `asyncio.run(run_monitor())` — every `6 hours` (`COMPANY_MONITOR_INTERVAL_HOURS`).
  2. `ats_job_collection`: `scheduled_ats_collection()` → `asyncio.run(ATSCollectionEngine().run(persist_to_db=True, ...))` — every `3 hours` (`ATS_COLLECTION_INTERVAL_HOURS`).
  3. `notification_delivery`: `scheduled_pending_notifications()` → `asyncio.run(process_pending_notifications(..., include_failed_retries=False))` — every `3 minutes` (`NOTIFICATION_INTERVAL_MINUTES`).
  4. `notification_retry`: `scheduled_failed_notification_retries()` → `asyncio.run(process_pending_notifications(..., include_failed_retries=True))` — every `15 minutes` (`NOTIFICATION_RETRY_INTERVAL_MINUTES`).
  5. `company_discovery` *(only if `DISCOVERY_ENABLED=true`)*: every `168 hours` (`DISCOVERY_INTERVAL_HOURS`).
- **Error Handling & Retry Mechanisms:** Scheduled wrapper functions catch exceptions and log via `logger.exception` so scheduler crashes don't kill the process. Outbox failures schedule exponential backoff (`5m`, `10m`, `20m`, `40m`, `60m`, capped at `MAX_NOTIFICATION_ATTEMPTS=5`). Failed company scans set `next_scan_at = now + 2h` instead of `6h`.
- **Critical Architecture Risks for Cloud Deployment:**
  1. **Tightly Coupled to FastAPI Web Process:** The scheduler does **not** run independently of FastAPI (`backend/app/scheduler/scanner.py` is 0 bytes; `Procfile` only declares `web: uvicorn ...`). On cloud hosts (like Render free tier) that sleep web services when idle, background scans stop completely.
  2. **Duplicate Scheduler Execution Under Multi-Worker Scaling:** `max_instances=1` and `coalesce=True` + in-memory `COLLECTION_LOCK` (`threading.Lock`) only guard within a **single** OS process. Launching Uvicorn with `--workers > 1` or horizontal web replicas would start duplicate schedulers running scans simultaneously and racing on `CR-NNNNN` ID generation or Gmail sends.
  3. **Sequential Event-Loop Allocation:** Scheduler uses `asyncio.run()` inside background threads without a persistent database advisory lock (`pg_advisory_lock`).

---

## 5. JOB MATCHING AUDIT

CareerRadar currently has **two split matching paths** plus an incomplete CLI matcher:

1. **Active Runtime DB Eligibility (`backend/app/matching/job_classifier.py` → `evaluate_candidate_eligibility`):**
   - Evaluates against `data/candidate_profile.json` (`graduation_year`: `2026`, `degree`: `B.E.`, `branch`: `Computer Science and Engineering`, `experience_years`: `0`, `skills`, `preferred_locations`).
   - **Graduation Year:** Checks extracted `graduation_years` (`20xx`); marks `NOT_ELIGIBLE` on mismatch.
   - **Degree:** Canonical degree grouping (`BE`/`BTech` → `ENG_BACHELORS`, `ME`/`MTech`, `BCA`/`BSc`, `MCA`/`MSc`, `ANY_GRADUATE`). Missing degree requirement does not falsely block; mismatched degree rejects.
   - **Experience:** Month-based extraction (`experience_min_months`, `experience_max_months`) preserving `NOT_SPECIFIED` as `UNKNOWN` (`UNKNOWN` never auto-classified as `ELIGIBLE` or `FRESHER`). Filters out senior/leadership titles at `0` experience.
   - **Gaps:**
     - **CGPA / Percentage Matching:** **Not implemented anywhere** (`profile.py`, `models.py`, `job_classifier.py`, and `candidate_matcher.py` do not extract, store, or compare CGPA).
     - **Skill & Location Scoring on `Job` Records:** `evaluate_candidate_eligibility` ignores `preferred_locations`, `preferred_industries`, and `skills` overlap! Neither skill match scores nor branch restrictions are computed/persisted on PostgreSQL `Job` rows (`eligibility_match_score` only exists on `linkedin_opportunities` via `linkedin_intel/classifier.py`).
     - `backend/app/matching/matching_engine.py` is **0 bytes (empty)**.
     - `candidate_matcher.py` computes `skill_match_score` and `branch_match_status` only in an offline JSON CLI workflow (`data/extracted_job_content.json` → `data/candidate_match_results.json`), disconnected from PostgreSQL.

---

## 6. GMAIL AUDIT

- **Integration Method:** Direct Gmail REST API calls over `httpx` in `backend/app/linkedin_intel/collector.py` (`GMAIL_TOKEN_ENDPOINT`, `GMAIL_MESSAGES_ENDPOINT`, `GMAIL_SEND_ENDPOINT`) and OAuth consent/callback routes in `backend/app/routers/linkedin_opportunities.py`.
- **OAuth Configuration State (Observed Metadata Only — No Tokens Exposed):**
  - `secrets/` contains 1 OAuth client file (`GOOGLE_CREDENTIALS_PATH`).
  - `data/gmail_oauth_token.json` exists with keys `['client_id', 'client_secret', 'refresh_token', 'access_token', 'token_type', 'scope']`.
  - **Current granted scope:** `https://www.googleapis.com/auth/gmail.readonly` **only** (`has_send_scope = False`, `reauthorization_required = True`).
  - **Environment status:** `.env` has no `NOTIFICATION_EMAIL`, `GOOGLE_GMAIL_CLIENT_ID`, `GOOGLE_GMAIL_CLIENT_SECRET`, or `GOOGLE_GMAIL_REFRESH_TOKEN` keys set yet.
- **Outbound Notification Pipeline (`backend/app/services/notification_service.py`):**
  - **Implemented & Unit Tested (Mocked):** `NotificationOutbox` model + PostgreSQL table created; `queue_job_notification` deduplicates by `job_record_id + recipient_email + notification_type`; `build_job_notification_email` constructs responsive desktop/mobile HTML + plain-text `MIMEMultipart("alternative")` base64url payloads (`[CareerRadar] New Fresher Job / New Internship / New Graduate Trainee Job / New Verified Job / Job Update – ...`); `send_gmail_message` & `process_pending_notifications` tested with mocked `httpx.MockTransport`.
  - **Live Operational Gap:** No live outbound notification has ever been delivered (`notification_outbox` count = `0`, `gmail.send` OAuth scope not yet re-consented by user, and `NOTIFICATION_EMAIL` not yet configured).
  - **Gmail API Cloud Portability Gap:** On headless cloud environments (Render), storing OAuth credentials in `secrets/credentials.json` and `data/gmail_oauth_token.json` on local disk is unsafe across restarts; `GOOGLE_GMAIL_CLIENT_ID`, `GOOGLE_GMAIL_CLIENT_SECRET`, and `GOOGLE_GMAIL_REFRESH_TOKEN` env vars exist in `collector.py` as fallback, but `/gmail/callback` writes back only to local file `data/gmail_oauth_token.json`. Also `GOOGLE_REDIRECT_URI` is hardcoded to `"http://localhost:8000/api/linkedin-opportunities/gmail/callback"` in `linkedin_opportunities.py` (will fail OAuth callback on Render!).

---

## 7. FRONTEND AUDIT

- **Stack:** React `19.3.1`, TypeScript `~7.0.2`, Vite `^8.4.0`, Tailwind CSS `^4.3.5`, Lucide React `^1.84.0`, Motion `^14.14.0`, Axios `^1.21.1`, Recharts `^3.11.3`, `react-router-dom` `^7.18.7`.
- **Routing Architecture:** State-driven page switching inside `frontend/src/App.tsx` (`activePage`: `'overview' | 'opportunities' | 'jobs' | 'linkedin' | 'companies' | 'sources' | 'activity' | 'settings'`) with collapsible forest-green sidebar and mobile drawer. *Note:* `react-router-dom` is installed in `package.json` but not wired to URL routes (`/jobs`, `/companies`, etc. do not persist on browser reload/deep-link).
- **Pages & Features:**
  - **Overview (`App.tsx` + `components/*`):** `HeroSection` (live search + rotating motivational quotes + `CareerRadarOrbit`), 4 count-up `DashboardStats` cards, Discover Opportunities preview, Fresher CTA, Company Hiring showcase, `MonitoringTimeline`, `ApplicationJourney`, Job Alert CTA (honestly disabled `"Coming Soon"`), `FinalCTA`.
  - **Discover Jobs (`JobExplorer.tsx` + `JobDetailModal.tsx`):** Search, track tabs, city/area/industry/experience/employment/skill/degree/batch/salary/eligibility/publication/source filters, 12/page pagination, `VerificationBadge`, source category, application availability, confidence evidence panel + `Re-verify Link`, `Save Job` & guarded `Apply Now` (`Apply Unavailable` when invalid/expired).
  - **Opportunities (`OpportunitiesExplorer.tsx`):** Tabbed employment/internship/training view with modal inspection.
  - **Companies (`CompaniesExplorer.tsx`):** Strictly 9 cards/page pagination, city/area/industry/career-page/ATS filters, clickable career links, `career_monitoring_status` badge, company details modal.
  - **LinkedIn Intel (`LinkedInOpportunitiesExplorer.tsx`):** Tabs (`New`, `Fresher`, `Internships`, `Needs Verification`, `Expired`, `Saved`, `Applied`, `All`), manual post URL/text ingestion, email parser, manual Gmail sync trigger, verification badges & guarded Apply buttons.
  - **Activity (`ActivityExplorer.tsx`), Sources (`SourcesExplorer.tsx`), Settings (`SettingsExplorer.tsx`):** Scan history log, ATS collection & Notification Outbox controls/counts, transparent disconnected-board status, Candidate Profile editor (`/api/profile`), and Scheduler/Gmail readiness cards.
- **API Integration (`frontend/src/services/api.ts`):** Uses `import.meta.env.VITE_API_BASE_URL?.trim() || 'http://127.0.0.1:8000'`. Hardcodes localhost fallback if `VITE_API_BASE_URL` isn't injected at Vite build time.
- **Build & Lint Status:** Production build (`tsc -b && vite build`) and `oxlint` pass with 0 errors and 0 warnings (`565–572 kB` JS bundle chunk).

---

## 8. CLOUD DEPLOYMENT AUDIT

- **Git & GitHub Status:** Workspace is **NOT initialized as a Git repository** (`fatal: not a git repository`). No commits, branches, or GitHub remote exist yet. Pushing to Render/GitHub requires `git init`, careful `.gitignore` verification (ensuring `.env`, `secrets/`, `backups/`, `*.dump`, and `data/gmail_oauth_token.json` stay excluded), and pushing to a private GitHub repo.
- **Runtime & Dependencies:**
  - Python `3.13.7` (`.venv`); `requirements.txt` pins `13` packages (`APScheduler`, `beautifulsoup4`, `fastapi`, `httpx`, `lxml`, `playwright`, `psycopg[binary]`, `pydantic`, `pydantic-settings`, `pypdf`, `python-dotenv`, `SQLAlchemy`, `uvicorn`). *Note:* No `runtime.txt` or `.python-version` file exists to pin Python 3.13 on Render (`python-3.13.x`), and `playwright` requires browser binary installation + OS libs in Docker if SPA rendering is enabled.
  - Node `v22.17.0` / npm `10.9.2`; `frontend/package.json` defines Vite SPA build (`dist/`).
- **Environment Variable NAMES Found:**
  - In `.env`: `GOOGLE_PLACES_API_KEY`, `APP_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `DEFAULT_COUNTRIES`, `TARGET_CITIES`.
  - Referenced in Backend Code & `.env.example`: `DATABASE_URL`, `CORS_ORIGINS`, `CORS_ORIGIN_REGEX`, `DISCOVERY_ENABLED`, `DISCOVERY_INTERVAL_HOURS`, `DISCOVERY_MAX_API_REQUESTS`, `GOOGLE_GMAIL_CLIENT_ID`, `GOOGLE_GMAIL_CLIENT_SECRET`, `GOOGLE_GMAIL_REFRESH_TOKEN`, `GOOGLE_GMAIL_ACCESS_TOKEN`, `GMAIL_TOKEN_PATH`, `NOTIFICATION_EMAIL`, `NOTIFY_INCLUDE_UNVERIFIED`, `NOTIFICATION_MAX_ATTEMPTS`, `AUTOMATION_ENABLED`, `COMPANY_MONITOR_INTERVAL_HOURS`, `ATS_COLLECTION_INTERVAL_HOURS`, `NOTIFICATION_INTERVAL_MINUTES`, `NOTIFICATION_RETRY_INTERVAL_MINUTES`.
  - Missing in Code Today (Needed for Production Cloud): `GOOGLE_REDIRECT_URI` env var (currently hardcoded to `http://localhost:8000/...`), `WORKER_MODE` / `DISABLE_WEB_SCHEDULER` flag, optional `OPENAI_API_KEY` / LLM key (none used yet).
  - Referenced in Frontend: `VITE_API_BASE_URL` (present only in `frontend/.env.example`, absent from `frontend/.env`).
- **Docker / Render Readiness:**
  - `Procfile` exists (`web: uvicorn backend.app.main:app --host 0.0.0.0 --port ${PORT:-8000}`), usable on Render Web Service for single-worker web API, **no `Dockerfile`**, **no `.dockerignore`**, **no `render.yaml`**.
  - **Critical Render Compatibility Gaps:**
    1. **Ephemeral Disk State:** `data/candidate_profile.json`, `data/gmail_oauth_token.json`, `secrets/credentials.json`, and `data/*_report.json` are local files wiped on every Render deploy/restart unless migrated to PostgreSQL/env vars.
    2. **Scheduler vs Sleep / Scaling:** Render free Web Services spin down after 15 minutes of inactivity, halting in-process `APScheduler`. A dedicated **Render Background Worker** (running an independent worker entrypoint with `AUTOMATION_ENABLED=false` on the web service) is required for 24/7 operation.
    3. **Playwright Memory Footprint:** `SpaBrowserSession` launches Chromium; on `512 MB` starter Render containers, Chromium OOMs unless disabled via graceful fallback/env toggle or allocated to a dedicated container with sufficient RAM.
    4. **OAuth Redirect URI:** Hardcoded `localhost:8000` breaks cloud Gmail OAuth connect flow.

---

## 9. EXISTING FUNCTIONALITY CLASSIFICATION

| Component | Classification | Evidence / Reasoning |
|---|---|---|
| FastAPI core, `/health`, `/locations`, `jobs`, `companies`, `dashboard`, `applications` routers | **IMPLEMENTED AND WORKING** | Live API + DB tested; `78` tests passing (`test_launch_readiness.py`, `test_fresher_import_and_api.py`, etc.). |
| PostgreSQL schema (`companies`, `jobs`, `job_sources`, `job_skills`, `scan_history`, `job_applications`, `linkedin_opportunities`, `verification_history`, `notification_outbox`) | **IMPLEMENTED AND WORKING** | All 9 tables exist in live PostgreSQL with expected row counts and relationships. |
| React Frontend UI + Production Build + Lint | **IMPLEMENTED AND WORKING** | `vite build` & `oxlint` pass (0 errors/warnings); routes/pagination verified with Playwright on preview server. |
| Opportunity Verification Pipeline (`backend/app/verification/` + `/api/verification/*`) | **IMPLEMENTED AND WORKING** | URL resolution, soft-404/403/429 rules, 4-axis validation, confidence scoring, non-destructive dedup verified by tests & read-only DB stats. |
| ATS Collection Persistence & Notification Outbox (`ats_persistence.py`, `notification_service.py`, `ATSCollectionEngine`) | **IMPLEMENTED BUT NOT VERIFIED** *(End-to-End Live)* | Thoroughly verified with SQLite + mocked HTTPX tests (`test_automated_collection_and_notifications.py`), but **never run against live PostgreSQL/live ATS boards/live Gmail yet** (`0` `ATS_JOB_COLLECTION` runs in DB, `0` outbox emails sent). |
| Gmail Outbound Send OAuth (`gmail.send`) | **PARTIALLY IMPLEMENTED** | Code supports `gmail.send` MIME sending & status checks, **but** live OAuth token only has `gmail.readonly`, `NOTIFICATION_EMAIL` is unset, and redirect URI hardcodes `localhost`. |
| Candidate Eligibility & Matching (`job_classifier.py`, `candidate_matcher.py`, `profile.py`) | **PARTIALLY IMPLEMENTED** | Graduation year, degree BE/BTech, experience months work in DB; **missing CGPA support, skill-match scoring on `Job` rows, and DB-backed profile storage** (`candidate_profile.json` local only). |
| Company Sources Table (`company_sources` + `migrate_company_sources.py`) | **PARTIALLY IMPLEMENTED** | ORM model & migration script exist, **not migrated into live PostgreSQL**. |
| `company_monitor.py` Scheduler (Coupled in `main.py`) | **PARTIALLY IMPLEMENTED** | Works in single local Uvicorn instance; **cannot run independently of FastAPI** and lacks distributed locking for multi-worker/cloud runs. |
| Job Board Collection Engine (`Indeed`, `LinkedIn`, `Naukri`, etc.) | **PARTIALLY IMPLEMENTED** *(Readiness Only)* | `self.adapters = {}`; reports `AUTHORIZATION_REQUIRED`/`NOT_CONNECTED` honestly; zero active job-board collection. |
| Independent 24/7 Cloud Worker / Docker / Render Blueprint / Git Repo | **NOT IMPLEMENTED** | No `.git`, no `Dockerfile`, no `render.yaml`, no `worker.py` entrypoint. |
| Empty Placeholder Modules (`models/company.py`, `models/job.py`, `models/scan_history.py`, `services/company_service.py`, `services/job_service.py`, `matching/matching_engine.py`, `scheduler/scanner.py`) | **NOT IMPLEMENTED** *(Dead Placeholders)* | All 7 files are `0` bytes; functionality lives elsewhere (`models.py`, `main.py`, `ats_persistence.py`, etc.). |
| Automated ATS Form Assistant / Human-Confirmed Auto-Apply Engine | **NOT IMPLEMENTED** | No form-schema parser, resume/profile attachment store, answer generator, or Playwright submit/confirm flow exists yet. |
| Live Multi-Company Temenos/Workday Live Scrape (`data/ats_collection_report.json`) | **BROKEN** *(Under Unthrottled Live Run)* | Latest recorded live run artifact (`data/ats_collection_report.json`) failed with `429 Too Many Requests` (`0` jobs); embedded ATS board discovery needs live validation against all `17` ATS-tagged companies in DB. |

---

## 10. IMPLEMENTATION ROADMAP

Execute in priority order to transition cleanly to 24/7 cloud operation and a supervised autonomous job-search agent:

### A. Independent Background Job Worker
- **Create `backend/worker.py`:** Standalone blocking scheduler process calling `register_scheduled_jobs` + PostgreSQL advisory lock (`pg_try_advisory_lock`) per job ID to guarantee zero overlap across instances.
- **Modify `backend/app/main.py`:** Default web process to skip starting `APScheduler` when `RUN_EMBEDDED_SCHEDULER=false` (set on cloud web service), keeping `scheduler_status` inspecting DB `ScanHistory` + worker heartbeat cleanly.
- **Clean up 0-byte `backend/app/scheduler/scanner.py`:** Either host shared worker lock helpers there or remove dead placeholders.

### B. 24/7 Cloud Deployment (GitHub + Render + Docker)
- **Initialize Git repository:** Verify `.gitignore` excludes `.env`, `secrets/`, `backups/`, `*.dump`, `data/gmail_oauth_token.json`, `debug.log`; commit and push to private GitHub repo.
- **Create `render.yaml` & `Dockerfile` + `.dockerignore`:**
  - `web` service: FastAPI (`uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT`, `RUN_EMBEDDED_SCHEDULER=false`).
  - `worker` background service: `python -m backend.worker` (`AUTOMATION_ENABLED=true`, optional Playwright browser install if RAM ≥ 1 GB).
  - Managed PostgreSQL database + Vite Static Site (`frontend/`, injecting `VITE_API_BASE_URL` and `CORS_ORIGINS`).
- **Update `requirements.txt` & `runtime.txt`:** Pin `python-3.13.7` and explicit browserless/SPA toggle (`ENABLE_PLAYWRIGHT_FALLBACK=false` when memory-constrained).

### C. PostgreSQL Persistence (Zero Ephemeral Files)
- **Execute `migrate_company_sources.py`** against DB after verification so multi-source companies (e.g., Aptean Madurai/Bengaluru, LTIMindtree) persist in PostgreSQL cleanly.
- **Add `CandidateProfile` & `AppSetting` / `OAuthCredential` ORM models (`backend/app/models/models.py`) + reversible `migrate_cloud_state.py`:** Migrate `data/candidate_profile.json` and Gmail refresh token metadata (stored encrypted at rest with app secret key via `FERNET_KEY` / env secret) out of ephemeral local JSON files into PostgreSQL.
- **Ensure `db_persistence` for application history & scan metrics:** Keep `Job`, `JobSource`, `JobSkill`, `NotificationOutbox`, `VerificationHistory`, `ScanHistory`, and `JobApplication` 100% DB-driven.

### D. Continuous Job Discovery
- **Create `backend/app/scraper/ats_board_resolver.py` & extend `ats_collection_engine.py`:** Persist newly resolved embedded Greenhouse/Lever/Workday board URLs into `company_sources` so repeated runs skip homepage HTML re-fetching.
- **Add adapters for high-ROI ATS platforms present in DB (`Ashby`, `SmartRecruiters`, `Recruitee`, `Darwinbox`, `Keka`)** reusing public JSON endpoints before attempting browser scraping, with per-domain rate-limit cooldown tracking in PostgreSQL.

### E. Automatic Eligibility, CGPA & Skill Matching
- **Modify `backend/app/matching/profile.py` & `routers/profile.py`:** Add optional `cgpa` (`0.0–10.0` scale) + `percentage` + `resume_url` / portfolio fields stored in PostgreSQL.
- **Modify `backend/app/models/models.py` + migration + `backend/app/matching/job_classifier.py`:**
  - Implement CGPA / percentage threshold extraction (`minimum 7.0 CGPA`, `70% throughout`, active backlogs check) cleanly without guessing unknown requirements.
  - Persist `match_score` (`0–100`), `matched_skills`, and `missing_skills` onto `Job` on collection & `/api/profile` recomputation (combining `candidate_eligibility` + skill overlap + preferred location + CGPA check), consolidating dead `matching_engine.py`.

### F. Gmail Instant Notifications
- **Modify `backend/app/routers/linkedin_opportunities.py`:** Replace hardcoded `GOOGLE_REDIRECT_URI` with `os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/api/linkedin-opportunities/gmail/callback")` and persist updated refresh tokens to PostgreSQL/env storage.
- **User Action Required:** Configure `NOTIFICATION_EMAIL` and `GOOGLE_GMAIL_CLIENT_*` env vars, authorize `/gmail/connect` once to obtain `gmail.readonly` + `gmail.send` scope, and verify live inbox delivery via `/api/notifications/process`.
- **Add high-match filter threshold (`NOTIFY_MIN_MATCH_SCORE`)** inside `backend/app/services/notification_service.py` to notify immediately for high-relevance fresher/eligible openings.

### G. Application Tracking Enhancements
- **Modify `backend/app/routers/applications.py` & `frontend/src/types.ts`:** Add `ASSESSMENT` to backend `ALLOWED_STATUSES` (`SAVED`, `APPLIED`, `ASSESSMENT`, `INTERVIEW`, `OFFER`, `REJECTED`, `WITHDRAWN`) so DB matches the 5-stage `ApplicationJourney` UI (`Saved → Applied → Assessment → Interview → Offer`), plus follow-up reminder timestamps & notes UI inside `JobExplorer` / dedicated tracker view.

### H. Supported ATS Application Assistant
- **Create `backend/app/assistant/ats_form_analyzer.py` & `backend/app/assistant/profile_answers.py`:**
  - Read public application form fields on supported official ATS platforms (starting with Greenhouse Application API / Lever / simple official forms) to map required fields (`name`, `email`, `phone`, `resume`, `graduation_year`, `cgpa`, `skills`, custom questions).
  - Pre-fill draft application payloads from the candidate's verified PostgreSQL profile **strictly read-only/draft mode** without submitting.
- **Add `/api/assistant/applications/{record_id}/prepare` endpoint & draft review modal in `frontend/src/components/JobDetailModal.tsx`.**

### I. Guarded Auto-Apply with User Confirmation
- **Create `ApplicationDraft` model (`PENDING_USER_CONFIRMATION`, `APPROVED_BY_USER`, `SUBMITTED`, `CANCELLED`, `FAILED`) + `backend/app/assistant/auto_submitter.py`:**
  - **Strict Human-in-the-Loop Gate:** Never submit automatically without an explicit one-click user confirmation token/action per specific job draft (no mass blind applying, no CAPTCHA solving/bypassing, respect terms of service).
  - Execute supported ATS API/form submission (starting with Greenhouse official job board submission endpoints where non-CAPTCHA/publicly allowed; redirect candidate manually cleanly whenever CAPTCHA or account login is encountered).
  - On verified submission confirmation: record submission confirmation ID/timestamp into `ApplicationDraft`, transition `JobApplication.status` → `APPLIED`, and queue confirmation receipt email via `NotificationOutbox`.
