from datetime import datetime, timezone
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.models.models import JobApplication

router = APIRouter(prefix="/api/applications", tags=["Applications"])

ALLOWED_STATUSES = (
    "SAVED",
    "APPLIED",
    "INTERVIEW",
    "OFFER",
    "REJECTED",
    "WITHDRAWN",
)


class ApplicationActionRequest(BaseModel):
    application_key: str | None = None
    record_id: str | None = None
    company_id: int | None = None
    company_name: str | None = None
    job_title: str = Field(..., min_length=1, max_length=500)
    city: str | None = None
    opportunity_type: str | None = None
    eligibility_status: str | None = None
    job_url: str | None = None
    application_url: str | None = None
    notes: str | None = None


class ApplicationUpdateRequest(BaseModel):
    status: Literal["SAVED", "APPLIED", "INTERVIEW", "OFFER", "REJECTED", "WITHDRAWN"] | None = None
    notes: str | None = None


def build_application_key(payload: ApplicationActionRequest) -> str:
    if payload.application_key and payload.application_key.strip():
        return payload.application_key.strip()[:255]
    if payload.record_id and payload.record_id.strip():
        return f"job:{payload.record_id.strip()}"[:255]
    raw_url = (payload.application_url or payload.job_url or "").strip().lower().rstrip("/")
    if raw_url:
        return f"url:{raw_url}"[:255]
    slug = re.sub(
        r"[^a-z0-9]+",
        "-",
        f"{payload.company_name or 'company'}-{payload.job_title}".lower(),
    ).strip("-")
    return f"role:{slug}"[:255]


def serialize_application(app: JobApplication) -> dict:
    return {
        "id": app.id,
        "application_key": app.application_key,
        "record_id": app.record_id,
        "company_id": app.company_id,
        "company_name": app.company_name,
        "job_title": app.job_title,
        "city": app.city,
        "opportunity_type": app.opportunity_type,
        "eligibility_status": app.eligibility_status,
        "job_url": app.job_url,
        "application_url": app.application_url,
        "status": app.status,
        "notes": app.notes,
        "saved_at": app.saved_at,
        "applied_at": app.applied_at,
        "created_at": app.created_at,
        "updated_at": app.updated_at,
    }


def _upsert_application(
    db: Session,
    payload: ApplicationActionRequest,
    target_status: str,
) -> JobApplication:
    app_key = build_application_key(payload)
    now = datetime.now(timezone.utc)

    existing = db.scalar(
        select(JobApplication).where(JobApplication.application_key == app_key)
    )
    if existing is None:
        record = JobApplication(
            application_key=app_key,
            record_id=payload.record_id,
            company_id=payload.company_id,
            company_name=payload.company_name,
            job_title=payload.job_title,
            city=payload.city,
            opportunity_type=payload.opportunity_type,
            eligibility_status=payload.eligibility_status,
            job_url=payload.job_url,
            application_url=payload.application_url or payload.job_url,
            status=target_status,
            notes=payload.notes,
            saved_at=now,
            applied_at=now if target_status == "APPLIED" else None,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return record

    if payload.record_id and not existing.record_id:
        existing.record_id = payload.record_id
    if payload.company_id and not existing.company_id:
        existing.company_id = payload.company_id
    if payload.company_name:
        existing.company_name = payload.company_name
    if payload.city:
        existing.city = payload.city
    if payload.opportunity_type:
        existing.opportunity_type = payload.opportunity_type
    if payload.eligibility_status:
        existing.eligibility_status = payload.eligibility_status
    if payload.job_url:
        existing.job_url = payload.job_url
    if payload.application_url:
        existing.application_url = payload.application_url
    if payload.notes is not None:
        existing.notes = payload.notes

    if target_status == "APPLIED":
        existing.status = "APPLIED"
        existing.applied_at = existing.applied_at or now
    elif existing.status not in {"APPLIED", "INTERVIEW", "OFFER"}:
        existing.status = target_status

    db.commit()
    db.refresh(existing)
    return existing


@router.get("")
def list_applications(
    status: str | None = None,
    db: Session = Depends(get_db),
):
    try:
        query = select(JobApplication).order_by(JobApplication.updated_at.desc())
        if status:
            query = query.where(JobApplication.status == status.upper())
        items = db.scalars(query).all()
        return {
            "table_ready": True,
            "total": len(items),
            "results": [serialize_application(item) for item in items],
        }
    except (ProgrammingError, OperationalError):
        db.rollback()
        return {
            "table_ready": False,
            "migration_required": "python migrate_application_tracker.py",
            "total": 0,
            "results": [],
        }


@router.post("/save")
def save_job(
    payload: ApplicationActionRequest,
    db: Session = Depends(get_db),
):
    try:
        record = _upsert_application(db, payload, "SAVED")
        return {
            "saved": True,
            "application": serialize_application(record),
        }
    except (ProgrammingError, OperationalError):
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Application tracker table is not migrated yet. Run migrate_application_tracker.py.",
        )


@router.post("/apply")
def apply_job(
    payload: ApplicationActionRequest,
    db: Session = Depends(get_db),
):
    try:
        record = _upsert_application(db, payload, "APPLIED")
        return {
            "applied": True,
            "application": serialize_application(record),
        }
    except (ProgrammingError, OperationalError):
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Application tracker table is not migrated yet. Run migrate_application_tracker.py.",
        )


@router.patch("/{application_id}")
def update_application(
    application_id: int,
    payload: ApplicationUpdateRequest,
    db: Session = Depends(get_db),
):
    try:
        record = db.get(JobApplication, application_id)
    except (ProgrammingError, OperationalError):
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Application tracker table is not migrated yet. Run migrate_application_tracker.py.",
        )

    if record is None:
        raise HTTPException(status_code=404, detail="Tracked application not found")

    if payload.status is not None:
        record.status = payload.status
        if payload.status == "APPLIED" and record.applied_at is None:
            record.applied_at = datetime.now(timezone.utc)
    if payload.notes is not None:
        record.notes = payload.notes

    db.commit()
    db.refresh(record)
    return {"application": serialize_application(record)}


@router.delete("/{application_id}")
def delete_application(
    application_id: int,
    db: Session = Depends(get_db),
):
    try:
        record = db.get(JobApplication, application_id)
    except (ProgrammingError, OperationalError):
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Application tracker table is not migrated yet. Run migrate_application_tracker.py.",
        )

    if record is None:
        raise HTTPException(status_code=404, detail="Tracked application not found")

    db.delete(record)
    db.commit()
    return {"deleted": True, "id": application_id}
