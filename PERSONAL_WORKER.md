# Personal Job Agent worker

The worker runs independently of FastAPI. It uses PostgreSQL to coordinate a single running worker and persist execution history. It checks for work every 30 seconds, in Asia/Kolkata time.

## Schedule

- Discovery and preparation run in the current three-hour slot by default. Change `PERSONAL_DISCOVERY_INTERVAL_HOURS` to an integer from 1 to 24.
- Morning reports become due at 08:00 IST and evening reports at 19:00 IST.
- After downtime, the latest due report for the current day is caught up. Previous days and the current day's morning report after 19:00 are not backfilled.
- Failed tasks retry up to three times within their current slot. Gmail rate-limit retries are handled separately. Uncertain delivery outcomes require manual review.

## Setup

Run the additive migration against the intended database with `python migrate_personal_worker.py`.

For a deployment where the independent worker owns scheduling, set `LEGACY_SCHEDULER_ENABLED=false` on the web process. The default is true to preserve existing deployments. This also stops the old company-monitor and individual-notification schedules on that web process.

Run `python -m backend.app.worker.personal_job_worker` as a separate long-running process. Use `--plan` for a read-only schedule preview or `--tick` to execute currently due work once. `--tick` can generate and email a report if due.

The web process and worker must share the same PostgreSQL database, profile data, resume paths and report directory. Configure `PERSONAL_REPORTS_DIR` and `PERSONAL_REPORT_RECIPIENT` as needed. The recipient defaults to the candidate profile email. Gmail must already be authorized for sending.

The worker requires an always-on host for continuous operation. A free host may sleep or impose quotas. No hosting service is provisioned by this code. A free external scheduler can invoke `--tick`, but it must have access to the same persistent database and files, and its timing may be delayed. Review free quotas before deployment.

## Monitoring

- `GET /api/personal-agent/worker/health` shows the last heartbeat and whether it is stale.
- `GET /api/personal-agent/worker/executions` shows persisted execution results.
- Delivery history is available at `GET /api/personal-agent/deliveries`.

The worker prepares drafts for review. It never submits job applications.
