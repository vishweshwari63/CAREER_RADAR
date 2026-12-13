"""Phase 8 — Opportunity Verification Pipeline FastAPI Endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session, selectinload

from backend.app.core.database import get_db
from backend.app.models.models import Company, Job, LinkedInOpportunity, VerificationHistory
from backend.app.scraper.company_monitor import resolve_company_monitoring_status
from backend.app.verification.service import (
    compute_job_verification_snapshot,
    compute_linkedin_verification_snapshot,
    compute_verification_stats,
    retry_failed_verifications,
    verify_job_record,
    verify_linkedin_record,
)
from backend.app.verification.url_resolver import resolve_application_url

router = APIRouter(
    prefix="/api/verification",
    tags=["Verification"],
)


class ResolveUrlRequest(BaseModel):
    source_url: str | None = None
    application_url: str | None = None
    company_website: str | None = None
    company_career_url: str | None = None
    follow_live_redirects: bool = False


class VerifyRecordRequest(BaseModel):
    live_check: bool = False
    persist: bool = True


class RetryFailedRequest(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)
    live_check: bool = False
    persist: bool = True


@router.get("/stats")
def get_verification_stats(db: Session = Depends(get_db)):
    return compute_verification_stats(db)


@router.post("/resolve-url")
async def resolve_url_preview(payload: ResolveUrlRequest):
    return await resolve_application_url(
        payload.source_url,
        application_url=payload.application_url,
        company_website=payload.company_website,
        company_career_url=payload.company_career_url,
        follow_live_redirects=payload.follow_live_redirects,
    )


@router.get("/opportunities")
def list_verification_opportunities(
    source_type_group: str = Query("all", pattern="^(all|jobs|linkedin)$"),
    verification_status: str | None = None,
    source_category: str | None = None,
    application_availability: str | None = None,
    min_confidence: int | None = Query(default=None, ge=0, le=100),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    items: list[dict] = []

    if source_type_group in {"all", "jobs"}:
        jobs = db.scalars(
            select(Job)
            .options(selectinload(Job.company), selectinload(Job.sources), selectinload(Job.skills))
            .order_by(Job.record_id)
        ).all()
        for job in jobs:
            snap = compute_job_verification_snapshot(job)
            items.append({
                "target_type": "JOB",
                "target_id": job.record_id,
                "company_name": job.company.name if job.company else None,
                "job_title": job.job_title,
                "last_verified_at": job.last_verified_at,
                **snap,
            })

    if source_type_group in {"all", "linkedin"}:
        try:
            li_rows = db.scalars(
                select(LinkedInOpportunity)
                .options(selectinload(LinkedInOpportunity.matched_company))
                .order_by(LinkedInOpportunity.id)
            ).all()
        except (OperationalError, ProgrammingError):
            db.rollback()
            li_rows = []
        for row in li_rows:
            snap = compute_linkedin_verification_snapshot(row)
            items.append({
                "target_type": "LINKEDIN_OPPORTUNITY",
                "target_id": str(row.id),
                "company_name": row.company_name,
                "job_title": row.job_title,
                "last_verified_at": row.updated_at,
                **snap,
            })

    filtered = []
    for item in items:
        if verification_status and item["verification_status"] != verification_status.upper():
            continue
        if source_category and item["source_category"] != source_category.upper():
            continue
        if application_availability and item["application_availability"] != application_availability.upper():
            continue
        if min_confidence is not None and (item["verification_confidence"] or 0) < min_confidence:
            continue
        filtered.append(item)

    total = len(filtered)
    page = filtered[offset : offset + limit]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "count": len(page),
        "results": page,
    }


@router.post("/jobs/{record_id}/verify")
async def verify_single_job(
    record_id: str,
    payload: VerifyRecordRequest,
    db: Session = Depends(get_db),
):
    job = db.scalar(
        select(Job)
        .options(selectinload(Job.company), selectinload(Job.sources), selectinload(Job.skills))
        .where(Job.record_id == record_id)
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return await verify_job_record(
        db,
        job,
        live_check=payload.live_check,
        persist=payload.persist,
    )


@router.post("/linkedin/{opp_id}/verify")
async def verify_single_linkedin(
    opp_id: int,
    payload: VerifyRecordRequest,
    db: Session = Depends(get_db),
):
    item = db.scalar(
        select(LinkedInOpportunity)
        .options(selectinload(LinkedInOpportunity.matched_company))
        .where(LinkedInOpportunity.id == opp_id)
    )
    if item is None:
        raise HTTPException(status_code=404, detail="LinkedIn opportunity not found")
    return await verify_linkedin_record(
        db,
        item,
        live_check=payload.live_check,
        persist=payload.persist,
    )


@router.post("/retry-failed")
async def retry_failed(
    payload: RetryFailedRequest,
    db: Session = Depends(get_db),
):
    return await retry_failed_verifications(
        db,
        limit=payload.limit,
        live_check=payload.live_check,
        persist=payload.persist,
    )


@router.get("/history")
def get_verification_history(
    target_type: str | None = None,
    target_id: str | None = None,
    verification_status: str | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    try:
        query = select(VerificationHistory).order_by(
            desc(VerificationHistory.checked_at),
            desc(VerificationHistory.id),
        )
        if target_type:
            query = query.where(VerificationHistory.target_type == target_type.upper())
        if target_id:
            query = query.where(VerificationHistory.target_id == target_id)
        if verification_status:
            query = query.where(VerificationHistory.verification_status == verification_status.upper())

        all_rows = db.scalars(query).all()
        page = all_rows[offset : offset + limit]
        return {
            "table_ready": True,
            "total": len(all_rows),
            "limit": limit,
            "offset": offset,
            "count": len(page),
            "results": [
                {
                    "id": r.id,
                    "target_type": r.target_type,
                    "target_id": r.target_id,
                    "verification_status": r.verification_status,
                    "previous_status": r.previous_status,
                    "source_category": r.source_category,
                    "application_availability": r.application_availability,
                    "original_source_url": r.original_source_url,
                    "resolved_application_url": r.resolved_application_url,
                    "ats_platform": r.ats_platform,
                    "confidence_score": r.confidence_score,
                    "confidence_evidence": r.confidence_evidence or [],
                    "http_status": r.http_status,
                    "retry_count": r.retry_count,
                    "error_detail": r.error_detail,
                    "reason": r.reason,
                    "checked_at": r.checked_at,
                }
                for r in page
            ],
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


@router.get("/companies/status")
def list_company_monitoring_statuses(
    monitoring_status: str | None = None,
    search: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    companies = db.scalars(select(Company).order_by(Company.id)).all()
    jobs = db.scalars(select(Job)).all()

    active_counts: dict[int, int] = {}
    for job in jobs:
        if not job.is_expired and not job.is_duplicate:
            active_counts[job.company_id] = active_counts.get(job.company_id, 0) + 1

    rows = []
    for comp in companies:
        active_count = active_counts.get(comp.id, 0)
        m_status = resolve_company_monitoring_status(comp, active_job_count=active_count)
        if monitoring_status and m_status != monitoring_status.upper():
            continue
        if search and search.strip() and search.strip().lower() not in (comp.name or "").lower():
            continue
        rows.append({
            "id": comp.id,
            "name": comp.name,
            "city": comp.city,
            "website": comp.website,
            "career_url": comp.career_url,
            "ats_platform": comp.ats_platform,
            "verification_status": comp.verification_status,
            "career_monitoring_status": m_status,
            "last_scan_status": comp.last_scan_status,
            "monitoring_enabled": comp.monitoring_enabled,
            "active_job_count": active_count,
            "last_scanned_at": comp.last_scanned_at,
            "next_scan_at": comp.next_scan_at,
        })

    total = len(rows)
    page = rows[offset : offset + limit]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "count": len(page),
        "results": page,
    }
