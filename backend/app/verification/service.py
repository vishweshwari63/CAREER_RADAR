"""Orchestration service for Opportunity Verification Pipeline (Jobs, LinkedIn, Companies)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import desc, select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from backend.app.discovery.company_discovery import normalize_company_name
from backend.app.linkedin_intel.validator import _parse_deadline_expired
from backend.app.models.models import Company, Job, LinkedInOpportunity, VerificationHistory
from backend.app.scraper.company_monitor import resolve_company_monitoring_status
from backend.app.verification.confidence import compute_verification_confidence
from backend.app.verification.data_validator import validate_job_metadata
from backend.app.verification.duplicate_detector import detect_opportunity_duplicates
from backend.app.verification.source_classifier import classify_source_url
from backend.app.verification.status_evaluator import evaluate_verification_status
from backend.app.verification.url_resolver import resolve_application_url

_RETRYABLE_STATUSES = {"ACCESS_RESTRICTED", "NEEDS_VERIFICATION", "INVALID_URL"}


def _map_job_legacy_verification_status(job: Job) -> str:
    pub = (job.publication_status or "").upper()
    rev = (job.review_status or "").upper()
    if job.is_expired or pub == "EXPIRED":
        return "EXPIRED"
    if pub in {"CLOSED", "EXPIRED_OR_CLOSED"} or rev == "CLOSED":
        return "CLOSED"
    if rev == "ACCESS_RESTRICTED" or pub == "ACCESS_RESTRICTED":
        return "ACCESS_RESTRICTED"
    if rev == "INVALID_URL":
        return "INVALID_URL"
    if pub in {"VERIFIED_ACTIVE", "VERIFIED", "ACTIVE"} or rev == "APPROVED":
        return "VERIFIED"
    if rev in {"MANUAL_REVIEW", "PENDING_VERIFICATION"}:
        return "NEEDS_VERIFICATION"
    return "UNVERIFIED"


def _latest_history_map(
    db: Session,
    target_type: str,
) -> tuple[dict[str, VerificationHistory], bool]:
    try:
        rows = db.scalars(
            select(VerificationHistory)
            .where(VerificationHistory.target_type == target_type)
            .order_by(desc(VerificationHistory.checked_at), desc(VerificationHistory.id))
        ).all()
        latest: dict[str, VerificationHistory] = {}
        for row in rows:
            if row.target_id not in latest:
                latest[row.target_id] = row
        return latest, True
    except (OperationalError, ProgrammingError):
        db.rollback()
        return {}, False


def _record_history(
    db: Session,
    *,
    target_type: str,
    target_id: str,
    verification_status: str,
    previous_status: str | None,
    source_category: str,
    application_availability: str,
    original_source_url: str | None,
    resolved_application_url: str | None,
    ats_platform: str | None,
    confidence_score: int,
    confidence_evidence: list[dict[str, Any]],
    http_status: int | None,
    retry_count: int,
    error_detail: str | None,
    reason: str | None,
) -> VerificationHistory | None:
    try:
        entry = VerificationHistory(
            target_type=target_type,
            target_id=target_id,
            verification_status=verification_status,
            previous_status=previous_status,
            source_category=source_category,
            application_availability=application_availability,
            original_source_url=original_source_url,
            resolved_application_url=resolved_application_url,
            ats_platform=ats_platform,
            confidence_score=confidence_score,
            confidence_evidence=confidence_evidence,
            http_status=http_status,
            retry_count=retry_count,
            error_detail=error_detail,
            reason=reason,
            checked_at=datetime.now(timezone.utc),
        )
        db.add(entry)
        db.flush()
        return entry
    except (OperationalError, ProgrammingError):
        db.rollback()
        return None


def compute_job_verification_snapshot(
    job: Job,
    *,
    latest_history: VerificationHistory | None = None,
) -> dict[str, Any]:
    """Build non-mutating verification metadata for a Job record."""
    company = job.company
    raw_source_url = job.source_url or (job.sources[0].source_url if job.sources else None)
    raw_app_url = job.application_url

    src_cls = classify_source_url(
        raw_app_url or raw_source_url,
        company_website=company.website if company else None,
        company_career_url=company.career_url if company else None,
    )
    resolved_app = (
        latest_history.resolved_application_url
        if latest_history and latest_history.resolved_application_url
        else (src_cls["cleaned_url"] if raw_app_url and src_cls["can_be_official_application_url"] else None)
    )
    verif_status = (
        latest_history.verification_status
        if latest_history
        else _map_job_legacy_verification_status(job)
    )

    if verif_status in {"EXPIRED", "CLOSED"}:
        availability = "CLOSED_OR_EXPIRED"
    elif verif_status == "ACCESS_RESTRICTED":
        availability = "ACCESS_RESTRICTED"
    elif verif_status == "INVALID_URL" and not (company and company.career_url):
        availability = "UNAVAILABLE"
    elif resolved_app and src_cls["can_be_official_application_url"]:
        availability = "DIRECT_APPLICATION_OPEN"
    elif company and company.career_url:
        availability = "CAREER_PAGE_ONLY"
    else:
        availability = "UNAVAILABLE"

    employer_verified = bool(
        company and company.verification_status == "CAREER_PAGE_FOUND" and company.career_url
    )
    meta_val = validate_job_metadata(
        company_name=company.name if company else None,
        job_title=job.job_title,
        location=job.location or (company.city if company else None),
        employment_type=job.employment_type or job.opportunity_type,
        experience_text=job.original_experience_text,
        experience_min_months=job.experience_min_months,
        experience_max_months=job.experience_max_months,
        experience_level=job.experience_level,
        graduation_years=job.graduation_years,
        salary_text=job.salary_text,
        skills=[s.skill_name for s in job.skills] if job.skills else (job.technologies or []),
        description=job.description,
        application_url=resolved_app,
        company_industry=company.industry if company else None,
        verification_status=verif_status,
        source_category=src_cls["source_category"],
        application_availability=availability,
    )
    conf = compute_verification_confidence(
        source_category=src_cls["source_category"],
        ats_platform=job.ats_platform or src_cls["ats_platform"] or (company.ats_platform if company else None),
        verification_status=verif_status,
        application_availability=availability,
        employer_verified=employer_verified,
        metadata_validation=meta_val,
    )
    return {
        "verification_status": verif_status,
        "source_category": latest_history.source_category if latest_history else src_cls["source_category"],
        "application_availability": latest_history.application_availability if latest_history else availability,
        "has_valid_application_destination": availability in {"DIRECT_APPLICATION_OPEN", "CAREER_PAGE_ONLY"} and verif_status not in {"EXPIRED", "CLOSED", "INVALID_URL"},
        "original_source_url": raw_source_url,
        "resolved_application_url": resolved_app,
        "company_career_url": company.career_url if company else None,
        "verification_confidence": latest_history.confidence_score if latest_history else conf["score"],
        "verification_evidence": latest_history.confidence_evidence if latest_history and latest_history.confidence_evidence else conf["evidence"],
        "confidence_disclaimer": conf["disclaimer"],
        "verification_reason": (latest_history.reason if latest_history else None) or src_cls["reason"],
        "retry_count": latest_history.retry_count if latest_history else 0,
        "validation_axes": meta_val["axes"],
    }


def compute_linkedin_verification_snapshot(
    item: LinkedInOpportunity,
    *,
    latest_history: VerificationHistory | None = None,
) -> dict[str, Any]:
    """Build non-mutating verification metadata for a LinkedInOpportunity record."""
    company = item.matched_company
    src_cls = classify_source_url(
        item.application_url or item.source_url,
        company_website=item.official_website_url or (company.website if company else None),
        company_career_url=item.career_page_url or (company.career_url if company else None),
    )
    resolved_app = (
        latest_history.resolved_application_url
        if latest_history and latest_history.resolved_application_url
        else (src_cls["cleaned_url"] if item.application_url and src_cls["can_be_official_application_url"] else None)
    )

    if latest_history:
        verif_status = latest_history.verification_status
    elif item.is_expired or (item.verification_status or "").upper() == "EXPIRED":
        verif_status = "EXPIRED"
    elif (item.verification_status or "").upper() == "VERIFIED":
        verif_status = "VERIFIED"
    elif (item.verification_status or "").upper() == "ACCESS_RESTRICTED":
        verif_status = "ACCESS_RESTRICTED"
    else:
        verif_status = "NEEDS_VERIFICATION"

    career_url = item.career_page_url or (company.career_url if company else None)
    if verif_status in {"EXPIRED", "CLOSED"}:
        availability = "CLOSED_OR_EXPIRED"
    elif verif_status == "ACCESS_RESTRICTED":
        availability = "ACCESS_RESTRICTED"
    elif resolved_app and src_cls["can_be_official_application_url"]:
        availability = "DIRECT_APPLICATION_OPEN"
    elif career_url:
        availability = "CAREER_PAGE_ONLY"
    else:
        availability = "UNAVAILABLE"

    meta_val = validate_job_metadata(
        company_name=item.company_name,
        job_title=item.job_title,
        location=item.location,
        experience_text=item.experience_requirement,
        graduation_years=item.graduation_year_eligibility,
        salary_text=item.salary,
        skills=item.required_skills or [],
        description=item.raw_text,
        application_url=resolved_app,
        posted_date=item.posted_date,
        deadline=item.deadline,
        verification_status=verif_status,
        source_category=src_cls["source_category"],
        application_availability=availability,
    )
    conf = compute_verification_confidence(
        source_category=src_cls["source_category"],
        ats_platform=src_cls["ats_platform"],
        verification_status=verif_status,
        application_availability=availability,
        employer_verified=bool(item.employer_verified),
        metadata_validation=meta_val,
    )
    return {
        "verification_status": verif_status,
        "source_category": latest_history.source_category if latest_history else src_cls["source_category"],
        "application_availability": latest_history.application_availability if latest_history else availability,
        "has_valid_application_destination": availability in {"DIRECT_APPLICATION_OPEN", "CAREER_PAGE_ONLY"} and verif_status not in {"EXPIRED", "CLOSED", "INVALID_URL"},
        "original_source_url": item.source_url,
        "resolved_application_url": resolved_app,
        "company_career_url": career_url,
        "verification_confidence": latest_history.confidence_score if latest_history else conf["score"],
        "verification_evidence": latest_history.confidence_evidence if latest_history and latest_history.confidence_evidence else conf["evidence"],
        "confidence_disclaimer": conf["disclaimer"],
        "verification_reason": (latest_history.reason if latest_history else None) or src_cls["reason"],
        "retry_count": latest_history.retry_count if latest_history else 0,
        "validation_axes": meta_val["axes"],
    }


async def verify_job_record(
    db: Session,
    job: Job,
    *,
    live_check: bool = True,
    persist: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Run the complete Verification Pipeline for a Job record without deleting or inventing fields."""
    company = job.company
    prev_status = _map_job_legacy_verification_status(job)
    latest_map, _ = _latest_history_map(db, "JOB")
    prev_hist = latest_map.get(job.record_id)
    prev_retry = prev_hist.retry_count if prev_hist else 0

    raw_src = job.source_url or (job.sources[0].source_url if job.sources else None)
    resolution = await resolve_application_url(
        raw_src,
        application_url=job.application_url,
        company_website=company.website if company else None,
        company_career_url=company.career_url if company else None,
        follow_live_redirects=live_check,
        transport=transport,
    )
    status_eval = evaluate_verification_status(
        resolution=resolution,
        job_title=job.job_title,
        has_company_career_url=bool(company and company.career_url),
        explicit_expired_flag=bool(job.is_expired),
        live_probed=live_check,
    )
    dup_info = detect_opportunity_duplicates(
        db,
        exclude_job_record_id=job.record_id,
        company_name=company.name if company else None,
        job_title=job.job_title,
        location=job.location or (company.city if company else None),
        source_url=resolution["original_source_url"],
        application_url=resolution["resolved_application_url"] or job.application_url,
    )

    employer_verified = bool(
        company and company.verification_status == "CAREER_PAGE_FOUND" and company.career_url
    )
    meta_val = validate_job_metadata(
        company_name=company.name if company else None,
        job_title=job.job_title,
        location=job.location or (company.city if company else None),
        employment_type=job.employment_type or job.opportunity_type,
        experience_text=job.original_experience_text,
        experience_min_months=job.experience_min_months,
        experience_max_months=job.experience_max_months,
        experience_level=job.experience_level,
        graduation_years=job.graduation_years,
        salary_text=job.salary_text,
        skills=[s.skill_name for s in job.skills] if job.skills else (job.technologies or []),
        description=job.description,
        application_url=resolution["resolved_application_url"],
        company_industry=company.industry if company else None,
        verification_status=status_eval["verification_status"],
        source_category=resolution["source_category"],
        application_availability=status_eval["application_availability"],
    )
    conf = compute_verification_confidence(
        source_category=resolution["source_category"],
        ats_platform=resolution["ats_platform"] or job.ats_platform,
        verification_status=status_eval["verification_status"],
        application_availability=status_eval["application_availability"],
        employer_verified=employer_verified,
        metadata_validation=meta_val,
    )

    new_retry = prev_retry + 1 if status_eval["retryable"] else 0

    if persist:
        # Preserve already verified non-expired application_url unless cleaned or missing
        if resolution["resolved_application_url"] and not job.application_url:
            job.application_url = resolution["resolved_application_url"]
        if resolution["ats_platform"] and not job.ats_platform:
            job.ats_platform = resolution["ats_platform"]
        # Preserve existing verified publication unless live probe explicitly observed EXPIRED/CLOSED/VERIFIED
        if not (job.publication_status in {"VERIFIED_ACTIVE", "VERIFIED"} and status_eval["verification_status"] == "ACCESS_RESTRICTED"):
            job.publication_status = status_eval["legacy_publication_status"]
            job.review_status = status_eval["legacy_review_status"]
        job.is_expired = status_eval["is_expired"]
        job.last_verified_at = datetime.now(timezone.utc)
        if dup_info["is_duplicate"] and not job.is_duplicate:
            job.is_duplicate = True
            job.duplicate_of = dup_info["duplicate_of"]

        _record_history(
            db,
            target_type="JOB",
            target_id=job.record_id,
            verification_status=status_eval["verification_status"],
            previous_status=prev_status,
            source_category=resolution["source_category"],
            application_availability=status_eval["application_availability"],
            original_source_url=resolution["original_source_url"],
            resolved_application_url=resolution["resolved_application_url"],
            ats_platform=resolution["ats_platform"] or job.ats_platform,
            confidence_score=conf["score"],
            confidence_evidence=conf["evidence"],
            http_status=resolution["http_status"],
            retry_count=new_retry,
            error_detail=resolution.get("resolution_error"),
            reason=status_eval["reason"],
        )
        db.commit()
        db.refresh(job)

    return {
        "target_type": "JOB",
        "target_id": job.record_id,
        "verification_status": status_eval["verification_status"],
        "previous_status": prev_status,
        "source_category": resolution["source_category"],
        "application_availability": status_eval["application_availability"],
        "has_valid_application_destination": status_eval["has_valid_application_destination"],
        "original_source_url": resolution["original_source_url"],
        "resolved_application_url": resolution["resolved_application_url"],
        "ats_platform": resolution["ats_platform"] or job.ats_platform,
        "http_status": resolution["http_status"],
        "retry_count": new_retry,
        "confidence": conf,
        "validation": meta_val,
        "duplicates": dup_info,
        "reason": status_eval["reason"],
    }


