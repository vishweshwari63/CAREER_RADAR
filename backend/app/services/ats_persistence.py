"""PostgreSQL job persistence, deduplication, verification, and notification queuing for ATS jobs."""

from __future__ import annotations

from datetime import datetime, timezone
from backend.app.matching.posting_dates import save_posted_dates
import logging
import re
import threading
from urllib.parse import urlsplit
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session, selectinload

from backend.app.discovery.company_discovery import normalize_company_name
from backend.app.discovery.job_review_pipeline import _get_root_domain
from backend.app.linkedin_intel.extractor import clean_extracted_url
from backend.app.matching.job_classifier import classify_job_universal
from backend.app.matching.job_normalizer import normalize_text, normalize_url
from backend.app.matching.profile import load_candidate_profile
from backend.app.models.models import (
    Company,
    Job,
    JobSkill,
    JobSource,
    ScanHistory,
)
from backend.app.scraper.ats_detector import detect_ats_platform
from backend.app.scraper.company_monitor import compute_description_hash
from backend.app.scraper.job_content_extractor import (
    extract_graduation_years,
    extract_opportunity_type,
    extract_qualifications,
)
from backend.app.services.notification_service import (
    get_notification_recipient,
    queue_job_notification,
)
from backend.app.verification.confidence import compute_verification_confidence
from backend.app.verification.data_validator import validate_job_metadata
from backend.app.verification.service import _record_history
from backend.app.verification.status_evaluator import evaluate_verification_status
from backend.app.verification.url_resolver import (
    extract_ats_job_id,
    resolve_application_url,
)

logger = logging.getLogger("careerradar.ats_persistence")

COLLECTION_LOCK = threading.Lock()
_RECORD_NUM_RE = re.compile(r"^CR-(\d+)$")


def _canon_url(url: str | None) -> str | None:
    cleaned = clean_extracted_url(url)
    if not cleaned:
        return None
    return normalize_url(cleaned)


def _next_record_id_start(db: Session) -> int:
    max_num = 0
    for rid in db.scalars(select(Job.record_id)).all():
        m = _RECORD_NUM_RE.match(str(rid or "").strip())
        if m:
            max_num = max(max_num, int(m.group(1)))
    return max_num + 1


def resolve_company_for_job(
    db: Session,
    *,
    company_id: int | None = None,
    company_name: str | None = None,
    board_url: str | None = None,
    application_url: str | None = None,
) -> Company | None:
    """Resolve an existing Company record strictly without fabricating companies."""
    if company_id is not None:
        direct = db.get(Company, company_id)
        if direct is not None:
            return direct

    companies = db.scalars(select(Company)).all()
    norm_name = normalize_company_name(company_name or "") if company_name else ""
    if norm_name:
        for comp in companies:
            if normalize_company_name(comp.name) == norm_name:
                return comp

    for candidate_url in (board_url, application_url):
        root = _get_root_domain(candidate_url)
        if not root:
            continue
        for comp in companies:
            if root in {
                _get_root_domain(comp.website),
                _get_root_domain(comp.career_url),
            }:
                return comp

    return None


def _find_existing_job(
    db: Session,
    *,
    company_id: int,
    normalized_title: str,
    candidate_urls: list[str],
    external_id: str | None,
    location: str | None = None,
) -> Job | None:
    canon_set = {c for c in (_canon_url(u) for u in candidate_urls if u) if c}

    if canon_set or external_id:
        try:
            sources = db.scalars(select(JobSource)).all()
        except (OperationalError, ProgrammingError):
            db.rollback()
            sources = []
        for src in sources:
            src_c = _canon_url(src.canonical_url or src.source_url)
            src_r = _canon_url(src.source_url)
            if (src_c and src_c in canon_set) or (src_r and src_r in canon_set):
                return db.scalar(
                    select(Job)
                    .options(selectinload(Job.company), selectinload(Job.sources), selectinload(Job.skills))
                    .where(Job.record_id == src.job_id)
                )

    company_jobs = db.scalars(
        select(Job)
        .options(selectinload(Job.company), selectinload(Job.sources), selectinload(Job.skills))
        .where(Job.company_id == company_id)
    ).all()

    for job in company_jobs:
        job_canons = {_canon_url(job.application_url)}
        if job.source_url and _canon_url(job.source_url) != _canon_url(job.company.career_url if job.company else None):
            job_canons.add(_canon_url(job.source_url))
        job_canons.discard(None)
        if canon_set and job_canons.intersection(canon_set):
            return job
        if external_id:
            j_ext = extract_ats_job_id(job.application_url or job.source_url)
            hosts = {urlsplit(u).hostname for u in candidate_urls if u}
            job_host = urlsplit(job.application_url or job.source_url or "").hostname
            if job_host and job_host in hosts and j_ext and j_ext == str(external_id).strip().lower():
                return job
        if (normalized_title and location and job.location
                and normalize_text(location) == normalize_text(job.location)
                and normalize_text(job.normalized_title or job.job_title) == normalized_title):
            return job

    return None


