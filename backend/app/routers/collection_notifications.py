"""API endpoints for automated ATS collection monitoring and Gmail Notification Outbox."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session, selectinload

from backend.app.core.database import get_db
from backend.app.models.models import Job, NotificationOutbox
from backend.app.scraper.ats_collection_engine import (
    ATSCollectionEngine,
    REPORT_FILE,
    get_latest_collection_status,
)
from backend.app.services.notification_service import (
    get_notification_summary,
    process_pending_notifications,
)

collection_router = APIRouter(
    prefix="/api/collection",
    tags=["Collection"],
)

notifications_router = APIRouter(
    prefix="/api/notifications",
    tags=["Notifications"],
)


class TriggerCollectionRequest(BaseModel):
    verify_live_urls: bool = False
    notify_on_updates: bool = False
    write_json_artifacts: bool = True


class ProcessNotificationsRequest(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)


def _serialize_outbox_item(item: NotificationOutbox) -> dict:
    job = item.job
    return {
        "id": item.id,
        "job_record_id": item.job_record_id,
        "job_title": job.job_title if job else None,
        "company_name": job.company.name if (job and job.company) else None,
        "notification_type": item.notification_type,
        "delivery_status": item.delivery_status,
        "attempts": item.attempts,
        "sent_at": item.sent_at,
        "next_retry_at": item.next_retry_at,
        "error_message": item.error_message,
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


def _query_outbox(
    db: Session,
    *,
    delivery_status: str | None = None,
    notification_type: str | None = None,
    limit: int = 25,
    offset: int = 0,
) -> dict:
    try:
        query = (
            select(NotificationOutbox)
            .options(selectinload(NotificationOutbox.job).selectinload(Job.company))
            .order_by(desc(NotificationOutbox.created_at), desc(NotificationOutbox.id))
        )
        if delivery_status:
            query = query.where(NotificationOutbox.delivery_status == delivery_status.upper())
        if notification_type:
            query = query.where(NotificationOutbox.notification_type == notification_type.upper())

        rows = db.scalars(query).all()
        page = rows[offset : offset + limit]
        return {
            "table_ready": True,
            "total": len(rows),
            "limit": limit,
            "offset": offset,
            "count": len(page),
            "results": [_serialize_outbox_item(r) for r in page],
        }
    except (OperationalError, ProgrammingError):
        db.rollback()
        return {
            "table_ready": False,
            "total": 0,
            "limit": limit,
            "offset": offset,
            "count": 0,
            "results": [],
        }


@collection_router.get("/status")
def collection_status(db: Session = Depends(get_db)):
    return get_latest_collection_status(db)


@collection_router.get("/report")
def collection_report():
    import json

    if not REPORT_FILE.exists():
        return {"status": "NO_COLLECTION_RUN_YET"}
    return json.loads(REPORT_FILE.read_text(encoding="utf-8"))


@collection_router.post("/run")
async def trigger_ats_collection(
    payload: TriggerCollectionRequest,
    db: Session = Depends(get_db),
):
    engine = ATSCollectionEngine()
    return await engine.run(
        db=db,
        persist_to_db=True,
        write_json_artifacts=payload.write_json_artifacts,
        verify_live_urls=payload.verify_live_urls,
        notify_on_updates=payload.notify_on_updates,
    )


@notifications_router.get("/status")
def notifications_status(db: Session = Depends(get_db)):
    return get_notification_summary(db)


@notifications_router.get("")
def list_notifications(
    delivery_status: str | None = None,
    notification_type: str | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    return _query_outbox(
        db,
        delivery_status=delivery_status,
        notification_type=notification_type,
        limit=limit,
        offset=offset,
    )


@notifications_router.get("/pending")
def list_pending_notifications(
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    return _query_outbox(db, delivery_status="PENDING", limit=limit, offset=offset)


@notifications_router.get("/failed")
def list_failed_notifications(
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    return _query_outbox(db, delivery_status="FAILED", limit=limit, offset=offset)


@notifications_router.post("/process")
async def trigger_pending_notifications(
    payload: ProcessNotificationsRequest,
    db: Session = Depends(get_db),
):
    return await process_pending_notifications(
        db,
        limit=payload.limit,
        include_failed_retries=False,
    )


@notifications_router.post("/retry")
async def trigger_retry_failed_notifications(
    payload: ProcessNotificationsRequest,
    db: Session = Depends(get_db),
):
    return await process_pending_notifications(
        db,
        limit=payload.limit,
        include_failed_retries=True,
    )
