from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import os

from sqlalchemy import func, select
from backend.app.matching.personal_scoring import ScoreWeights, score_job
from backend.app.matching.profile import load_candidate_profile
from backend.app.matching.posting_dates import get_posted_date
from backend.app.models.models import Job, VerificationHistory
from backend.app.models.application_preparation import ApplicationPreparation

IST = ZoneInfo('Asia/Kolkata')


def daily_target():
    from backend.app.services.agent_settings import load_settings
    return load_settings().daily_target


def job_score(db, job, profile, weights=None):
    history = db.scalar(select(VerificationHistory).where(
        VerificationHistory.target_type == 'JOB', VerificationHistory.target_id == job.record_id
    ).order_by(VerificationHistory.checked_at.desc()).limit(1))
    verified = bool(history and history.verification_status == 'VERIFIED'
                    and history.application_availability == 'DIRECT_APPLICATION_OPEN')
    url = history.resolved_application_url if verified else job.application_url
    result = score_job({'title': job.job_title, 'skills': [s.skill_name for s in job.skills] or job.technologies or [],
        'eligibility': job.candidate_eligibility, 'expired': job.is_expired, 'duplicate': job.is_duplicate,
        'description': job.description, 'application_url': url, 'location': job.location,
        'experience_min_months': job.experience_min_months, 'salary': job.salary_text, 'posted_date': get_posted_date(job.record_id),
        'graduation_years': job.graduation_years, 'verified': verified}, profile, weights)
    result['verified'] = verified
    result['application_url'] = url
    return result


def suitable(score):
    return score['verified'] and score['eligibility'] == 'ELIGIBLE' and score['category'] in ('High Match', 'Possible Match')


def make_draft(job, profile, score):
    missing = [key for key in ('full_name', 'email', 'phone') if not profile.get(key)]
    source_text = None
    for candidate in profile.get('resume_paths') or []:
        path = Path(candidate)
        if path.is_file() and path.suffix.lower() == '.pdf':
            try:
                from pypdf import PdfReader
                source_text = '\n'.join(page.extract_text() or '' for page in PdfReader(path).pages).strip()
            except Exception:
                continue
            if source_text:
                break
    if not source_text:
        missing.append('Readable resume PDF')
    highlights = ', '.join(score['matched_skills'])
    resume = (f"Relevant skills for {job.job_title}: {highlights}\n\n{source_text}" if highlights else source_text) if source_text else None
    letter = None
    if profile.get('full_name'):
        skill_line = f' My listed skills relevant to this role include {highlights}.' if highlights else ''
        letter = (f"Dear Hiring Team,\n\nI am interested in the {job.job_title} position at {job.company.name}.{skill_line} "
                  f"I would welcome the opportunity to discuss my experience.\n\nSincerely,\n{profile['full_name']}")
    answers = {key: profile[key] for key in ('full_name', 'email', 'phone', 'degree', 'branch', 'college',
        'graduation_year', 'cgpa', 'expected_salary', 'joining_availability', 'notice_period') if profile.get(key) is not None}
    return resume, letter, answers, missing


def prepare(db, job, weights=None):
    profile = load_candidate_profile()
    score = job_score(db, job, profile, weights)
    if not suitable(score):
        raise ValueError('Job requires verified eligibility and a suitable score')
    existing = db.scalar(select(ApplicationPreparation).where(ApplicationPreparation.job_id == job.record_id))
    if existing:
        return existing
    start = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    count = db.scalar(select(func.count()).select_from(ApplicationPreparation).where(ApplicationPreparation.prepared_at >= start))
    if count >= daily_target():
        raise ValueError('Daily preparation target reached')
    resume, letter, answers, missing = make_draft(job, profile, score)
    row = ApplicationPreparation(job_id=job.record_id, score=score, resume_draft=resume, cover_letter=letter,
        answers=answers, missing=missing, status='PREPARATION_PENDING' if missing else 'READY_FOR_REVIEW')
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def serialize(row):
    return {'id': row.id, 'job_id': row.job_id, 'status': row.status, 'score': row.score,
        'resume_draft': row.resume_draft, 'cover_letter': row.cover_letter, 'answers': row.answers,
        'missing': row.missing, 'prepared_at': row.prepared_at, 'approved_at': row.approved_at}
