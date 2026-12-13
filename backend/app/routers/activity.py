from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.models.models import ScanHistory

router = APIRouter(
    prefix="/api/activity",
    tags=["Activity"]
)


@router.get("")
def get_activity(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db)
):
    total = db.scalar(
        select(func.count()).select_from(ScanHistory)
    ) or 0

    statement = (
        select(ScanHistory)
        .order_by(ScanHistory.started_at.desc())
        .offset(offset)
        .limit(limit)
    )

    scans = db.scalars(statement).all()

    results = [
        {
            "id": scan.id,
            "scan_type": scan.scan_type,
            "status": scan.status,
            "records_discovered": scan.records_discovered,
            "records_saved": scan.records_saved,
            "records_failed": scan.records_failed,
            "started_at": scan.started_at,
            "completed_at": scan.completed_at
        }
        for scan in scans
    ]

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "count": len(results),
        "results": results
    }