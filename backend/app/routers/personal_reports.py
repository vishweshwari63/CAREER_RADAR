from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.models.personal_report import PersonalReport
from backend.app.services.personal_reporting import generate_report, reports_directory

router = APIRouter(prefix='/api/personal-agent/reports', tags=['Personal Job Reports'])


class ReportRequest(BaseModel):
    period: Literal['Morning', 'Evening', 'Manual'] = 'Manual'


def serialize_report(row):
    return {'id': row.id, 'period': row.period, 'filename': row.filename,
            'generated_at': row.generated_at, 'cutoff_at': row.cutoff_at,
            'download_url': f'/api/personal-agent/reports/{row.id}/download'}


@router.post('')
def create_report(payload: ReportRequest = ReportRequest(), db: Session = Depends(get_db)):
    return serialize_report(generate_report(db, payload.period))


@router.get('')
def list_reports(db: Session = Depends(get_db)):
    rows = db.scalars(select(PersonalReport).order_by(PersonalReport.generated_at.desc())).all()
    return {'results': [serialize_report(row) for row in rows]}


@router.get('/{report_id}/download')
def download_report(report_id: int, db: Session = Depends(get_db)):
    row = db.get(PersonalReport, report_id)
    if not row: raise HTTPException(404, 'Report not found')
    directory = reports_directory()
    path = (directory / row.filename).resolve()
    if path.parent != directory or path.suffix.lower() != '.xlsx' or not path.is_file():
        raise HTTPException(404, 'Report file not found')
    return FileResponse(path, filename=row.filename,
                        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
