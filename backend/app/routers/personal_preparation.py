from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.linkedin_intel.live_jobs_feed import job_feed_state
from backend.app.models.models import Job
from backend.app.models.application_preparation import ApplicationPreparation
from backend.app.matching.profile import load_candidate_profile
from backend.app.matching.personal_scoring import ScoreWeights
from backend.app.services.personal_preparation import job_score, suitable, prepare, serialize

router = APIRouter(prefix='/api/personal-agent', tags=['Personal Job Agent'])


class PreparationRequest(BaseModel):
    weights: ScoreWeights | None = None


class DraftUpdate(BaseModel):
    resume_draft: str | None = Field(default=None, max_length=100000)
    cover_letter: str | None = Field(default=None, max_length=30000)
    answers: dict[str, str] | None = None


@router.get('/recommendations')
def recommendations(limit: int = Query(default=10, ge=1, le=100), live_only: bool = False, db: Session = Depends(get_db)):
    profile = load_candidate_profile()
    query = select(Job).where(Job.is_expired.is_(False), Job.is_duplicate.is_(False))
    if live_only:
        query = query.where(Job.record_id.in_(job_feed_state()[1]))
    jobs = db.scalars(query
                      .order_by(Job.first_discovered_at.desc()).limit(1000)).all()
    results = []
    for job in jobs:
        score = job_score(db, job, profile)
        if suitable(score):
            results.append({'job_id': job.record_id, 'title': job.job_title,
                            'company': job.company.name, 'location': job.location, 'source': job.source_type, 'score': score})
    results.sort(key=lambda row: row['score']['total'], reverse=True)
    return {'results': results[:limit], 'scanned': len(jobs)}


@router.get('/jobs/{job_id}/details')
def job_details(job_id: str, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if not job: raise HTTPException(404, 'Job not found')
    score = job_score(db, job, load_candidate_profile())
    return {'job_id': job.record_id, 'title': job.job_title, 'company': job.company.name,
            'description': job.description, 'application_url': score['application_url'],
            'experience': job.experience_min_months, 'location': job.location, 'score': score}


@router.post('/jobs/{job_id}/score')
def score_one(job_id: str, payload: PreparationRequest, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if not job: raise HTTPException(404, 'Job not found')
    return job_score(db, job, load_candidate_profile(), payload.weights)


@router.post('/jobs/{job_id}/prepare')
def prepare_one(job_id: str, payload: PreparationRequest, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if not job: raise HTTPException(404, 'Job not found')
    try:
        return serialize(prepare(db, job, payload.weights))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get('/preparations')
def list_preparations(db: Session = Depends(get_db)):
    rows = db.scalars(select(ApplicationPreparation).order_by(ApplicationPreparation.prepared_at.desc())).all()
    results = []
    for row in rows:
        job = db.get(Job, row.job_id)
        results.append({**serialize(row), 'job_title': job.job_title if job else None,
            'company': job.company.name if job else None, 'location': job.location if job else None})
    return {'results': results}


@router.get('/preparations/{preparation_id}')
def get_preparation(preparation_id: int, db: Session = Depends(get_db)):
    row = db.get(ApplicationPreparation, preparation_id)
    if not row: raise HTTPException(404, 'Preparation not found')
    return serialize(row)


@router.post('/preparations/{preparation_id}/refresh')
def refresh_preparation(preparation_id: int, db: Session = Depends(get_db)):
    from backend.app.services.personal_preparation import make_draft
    row = db.get(ApplicationPreparation, preparation_id)
    if not row: raise HTTPException(404, 'Preparation not found')
    if row.status not in ('PREPARATION_PENDING', 'READY_FOR_REVIEW', 'NEEDS_REVIEW'): raise HTTPException(409, 'Protected draft is preserved')
    job = db.get(Job, row.job_id)
    if not job: raise HTTPException(404, 'Job not found')
    profile = load_candidate_profile()
    score = job_score(db, job, profile, ScoreWeights.model_validate(row.score['weights']))
    if not suitable(score): raise HTTPException(409, 'Job is no longer suitable')
    row.resume_draft, row.cover_letter, row.answers, row.missing = make_draft(job, profile, score)
    row.score = score
    row.status = 'PREPARATION_PENDING' if row.missing else 'READY_FOR_REVIEW'
    db.commit()
    return serialize(row)


@router.patch('/preparations/{preparation_id}')
def edit_preparation(preparation_id: int, payload: DraftUpdate, db: Session = Depends(get_db)):
    row = db.get(ApplicationPreparation, preparation_id)
    if not row: raise HTTPException(404, 'Preparation not found')
    if row.status != 'READY_FOR_REVIEW': raise HTTPException(409, 'Only ready drafts can be edited')
    for key, value in payload.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(row, key, value)
    if not (row.resume_draft or '').strip():
        db.rollback()
        raise HTTPException(422, 'Resume draft is required')
    db.commit()
    return serialize(row)


@router.post('/preparations/{preparation_id}/approve')
def approve_preparation(preparation_id: int, db: Session = Depends(get_db)):
    row = db.get(ApplicationPreparation, preparation_id)
    if not row: raise HTTPException(404, 'Preparation not found')
    if row.status == 'APPROVED': return serialize(row)
    if row.status != 'READY_FOR_REVIEW' or row.missing:
        raise HTTPException(409, 'Complete missing information first')
    job = db.get(Job, row.job_id)
    if not job or not suitable(job_score(db, job, load_candidate_profile(), ScoreWeights.model_validate(row.score['weights']))):
        raise HTTPException(409, 'Job is no longer suitable')
    row.status = 'APPROVED'
    row.approved_at = datetime.now(timezone.utc)
    db.commit()
    return serialize(row)
