# CareerRadar Personal Job Agent — Implementation Report

## 1. Existing architecture inspected

CareerRadar uses FastAPI, SQLAlchemy, PostgreSQL, React 19, TypeScript and Vite. Existing modules include company and ATS collection, job classification, verification history, duplicate detection, a JSON candidate profile, an application tracker, Gmail notification delivery and an in-process APScheduler. The existing application was extended in place.

## 2. Files created

Backend modules

- `backend/app/matching/personal_scoring.py`
- `backend/app/matching/profile_details.py`
- `backend/app/models/application_preparation.py`
- `backend/app/models/personal_report.py`
- `backend/app/models/report_delivery.py`
- `backend/app/models/worker_execution.py`
- `backend/app/routers/agent_settings.py`
- `backend/app/routers/personal_agent.py`
- `backend/app/routers/personal_preparation.py`
- `backend/app/routers/personal_reports.py`
- `backend/app/routers/personal_worker.py`
- `backend/app/routers/report_delivery.py`
- `backend/app/scraper/personal_discovery.py`
- `backend/app/scraper/personal_sources.py`
- `backend/app/services/agent_settings.py`
- `backend/app/services/personal_preparation.py`
- `backend/app/services/personal_reporting.py`
- `backend/app/services/report_delivery.py`
- `backend/app/worker/__init__.py`, `personal_job_worker.py`, `prepare_daily.py`

Frontend and operational files

- `frontend/src/PersonalAgent.tsx`, `frontend/src/PersonalAgent.css`
- `migrate_application_preparations.py`, `migrate_personal_reports.py`, `migrate_report_deliveries.py`, `migrate_personal_worker.py`
- `PERSONAL_WORKER.md`
- `data/reports/Personal_Job_Report_2026-12-29_Manual.xlsx`

Tests

- `tests/test_personal_agent.py`, `test_personal_discovery.py`, `test_personal_preparation.py`
- `tests/test_personal_reports.py`, `test_report_delivery.py`, `test_personal_worker.py`
- `tests/test_agent_settings.py`, `test_personal_scenarios.py`

## 3. Files modified

`backend/app/main.py`, `backend/app/matching/profile.py`, `backend/app/routers/profile.py`, `backend/app/scraper/ats_collection_engine.py`, `backend/app/services/ats_persistence.py`, `frontend/src/App.tsx`, `frontend/src/PersonalAgent.tsx`, `requirements.txt` and `data/candidate_profile.json`.

The working tree also shows a timestamp-only change to `data/trusted_company_registration_preview.json`. Its `generated_at` changed; the other JSON values match HEAD. It was left in place for review.

## 4. Database migrations

The four additive migration scripts were run against the configured local PostgreSQL database. They created `application_preparations`, `personal_job_reports`, `personal_report_deliveries`, `personal_worker_executions` and `personal_worker_heartbeat`. Existing job and application records were retained. Run the same scripts explicitly on a different deployment database before starting its worker.

## 5. New API endpoints

