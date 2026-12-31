"""Retry restricted job links slowly, respecting persisted host cooldowns."""
import asyncio
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit
from sqlalchemy import select
from backend.app.models.models import Job, VerificationHistory
from backend.app.verification.service import verify_job_record
from careerradar_probe_limits import host_limited

async def retry_restricted_links(db, limit=20):
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
    rows = db.scalars(select(VerificationHistory).where(VerificationHistory.target_type == 'JOB',
        VerificationHistory.http_status == 429, VerificationHistory.checked_at <= cutoff)
        .order_by(VerificationHistory.checked_at.desc())).all()
    seen, blocked, results = set(), set(), []
    for row in rows:
        if len(results) >= limit: break
        if row.target_id in seen: continue
        seen.add(row.target_id)
        latest = db.scalar(select(VerificationHistory).where(VerificationHistory.target_type == 'JOB',
            VerificationHistory.target_id == row.target_id).order_by(VerificationHistory.checked_at.desc()).limit(1))
        if not latest or latest.id != row.id: continue
        job = db.get(Job, row.target_id)
        if not job or job.is_expired or job.is_duplicate: continue
        url = job.application_url or job.source_url
        host = urlsplit(url or '').hostname
        if not host or host in blocked or host_limited(url): continue
        result = await verify_job_record(db, job, live_check=True, persist=True)
        latest = db.scalar(select(VerificationHistory).where(VerificationHistory.target_type == 'JOB',
            VerificationHistory.target_id == row.target_id).order_by(VerificationHistory.checked_at.desc()).limit(1))
        results.append(result['verification_status'])
        if latest and latest.http_status == 429: blocked.add(host)
        await asyncio.sleep(2)
    return {'retried': len(results), 'verified': results.count('VERIFIED'), 'blocked_hosts': len(blocked)}
