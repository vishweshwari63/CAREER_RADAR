from sqlalchemy import select
from backend.app.models.models import Job
from backend.app.models.application_preparation import ApplicationPreparation
from backend.app.matching.profile import load_candidate_profile
from backend.app.services.personal_preparation import daily_target, job_score, suitable, prepare


def prepare_daily(db):
    profile = load_candidate_profile()
    existing = set(db.scalars(select(ApplicationPreparation.job_id)).all())
    jobs = db.scalars(select(Job).where(Job.is_expired.is_(False), Job.is_duplicate.is_(False),
        Job.candidate_eligibility == 'ELIGIBLE').order_by(Job.first_discovered_at.desc()).limit(1000)).all()
    candidates = []
    for job in jobs:
        if job.record_id in existing: continue
        score = job_score(db, job, profile)
        if suitable(score): candidates.append((score['total'], job))
    count = 0
    for _, job in sorted(candidates, key=lambda pair: pair[0], reverse=True):
        if count >= daily_target(): break
        try:
            prepare(db, job)
            count += 1
        except ValueError as exc:
            if str(exc) == 'Daily preparation target reached': break
            raise
    return {'prepared': count}
