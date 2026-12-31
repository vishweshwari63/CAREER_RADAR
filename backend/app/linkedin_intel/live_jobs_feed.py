"""Current employer-checked job IDs for public job views."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from backend.app.core.database import SessionLocal
from backend.app.linkedin_intel.live_feed import FRESH_FOR, check_live_row, identity_keys, deduplicate_by_identity
from backend.app.models.models import Job

_task = None
_checked_at = None
_times = {}
_error = False


def job_feed_state():
    now = datetime.now(timezone.utc)
    fresh = bool(_checked_at and now - _checked_at < FRESH_FOR and not _error)
    ids = {key for key, at in _times.items() if now - at < FRESH_FOR} if fresh else set()
    return {"fresh": fresh, "refreshing": bool(_task and not _task.done()),
            "checked_at": _checked_at, "error": _error}, ids


async def _refresh_jobs():
    global _checked_at, _times, _error
    try:
        with SessionLocal() as db:
            jobs = db.scalars(select(Job).where(Job.is_expired.is_(False), Job.is_duplicate.is_(False))
                              .options(selectinload(Job.company))).all()
            semaphore = asyncio.Semaphore(8)
            async def check(job):
                row = SimpleNamespace(source_url=job.source_url, application_url=job.application_url,
                    job_title=job.job_title, is_expired=job.is_expired, deadline=None,
                    suspicious_flags=[], matched_company=job.company)
                async with semaphore:
                    try:
                        if await asyncio.wait_for(check_live_row(row), timeout=6):
                            return job.record_id, datetime.now(timezone.utc), identity_keys(row)
                    except (ValueError, TimeoutError):
                        pass
                return None
            results = await asyncio.gather(*(check(job) for job in jobs))
        ordered = sorted((r for r in results if r), key=lambda r: r[0])
        unique = deduplicate_by_identity(ordered, lambda r: r[2])
        times = {record_id: at for record_id, at, _ in unique}
        _times = times
        _checked_at = datetime.now(timezone.utc)
        _error = False
    except Exception:
        _times, _checked_at, _error = {}, None, True


def job_checked_at(record_id):
    return _times.get(record_id)


def start_job_refresh(force=False):
    global _task
    state, _ = job_feed_state()
    if not state['refreshing'] and (force or not state['fresh']):
        _task = asyncio.create_task(_refresh_jobs())
    return job_feed_state()[0]