All paths below start with `/api/personal-agent`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/sources` | Source availability |
| PATCH | `/profile-details` | Extended candidate details |
| POST | `/discovery/preview` | Bounded, non-persisting discovery preview |
| GET | `/recommendations` | Suitable verified jobs |
| GET | `/jobs/{job_id}/details` | Job description and score |
| POST | `/jobs/{job_id}/score` | Explainable scoring |
| POST | `/jobs/{job_id}/prepare` | Prepare a review draft |
| GET | `/preparations` | Draft list |
| GET, PATCH | `/preparations/{preparation_id}` | Read or edit draft |
| POST | `/preparations/{preparation_id}/refresh` | Refresh an unapproved draft |
| POST | `/preparations/{preparation_id}/approve` | Approve a draft for review |
| GET, POST | `/reports` | Report history or generation |
| GET | `/reports/{report_id}/download` | Download workbook |
| POST | `/reports/{report_id}/deliver` | Explicit report delivery request |
| GET | `/deliveries` | Delivery history |
| GET, PUT | `/settings` | Shared agent configuration |
| GET | `/worker/health`, `/worker/executions` | Worker heartbeat and runs |

Existing `/api/profile` and `/api/applications` remain in use.

## 6. Job sources implemented

The worker reuses the existing company ATS pipeline for supported Greenhouse, Lever and Workday boards. The discovery preview can use this pipeline. Existing LinkedIn Gmail alert parsing can be enabled with an explicitly configured query and authorized Gmail access. The preview labels alert results unverified.

## 7. Sources unavailable or unverified

Naukri, Indeed and Foundit have adapter interfaces and availability reporting. Authorized source connections are not configured. LinkedIn alert collection was not tested live. No unauthorized portal automation is enabled. The local database lacks the optional `company_sources` table, so report source health records that limitation. Existing company registry and ATS seed boards remain available to the collection engine.

## 8. Matching logic

Default weights are skills 30, eligibility 25, experience 15, location 15, role 10 and salary 5. The settings page validates that weights total 100. High Match starts at 80 and Possible Match at 65. Mandatory failures, expired or duplicate jobs, missing or malformed application links, detected fees, unpaid internships and bond restrictions exclude a job. Salary points require comparable explicit annual INR amounts. Recommendations and preparation require stored verification and eligible status.

## 9. Excel structure

Each workbook contains Executive Summary, Recommended Jobs, Newly Discovered Jobs, Application Tracker, Rejected or Filtered Jobs and Source Health. Formatting includes frozen headers, filters, hyperlinks, score colors and a location chart when data exists. Reports use IST timestamps and retain history. The first report includes stored jobs through its cutoff. Posting dates and submission evidence remain blank when unavailable. Legacy applied statuses are shown as unconfirmed.

## 10. Gmail delivery

The report sender reuses the existing Gmail helper, validates the workbook, constructs a MIME attachment and logs delivery outcomes. It prevents repeated scheduled sends for a date and period, retries rate-limited messages, and leaves uncertain outcomes for manual reconciliation. The recipient can be configured in Agent Settings and defaults to the profile email.

Mocked delivery tests passed and the actual local workbook was packaged into an unsent MIME message. A live Gmail send was not authorized or tested. Gmail authorization for actual sending remains to be confirmed.

## 11. Scheduling status

The standalone worker supports discovery and preparation every three hours by default, morning reports from 08:00 IST and evening reports from 19:00 IST. PostgreSQL coordinates one worker and stores execution history and heartbeat. Restart recovery catches up the latest due report for the current day. A long collection runs separately from the report timer. The worker has been tested with simulated schedules and a local database lock check. It has not been deployed or started as a continuous service. No paid hosting was provisioned.

## 12. Test results

- Full backend suite: 105 tests passed, including a read-only local PostgreSQL smoke test.
- Scenario coverage includes empty reports, morning/evening reports, duplicate and expired jobs, missing salary, unpaid internships, high matches, missing Gmail authorization, rate-limit and uncertain delivery, restart recovery, source failure isolation, and 12 suitable jobs capped at 10 drafts with zero submissions.
- Local PostgreSQL migrations and read-only API checks passed. One real manual report was generated and downloaded successfully.
- Frontend lint and TypeScript/Vite production build passed. The build warns that the main JavaScript chunk exceeds 500 kB.
- Browser checks covered the overview, profile, recommendations, reports and settings screens. No live email or application was submitted.
- Compilation of the backend and tests found one pre-existing error in `backend/app/matching/job_normalizer_backup.py` at line 132. The same error exists in HEAD. This unused backup was left unchanged.

## 13. Remaining issues

- Configure authorized portal connections and verify live discovery results.
- Confirm Gmail sending with an explicitly authorized live test recipient.
- The optional `company_sources` table is absent in the local database. Source-health reporting handles its absence.
- Resume versions are editable text drafts and downloadable text files. PDF formatting for tailored versions is not implemented.
- Continuous hosting and persistent shared storage remain unconfigured. Free hosting can have quotas, sleep or delayed runs.
- The report scheduler does not backfill previous days. Uncertain delivery outcomes require manual reconciliation.

## 14. Deployment instructions

From the existing CareerRadar directory, install the backend requirements in its virtual environment and run the four migration scripts above against the intended database. Install frontend dependencies in `frontend` and run `npm run build`.

For local development, run `python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000` and `npm run dev` from `frontend`. Run `python -m backend.app.worker.personal_job_worker` as a separate process. Set `LEGACY_SCHEDULER_ENABLED=false` on the web process when the independent worker owns scheduling. This also disables the legacy web-process company monitor and individual notification jobs.

The web process and worker need the same PostgreSQL database, profile and settings files, resume paths and report directory. A hosted deployment needs persistent shared storage and an always-on process or a compatible external scheduler. Choose a free option only after checking its quotas. `--plan` previews due slots without running them. `--tick` runs due work and can send reports.

## 15. Environment variables

Use the existing database configuration (`DATABASE_URL` or `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`) and the existing authorized Gmail integration. Optional agent settings include `PERSONAL_REPORTS_DIR`, `PERSONAL_AGENT_SETTINGS_FILE`, `PERSONAL_REPORT_RECIPIENT`, `PERSONAL_DISCOVERY_INTERVAL_HOURS` and `PERSONAL_DAILY_PREPARATION_TARGET`. Saved dashboard settings take precedence over initial environment defaults. `PERSONAL_JOB_ALERTS_ENABLED` and `PERSONAL_LINKEDIN_ALERT_QUERY` control the optional LinkedIn alert reader. Frontend API location uses `VITE_API_BASE_URL`.

## 16. Verify the next scheduled email

Check `/api/personal-agent/worker/health` for a recent heartbeat. After the next 08:00 or 19:00 IST slot, inspect `/api/personal-agent/worker/executions`, `/api/personal-agent/reports` and `/api/personal-agent/deliveries`. A `SENT` delivery with a Gmail message ID indicates the helper received a successful response. Check the recipient inbox for the attachment. A `NEEDS_AUTH`, `UNKNOWN`, `SENDING` or `FAILED` status requires review.

## Status summary

Implemented and tested locally — profile, scoring, review drafts, workbook generation, delivery logic with mocks, scheduling logic, monitoring APIs and dashboard.

Implemented but not live-tested — Gmail delivery and authorized LinkedIn alerts.

Not implemented — automatic job submission and tailored PDF rendering. Submission remains manual in review mode.

Requires configuration — authorized sources, Gmail consent if needed, deployment and a continuously running free host or compatible scheduler.