async def verify_linkedin_record(
    db: Session,
    item: LinkedInOpportunity,
    *,
    live_check: bool = True,
    persist: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Run the complete Verification Pipeline for a LinkedInOpportunity record safely."""
    company = item.matched_company
    if company is None and item.company_name:
        target = normalize_company_name(item.company_name)
        for c in db.scalars(select(Company)).all():
            if normalize_company_name(c.name) == target:
                company = c
                break

    prev_status = item.verification_status
    latest_map, _ = _latest_history_map(db, "LINKEDIN_OPPORTUNITY")
    prev_hist = latest_map.get(str(item.id))
    prev_retry = prev_hist.retry_count if prev_hist else 0

    resolution = await resolve_application_url(
        item.source_url,
        application_url=item.application_url,
        company_website=item.official_website_url or (company.website if company else None),
        company_career_url=item.career_page_url or (company.career_url if company else None),
        follow_live_redirects=live_check,
        transport=transport,
    )
    deadline_expired = _parse_deadline_expired(item.deadline)
    status_eval = evaluate_verification_status(
        resolution=resolution,
        job_title=item.job_title,
        has_company_career_url=bool(item.career_page_url or (company and company.career_url)),
        explicit_expired_flag=bool(item.is_expired or deadline_expired),
        live_probed=live_check,
    )
    dup_info = detect_opportunity_duplicates(
        db,
        exclude_linkedin_id=item.id,
        company_name=item.company_name,
        job_title=item.job_title,
        location=item.location,
        source_url=resolution["original_source_url"],
        application_url=resolution["resolved_application_url"] or item.application_url,
    )

    employer_verified = bool(
        item.employer_verified
        or (company and company.verification_status == "CAREER_PAGE_FOUND" and company.career_url)
    )
    meta_val = validate_job_metadata(
        company_name=item.company_name,
        job_title=item.job_title,
        location=item.location,
        experience_text=item.experience_requirement,
        graduation_years=item.graduation_year_eligibility,
        salary_text=item.salary,
        skills=item.required_skills or [],
        description=item.raw_text,
        application_url=resolution["resolved_application_url"],
        posted_date=item.posted_date,
        deadline=item.deadline,
        company_industry=company.industry if company else None,
        verification_status=status_eval["verification_status"],
        source_category=resolution["source_category"],
        application_availability=status_eval["application_availability"],
    )
    conf = compute_verification_confidence(
        source_category=resolution["source_category"],
        ats_platform=resolution["ats_platform"],
        verification_status=status_eval["verification_status"],
        application_availability=status_eval["application_availability"],
        employer_verified=employer_verified,
        metadata_validation=meta_val,
    )
    new_retry = prev_retry + 1 if status_eval["retryable"] else 0

    if persist:
        if company and not item.matched_company_id:
            item.matched_company_id = company.id
        if company and company.website and not item.official_website_url:
            item.official_website_url = company.website
        if company and company.career_url and not item.career_page_url:
            item.career_page_url = company.career_url
        if employer_verified and not item.employer_verified:
            item.employer_verified = True
        if resolution["resolved_application_url"] and not item.application_url:
            item.application_url = resolution["resolved_application_url"]

        # Never downgrade an already VERIFIED record on transient 403/429 access restrictions
        if not (item.verification_status == "VERIFIED" and status_eval["verification_status"] == "ACCESS_RESTRICTED"):
            item.verification_status = status_eval["verification_status"]
        item.is_expired = status_eval["is_expired"]
        if status_eval["verification_status"] == "VERIFIED":
            item.application_link_status = "ACTIVE"
        elif status_eval["is_expired"]:
            item.application_link_status = "EXPIRED"
        elif status_eval["verification_status"] == "ACCESS_RESTRICTED":
            item.application_link_status = "ACCESS_RESTRICTED"

        if dup_info["is_duplicate"] and not item.is_duplicate_of_existing:
            item.is_duplicate_of_existing = True
            first_job_dup = next((c for c in dup_info["duplicate_candidates"] if c["entity_type"] == "JOB"), None)
            if first_job_dup:
                item.duplicate_job_record_id = first_job_dup["entity_id"]

        _record_history(
            db,
            target_type="LINKEDIN_OPPORTUNITY",
            target_id=str(item.id),
            verification_status=status_eval["verification_status"],
            previous_status=prev_status,
            source_category=resolution["source_category"],
            application_availability=status_eval["application_availability"],
            original_source_url=resolution["original_source_url"],
            resolved_application_url=resolution["resolved_application_url"],
            ats_platform=resolution["ats_platform"],
            confidence_score=conf["score"],
            confidence_evidence=conf["evidence"],
            http_status=resolution["http_status"],
            retry_count=new_retry,
            error_detail=resolution.get("resolution_error"),
            reason=status_eval["reason"],
        )
        db.commit()
        db.refresh(item)

    return {
        "target_type": "LINKEDIN_OPPORTUNITY",
        "target_id": str(item.id),
        "verification_status": status_eval["verification_status"],
        "previous_status": prev_status,
        "source_category": resolution["source_category"],
        "application_availability": status_eval["application_availability"],
        "has_valid_application_destination": status_eval["has_valid_application_destination"],
        "original_source_url": resolution["original_source_url"],
        "resolved_application_url": resolution["resolved_application_url"],
        "ats_platform": resolution["ats_platform"],
        "http_status": resolution["http_status"],
        "retry_count": new_retry,
        "confidence": conf,
        "validation": meta_val,
        "duplicates": dup_info,
        "reason": status_eval["reason"],
    }


def compute_verification_stats(db: Session) -> dict[str, Any]:
    """Compute non-mutating verification statistics across jobs, LinkedIn opportunities, and companies."""
    jobs = db.scalars(select(Job)).all()
    job_hist, history_table_ready = _latest_history_map(db, "JOB")
    li_hist, _ = _latest_history_map(db, "LINKEDIN_OPPORTUNITY")

    try:
        li_rows = db.scalars(select(LinkedInOpportunity)).all()
    except (OperationalError, ProgrammingError):
        db.rollback()
        li_rows = []

    companies = db.scalars(select(Company)).all()

    job_status_counts: dict[str, int] = {}
    job_source_counts: dict[str, int] = {}
    job_availability_counts: dict[str, int] = {}
    resolved_official_urls = 0

    for job in jobs:
        snap = compute_job_verification_snapshot(job, latest_history=job_hist.get(job.record_id))
        st = snap["verification_status"]
        sc = snap["source_category"]
        av = snap["application_availability"]
        job_status_counts[st] = job_status_counts.get(st, 0) + 1
        job_source_counts[sc] = job_source_counts.get(sc, 0) + 1
        job_availability_counts[av] = job_availability_counts.get(av, 0) + 1
        if snap["resolved_application_url"]:
            resolved_official_urls += 1

    li_status_counts: dict[str, int] = {}
    li_source_counts: dict[str, int] = {}
    for row in li_rows:
        snap = compute_linkedin_verification_snapshot(row, latest_history=li_hist.get(str(row.id)))
        st = snap["verification_status"]
        sc = snap["source_category"]
        li_status_counts[st] = li_status_counts.get(st, 0) + 1
        li_source_counts[sc] = li_source_counts.get(sc, 0) + 1
        if snap["resolved_application_url"]:
            resolved_official_urls += 1

    company_monitoring_counts: dict[str, int] = {}
    active_counts_by_company: dict[int, int] = {}
    for job in jobs:
        if not job.is_expired and not job.is_duplicate:
            active_counts_by_company[job.company_id] = active_counts_by_company.get(job.company_id, 0) + 1

    for comp in companies:
        m_status = resolve_company_monitoring_status(
            comp,
            active_job_count=active_counts_by_company.get(comp.id, 0),
        )
        company_monitoring_counts[m_status] = company_monitoring_counts.get(m_status, 0) + 1

    return {
        "history_table_ready": history_table_ready,
        "jobs": {
            "total": len(jobs),
            "by_status": job_status_counts,
            "by_source_category": job_source_counts,
            "by_application_availability": job_availability_counts,
            "duplicates_flagged": sum(1 for j in jobs if j.is_duplicate),
        },
        "linkedin_opportunities": {
            "total": len(li_rows),
            "by_status": li_status_counts,
            "by_source_category": li_source_counts,
            "duplicates_flagged": sum(1 for r in li_rows if r.is_duplicate_of_existing),
        },
        "companies": {
            "total": len(companies),
            "by_monitoring_status": company_monitoring_counts,
        },
        "summary": {
            "verified_opportunities": job_status_counts.get("VERIFIED", 0) + li_status_counts.get("VERIFIED", 0),
            "expired_or_closed_opportunities": (
                job_status_counts.get("EXPIRED", 0)
                + job_status_counts.get("CLOSED", 0)
                + li_status_counts.get("EXPIRED", 0)
                + li_status_counts.get("CLOSED", 0)
            ),
            "needs_verification_or_unverified": (
                job_status_counts.get("NEEDS_VERIFICATION", 0)
                + job_status_counts.get("UNVERIFIED", 0)
                + li_status_counts.get("NEEDS_VERIFICATION", 0)
                + li_status_counts.get("UNVERIFIED", 0)
            ),
            "access_restricted": job_status_counts.get("ACCESS_RESTRICTED", 0) + li_status_counts.get("ACCESS_RESTRICTED", 0),
            "official_application_urls_resolved": resolved_official_urls,
        },
    }


async def retry_failed_verifications(
    db: Session,
    *,
    limit: int = 20,
    live_check: bool = True,
    persist: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Retry verification on access-restricted, transient-failed, or pending-verification records."""
    jobs = db.scalars(select(Job).order_by(Job.record_id)).all()
    retried_jobs: list[dict[str, Any]] = []
    for job in jobs:
        if len(retried_jobs) >= limit:
            break
        st = _map_job_legacy_verification_status(job)
        if st in _RETRYABLE_STATUSES:
            retried_jobs.append(
                await verify_job_record(
                    db,
                    job,
                    live_check=live_check,
                    persist=persist,
                    transport=transport,
                )
            )

    remaining = max(0, limit - len(retried_jobs))
    retried_li: list[dict[str, Any]] = []
    if remaining > 0:
        try:
            li_rows = db.scalars(select(LinkedInOpportunity).order_by(LinkedInOpportunity.id)).all()
        except (OperationalError, ProgrammingError):
            db.rollback()
            li_rows = []
        for row in li_rows:
            if len(retried_li) >= remaining:
                break
            if (row.verification_status or "").upper() in _RETRYABLE_STATUSES:
                retried_li.append(
                    await verify_linkedin_record(
                        db,
                        row,
                        live_check=live_check,
                        persist=persist,
                        transport=transport,
                    )
                )

    return {
        "retried_count": len(retried_jobs) + len(retried_li),
        "jobs_retried": len(retried_jobs),
        "linkedin_retried": len(retried_li),
        "results": [*retried_jobs, *retried_li],
    }