def _map_opportunity_type(raw_title: str, description: str, employment_type: str) -> str:
    opp = extract_opportunity_type(raw_title, description)
    t_lower = raw_title.lower()
    if "trainee" in t_lower or "graduate engineer" in t_lower or opp == "GRADUATE_TRAINEE":
        return "GRADUATE_TRAINEE"
    if employment_type == "INTERNSHIP" or opp == "INTERNSHIP":
        return "INTERNSHIP"
    return opp or "EMPLOYMENT"


def _apply_safe_updates_to_existing_job(
    db: Session,
    existing: Job,
    *,
    location: str | None,
    description: str | None,
    employment_type: str,
    classified: dict[str, Any],
    skills: list[str],
    qualifications: list[str],
    grad_years: list[str],
    resolved_app_url: str | None,
    raw_source_url: str | None,
    source_type_label: str,
    ats_platform: str | None,
    status_eval: dict[str, Any],
    now: datetime,
) -> tuple[bool, list[str]]:
    """Update only missing or materially improved fields without overwriting verified values."""
    materially_updated = False
    changed_fields: list[str] = []

    if not existing.location and location:
        existing.location = location
        materially_updated = True
        changed_fields.append("location")

    old_desc_hash = compute_description_hash(existing.description)
    new_desc_hash = compute_description_hash(description)
    if description and (not existing.description or (new_desc_hash and old_desc_hash != new_desc_hash)):
        existing.description = description
        materially_updated = True
        changed_fields.append("description")

    if (not existing.employment_type or existing.employment_type == "UNKNOWN") and employment_type != "UNKNOWN":
        existing.employment_type = employment_type
        materially_updated = True
        changed_fields.append("employment_type")

    if existing.experience_level == "NOT_SPECIFIED" and classified["experience_level"] != "NOT_SPECIFIED":
        existing.experience_level = classified["experience_level"]
        existing.experience_min_months = classified["experience_min_months"]
        existing.experience_max_months = classified["experience_max_months"]
        existing.original_experience_text = classified["original_experience_text"]
        existing.eligibility_status = classified["legacy_eligibility_status"]
        existing.candidate_eligibility = classified["candidate_eligibility"]
        existing.eligibility_reason = classified["eligibility_reason"]
        materially_updated = True
        changed_fields.append("experience")

    if qualifications and not existing.required_qualifications:
        existing.required_qualifications = qualifications
        materially_updated = True
        changed_fields.append("required_qualifications")

    if grad_years and not existing.graduation_years:
        existing.graduation_years = grad_years
        materially_updated = True
        changed_fields.append("graduation_years")

    if classified.get("salary_text") and not existing.salary_text:
        existing.salary_text = classified["salary_text"]
        existing.salary_min = classified["salary_min"]
        existing.salary_max = classified["salary_max"]
        existing.salary_currency = classified["salary_currency"]
        materially_updated = True
        changed_fields.append("salary")

    if resolved_app_url and not existing.application_url:
        existing.application_url = resolved_app_url
        materially_updated = True
        changed_fields.append("application_url")

    if raw_source_url and not existing.source_url:
        existing.source_url = raw_source_url
        changed_fields.append("source_url")

    if ats_platform and not existing.ats_platform:
        existing.ats_platform = ats_platform

    # Add newly discovered skills cleanly
    existing_skill_names = {s.skill_name.lower() for s in existing.skills}
    added_skills: list[str] = []
    for sk in skills:
        if sk and sk.lower() not in existing_skill_names:
            db.add(JobSkill(job_id=existing.record_id, skill_name=sk))
            existing_skill_names.add(sk.lower())
            added_skills.append(sk)
    if added_skills:
        merged_tech = list(dict.fromkeys([*(existing.technologies or []), *added_skills]))
        existing.technologies = merged_tech
        materially_updated = True
        changed_fields.append("skills")

    # Add distinct JobSource URL cleanly
    if raw_source_url:
        existing_src_urls = {_canon_url(s.canonical_url or s.source_url) for s in existing.sources}
        cand_c = _canon_url(raw_source_url)
        if cand_c and cand_c not in existing_src_urls:
            db.add(
                JobSource(
                    job_id=existing.record_id,
                    source_url=raw_source_url,
                    canonical_url=cand_c,
                    source_type=source_type_label,
                )
            )

    # Preserve VERIFIED_ACTIVE publication status unless explicitly EXPIRED/CLOSED
    if status_eval["is_expired"]:
        if not existing.is_expired:
            materially_updated = True
            changed_fields.append("expired")
        existing.is_expired = True
        existing.publication_status = status_eval["legacy_publication_status"]
        existing.review_status = status_eval["legacy_review_status"]
    elif existing.publication_status not in {"VERIFIED_ACTIVE", "VERIFIED"}:
        if status_eval["verification_status"] == "VERIFIED":
            existing.publication_status = "VERIFIED_ACTIVE"
            existing.review_status = "APPROVED"
            existing.is_expired = False

    existing.last_verified_at = now
    existing.updated_at = now
    return materially_updated, changed_fields


