from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session
from backend.app.core.database import get_db
from backend.app.models.worker_execution import WorkerExecution, WorkerHeartbeat

router = APIRouter(prefix='/api/personal-agent/worker', tags=['Personal Worker'])


@router.get('/health')
def worker_health(db: Session = Depends(get_db)):
    row = db.get(WorkerHeartbeat, 'personal')
    stamp = row.last_seen_at if row else None
    if stamp and stamp.tzinfo is None: stamp = stamp.replace(tzinfo=timezone.utc)
    live = bool(row and row.state == 'RUNNING' and stamp and datetime.now(timezone.utc) - stamp < timedelta(minutes=10))
    return {'running': live, 'state': 'RUNNING' if live else 'STALE' if row and row.state == 'RUNNING' else row.state if row else 'NEVER_STARTED',
            'started_at': row.started_at if row else None, 'last_seen_at': stamp}


@router.get('/executions')
def worker_executions(limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)):
    rows = db.scalars(select(WorkerExecution).order_by(WorkerExecution.started_at.desc()).limit(limit)).all()
    return {'results': [{'slot_key': r.slot_key, 'task': r.task, 'status': r.status, 'attempts': r.attempts,
        'started_at': r.started_at, 'completed_at': r.completed_at, 'next_retry_at': r.next_retry_at,
        'details': r.details} for r in rows]}