async def persist_collected_jobs(
    db: Session,
    collected_jobs: list[dict[str, Any]],
    *,
    board_results: list[dict[str, Any]] | None = None,
    scan_type: str = "ATS_JOB_COLLECTION",
    recipient_email: str | None = None,
    notify_on_updates: bool = False,
    verify_live_urls: bool = False,
    record_scan_history: bool = True,
    queue_notifications: bool = True,
) -> dict[str, Any]:
    """Normalize, verify, deduplicate, and persist collected ATS jobs into PostgreSQL."""
    now = datetime.now(timezone.utc)
    profile = load_candidate_profile()
    next_num = _next_record_id_start(db)
    effective_recipient = (recipient_email or get_notification_recipient()) if queue_notifications else None

    scan_row: ScanHistory | None = None
    if record_scan_history:
        scan_row = ScanHistory(
            scan_type=scan_type,
            status="RUNNING",
            records_discovered=len(collected_jobs),
            records_saved=0,
            records_failed=0,
            started_at=now,
        )
        db.add(scan_row)
        db.commit()
        db.refresh(scan_row)

    pending_dates = {}
    new_jobs_saved = 0
    jobs_updated = 0
    duplicates_skipped = 0
    expired_marked = 0
    verification_failures = 0
    collection_failures = sum(
        1 for br in (board_results or []) if br.get("status") in {"FAILED", "HTTP_ERROR", "RATE_LIMITED", "INVALID_BOARD_URL"}
    )
    notifications_queued = 0
    saved_record_ids: list[str] = []
    updated_record_ids: list[str] = []
    errors: list[dict[str, str]] = []

    active_board_keys: dict[tuple[int, str], set[str]] = {}

    try:
        with db.begin_nested() if db.in_transaction() else db.begin():
            for raw in collected_jobs:
                raw_title = (raw.get("job_title") or "").strip()
                raw_company = (raw.get("company") or "").strip() or None
                raw_url = raw.get("application_url") or raw.get("apply_url") or raw.get("job_url")
                board_url = raw.get("board_url") or raw.get("source_url")
                platform = None if raw.get("source_type") == "CAREER_PAGE" else (raw.get("source_platform") or (detect_ats_platform(url=raw_url or "") if raw_url else None))
                ext_id = str(raw.get("external_id")).strip() if raw.get("external_id") is not None else None

                if not raw_title:
                    collection_failures += 1
                    errors.append({"company": raw_company or "unknown", "error": "Missing job_title"})
                    continue

                company = resolve_company_for_job(
                    db,
                    company_id=raw.get("company_id"),
                    company_name=raw_company,
                    board_url=board_url,
                    application_url=raw_url,
                )
                if company is None:
                    collection_failures += 1
                    errors.append({"company": raw_company or "unknown", "error": "Company record not resolved in DB"})
                    continue

                norm_title = normalize_text(raw_title)
                description = (raw.get("description") or "").strip() or None
                location = (raw.get("location") or "").strip() or None

                resolution = await resolve_application_url(
                    board_url or raw_url,
                    application_url=raw_url,
                    company_website=company.website,
                    company_career_url=company.career_url,
                    follow_live_redirects=verify_live_urls,
                )
                status_eval = evaluate_verification_status(
                    resolution=resolution,
                    job_title=raw_title,
                    has_company_career_url=bool(company.career_url),
                    explicit_expired_flag=False,
                    live_probed=verify_live_urls,
                )
                if status_eval["verification_status"] in {"INVALID_URL", "ACCESS_RESTRICTED"}:
                    verification_failures += 1

                classified = classify_job_universal(
                    {
                        "job_title": raw_title,
                        "description": description or "",
                        "employment_type": raw.get("employment_type"),
                        "opportunity_type": extract_opportunity_type(raw_title, description or ""),
                        "skills": raw.get("skills") or [],
                        "experience_mentions": [raw["experience"]] if raw.get("experience") else [],
                        "company_industry": company.industry,
                    },
                    profile=profile,
                    company_industry=company.industry,
                )
                qualifications = extract_qualifications(description or raw_title)
                grad_years = [str(y) for y in extract_graduation_years(f"{raw_title}\n{description or ''}")]
                opp_type = _map_opportunity_type(raw_title, description or "", classified["employment_type"])
                skills = list(dict.fromkeys([*(classified.get("skills") or []), *(raw.get("skills") or [])]))

                if platform:
                    key = (company.id, platform)
                    seen_ids = active_board_keys.setdefault(key, set())
                    if ext_id:
                        seen_ids.add(ext_id.lower())
                    c_u = _canon_url(raw_url)
                    if c_u:
                        seen_ids.add(c_u)
                    if norm_title:
                        seen_ids.add(norm_title)

                job_listing_url = raw.get("job_url") or raw_url
                cleaned_listing_url = clean_extracted_url(job_listing_url) or resolution.get("cleaned_source_url") or raw_url
                board_norm = _canon_url(board_url)
                dedup_urls = [
                    u
                    for u in (raw_url, resolution.get("resolved_application_url"), job_listing_url)
                    if u and _canon_url(u) != board_norm
                ]
                existing = _find_existing_job(
                    db,
                    company_id=company.id,
                    normalized_title=norm_title,
                    candidate_urls=dedup_urls,
                    external_id=ext_id,
                    location=location,
                )

                source_label = "CAREER_PAGE" if raw.get("source_type") == "CAREER_PAGE" else (f"ATS_{platform.upper()}" if platform else "ATS")

                if existing is not None:
                    pending_dates[existing.record_id] = raw.get("posted_date")
                    mat_changed, _ = _apply_safe_updates_to_existing_job(
                        db,
                        existing,
                        location=location,
                        description=description,
                        employment_type=classified["employment_type"],
                        classified=classified,
                        skills=skills,
                        qualifications=qualifications,
                        grad_years=grad_years,
                        resolved_app_url=resolution.get("resolved_application_url"),
                        raw_source_url=cleaned_listing_url,
                        source_type_label=source_label,
                        ats_platform=platform or existing.ats_platform,
                        status_eval=status_eval,
                        now=now,
                    )
                    if mat_changed:
                        jobs_updated += 1
                        updated_record_ids.append(existing.record_id)
                        if notify_on_updates and effective_recipient:
                            queued = queue_job_notification(
                                db,
                                existing,
                                notification_type="JOB_UPDATE",
                                recipient_email=effective_recipient,
                            )
                            if queued is not None:
                                notifications_queued += 1
                    else:
                        duplicates_skipped += 1
                    continue

                # Insert new Job + JobSource + JobSkill + VerificationHistory + Pending Notification
                record_id = f"CR-{next_num:05d}"
                next_num += 1

                # Compute confidence on validated metadata
                meta_val = validate_job_metadata(
                    company_name=company.name,
                    job_title=raw_title,
                    location=location or company.city,
                    employment_type=classified["employment_type"],
                    experience_text=classified.get("original_experience_text"),
                    experience_min_months=classified.get("experience_min_months"),
                    experience_max_months=classified.get("experience_max_months"),
                    experience_level=classified.get("experience_level"),
                    graduation_years=grad_years,
                    salary_text=classified.get("salary_text"),
                    skills=skills,
                    description=description,
                    application_url=resolution.get("resolved_application_url"),
                    posted_date=str(raw.get("posted_date") or "") or None,
                    company_industry=company.industry,
                    verification_status=status_eval["verification_status"],
                    source_category=resolution["source_category"],
                    application_availability=status_eval["application_availability"],
                )
                conf = compute_verification_confidence(
                    source_category=resolution["source_category"],
                    ats_platform=platform or resolution["ats_platform"],
                    verification_status=status_eval["verification_status"],
                    application_availability=status_eval["application_availability"],
                    employer_verified=bool(company.verification_status == "CAREER_PAGE_FOUND" and company.career_url),
                    metadata_validation=meta_val,
                )

                new_job = Job(
                    record_id=record_id,
                    company_id=company.id,
                    job_title=raw_title,
                    normalized_title=norm_title,
                    description=description,
                    source_type=source_label,
                    extraction_status="COLLECTED",
                    opportunity_type=opp_type,
                    employment_type=classified["employment_type"],
                    eligibility_status=classified["legacy_eligibility_status"],
                    candidate_eligibility=classified["candidate_eligibility"],
                    eligibility_reason=classified.get("eligibility_reason"),
                    publication_status=status_eval["legacy_publication_status"],
                    review_status=status_eval["legacy_review_status"],
                    location=location or company.city,
                    area=company.area,
                    experience_min_months=classified.get("experience_min_months"),
                    experience_max_months=classified.get("experience_max_months"),
                    experience_level=classified.get("experience_level", "NOT_SPECIFIED"),
                    original_experience_text=classified.get("original_experience_text"),
                    industry=classified.get("industry"),
                    industries=classified.get("industries") or [],
                    job_function=classified.get("job_function"),
                    required_qualifications=qualifications,
                    graduation_years=grad_years,
                    salary_text=classified.get("salary_text"),
                    salary_min=classified.get("salary_min"),
                    salary_max=classified.get("salary_max"),
                    salary_currency=classified.get("salary_currency"),
                    application_url=resolution.get("resolved_application_url"),
                    source_url=cleaned_listing_url,
                    ats_platform=platform or resolution["ats_platform"],
                    technologies=skills,
                    experience_mentions=[classified["original_experience_text"]] if classified.get("original_experience_text") else [],
                    quality_issues=meta_val["quality_issues"],
                    is_expired=status_eval["is_expired"],
                    is_duplicate=False,
                    first_discovered_at=now,
                    last_verified_at=now,
                )
                db.add(new_job)
                db.flush()

                primary_src = resolution.get("resolved_application_url") or cleaned_listing_url
                if primary_src:
                    db.add(
                        JobSource(
                            job_id=new_job.record_id,
                            source_url=primary_src,
                            canonical_url=_canon_url(primary_src),
                            source_type=source_label,
                        )
                    )

                for sk in skills:
                    db.add(JobSkill(job_id=new_job.record_id, skill_name=sk))

                _record_history(
                    db,
                    target_type="JOB",
                    target_id=new_job.record_id,
                    verification_status=status_eval["verification_status"],
                    previous_status=None,
                    source_category=resolution["source_category"],
                    application_availability=status_eval["application_availability"],
                    original_source_url=resolution["original_source_url"],
                    resolved_application_url=resolution["resolved_application_url"],
                    ats_platform=platform or resolution["ats_platform"],
                    confidence_score=conf["score"],
                    confidence_evidence=conf["evidence"],
                    http_status=resolution["http_status"],
                    retry_count=1 if status_eval["retryable"] else 0,
                    error_detail=resolution.get("resolution_error"),
                    reason=status_eval["reason"],
                )

                # Attach relationships in memory before queueing notification
                db.refresh(new_job, attribute_names=["company", "sources", "skills"])
                if effective_recipient:
                    queued = queue_job_notification(
                        db,
                        new_job,
                        notification_type="NEW_JOB",
                        recipient_email=effective_recipient,
                    )
                    if queued is not None:
                        notifications_queued += 1

                new_jobs_saved += 1
                saved_record_ids.append(new_job.record_id)
                pending_dates[new_job.record_id] = raw.get("posted_date")

            # Non-destructive reconciliation for vacancies removed from successfully collected ATS boards
            for br in (board_results or []):
                if br.get("status") != "SUCCESS":
                    continue
                comp_id = br.get("company_id")
                plat = br.get("platform")
                if not comp_id or not plat:
                    continue
                seen_tokens = active_board_keys.get((comp_id, plat))
                if not seen_tokens:
                    continue
                company_active_jobs = db.scalars(
                    select(Job).where(
                        Job.company_id == comp_id,
                        Job.ats_platform == plat,
                        Job.is_expired.is_(False),
                    )
                ).all()
                for existing_job in company_active_jobs:
                    e_ext = extract_ats_job_id(existing_job.application_url or existing_job.source_url)
                    e_canon = _canon_url(existing_job.application_url or existing_job.source_url)
                    e_title = normalize_text(existing_job.normalized_title or existing_job.job_title)
                    if (
                        (e_ext and e_ext in seen_tokens)
                        or (e_canon and e_canon in seen_tokens)
                        or (e_title and e_title in seen_tokens)
                    ):
                        continue
                    existing_job.is_expired = True
                    existing_job.publication_status = "CLOSED"
                    existing_job.review_status = "EXPIRED"
                    existing_job.last_verified_at = now
                    expired_marked += 1

        if scan_row is not None:
            actual_saved = new_jobs_saved + jobs_updated
            total_failures = collection_failures + verification_failures
            scan_row.records_discovered = len(collected_jobs)
            scan_row.records_saved = actual_saved
            scan_row.records_failed = total_failures
            if board_results and len(board_results) > 0 and all(
                br.get("status") in {"FAILED", "HTTP_ERROR", "RATE_LIMITED"} for br in board_results
            ) and actual_saved == 0:
                scan_row.status = "FAILED"
            elif total_failures > 0:
                scan_row.status = "COMPLETED_WITH_ERRORS"
            else:
                scan_row.status = "SUCCESS"
            scan_row.completed_at = datetime.now(timezone.utc)

        db.commit()
        save_posted_dates(pending_dates)
    except Exception:
        db.rollback()
        if scan_row is not None and scan_row.id is not None:
            failed_scan = db.get(ScanHistory, scan_row.id)
            if failed_scan is not None:
                failed_scan.status = "FAILED"
                failed_scan.completed_at = datetime.now(timezone.utc)
                db.commit()
        raise

    return {
        "discovered": len(collected_jobs),
        "new_jobs_saved": new_jobs_saved,
        "jobs_updated": jobs_updated,
        "duplicates_skipped": duplicates_skipped,
        "expired_marked": expired_marked,
        "verification_failures": verification_failures,
        "collection_failures": collection_failures,
        "notifications_queued": notifications_queued,
        "saved_record_ids": saved_record_ids,
        "updated_record_ids": updated_record_ids,
        "scan_id": scan_row.id if scan_row else None,
        "errors": errors,
    }
