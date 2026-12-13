"""Orchestration pipeline for authorized LinkedIn Job Post Intelligence."""

from __future__ import annotations

import hashlib
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.linkedin_intel.classifier import classify_linkedin_opportunity
from backend.app.linkedin_intel.collector import (
    fetch_gmail_job_alerts,
    inspect_public_url_safely,
    parse_email_notification,
)
from backend.app.linkedin_intel.extractor import (
    clean_extracted_url,
    extract_linkedin_job_id,
    extract_opportunity_fields,
    is_generic_job_label,
    is_linkedin_url,
)
from backend.app.linkedin_intel.validator import validate_linkedin_opportunity
from backend.app.models.models import LinkedInOpportunity


def compute_opportunity_uid(
    *,
    post_url: str | None,
    company_name: str | None,
    normalized_title: str,
    application_url: str | None,
    gmail_message_id: str | None = None,
) -> str:
    clean_post = clean_extracted_url(post_url)
    if clean_post:
        digest = hashlib.sha256(clean_post.lower().encode("utf-8")).hexdigest()[:24]
        return f"li:{digest}"

    clean_app = clean_extracted_url(application_url) or ""
    raw_key = f"{gmail_message_id or ''}|{(company_name or '').lower()}|{normalized_title}|{clean_app.lower()}"
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:24]
    return f"opp:{digest}"


def _find_existing_linkedin_record(
    db: Session,
    *,
    uid: str,
    post_url: str | None,
    company_name: str | None,
    normalized_title: str,
    application_url: str | None,
) -> LinkedInOpportunity | None:
    by_uid = db.scalar(select(LinkedInOpportunity).where(LinkedInOpportunity.opportunity_uid == uid))
    if by_uid is not None:
        return by_uid

    # Match by LinkedIn numeric job ID across older /comm/jobs/view/... or tokenized URLs
    target_job_id = extract_linkedin_job_id(post_url) or extract_linkedin_job_id(application_url)
    if target_job_id:
        all_rows = db.scalars(select(LinkedInOpportunity)).all()
        for row in all_rows:
            existing_jid = extract_linkedin_job_id(row.source_url) or extract_linkedin_job_id(row.application_url)
            if existing_jid and existing_jid == target_job_id:
                return row

    if company_name and normalized_title:
        candidates = db.scalars(
            select(LinkedInOpportunity).where(
                LinkedInOpportunity.normalized_title == normalized_title
            )
        ).all()
        target_comp = company_name.strip().lower()
        clean_app = (clean_extracted_url(application_url) or "").lower()
        for c in candidates:
            if (c.company_name or "").strip().lower() == target_comp:
                return c
            if clean_app and (clean_extracted_url(c.application_url) or "").lower() == clean_app:
                return c

    return None


def _has_tracking_tokens(url: str | None) -> bool:
    if not url:
        return False
    cleaned = clean_extracted_url(url)
    return bool(cleaned and cleaned != url)


def _enrich_existing_record(
    db: Session,
    existing: LinkedInOpportunity,
    *,
    extracted: dict[str, Any],
    classification_result: dict[str, Any],
    validation_result: dict[str, Any],
    combined_text: str,
    raw_subject: str | None,
    gmail_message_id: str | None,
    combined_notes: list[str],
) -> None:
    """Conservatively enrich an existing record without overwriting verified fields or user state."""
    changed = False
    core_changed = False

    if not existing.gmail_message_id and gmail_message_id:
        existing.gmail_message_id = gmail_message_id
        changed = True

    if not existing.raw_subject and raw_subject:
        existing.raw_subject = raw_subject
        changed = True

    if not existing.raw_text and combined_text:
        existing.raw_text = combined_text
        changed = True

    new_company = extracted.get("company_name")
    if not existing.company_name and new_company:
        existing.company_name = new_company
        changed = True
        core_changed = True

    new_title = extracted.get("job_title")
    if new_title and not is_generic_job_label(new_title) and is_generic_job_label(existing.job_title):
        existing.job_title = new_title
        existing.normalized_title = extracted.get("normalized_title") or existing.normalized_title
        changed = True
        core_changed = True

    for field in (
        "location",
        "experience_requirement",
        "graduation_year_eligibility",
        "salary",
        "recruiter_email",
        "posted_date",
        "deadline",
    ):
        new_val = extracted.get(field)
        if not getattr(existing, field) and new_val:
            setattr(existing, field, new_val)
            changed = True
            if field in {"experience_requirement", "graduation_year_eligibility"}:
                core_changed = True

    if not existing.matched_company_id and validation_result.get("matched_company_id"):
        existing.matched_company_id = validation_result["matched_company_id"]
        changed = True

    if not existing.official_website_url and validation_result.get("official_website_url"):
        existing.official_website_url = validation_result["official_website_url"]
        changed = True

    # Upgrade URLs only when missing, tokenized, or upgrading LinkedIn-only to an official career/ATS link
    new_src = extracted.get("original_post_url")
    if new_src and new_src != existing.source_url and (not existing.source_url or _has_tracking_tokens(existing.source_url)):
        existing.source_url = new_src
        changed = True

    new_career = extracted.get("career_page_url")
    if new_career and new_career != existing.career_page_url and (not existing.career_page_url or _has_tracking_tokens(existing.career_page_url)):
        existing.career_page_url = new_career
        changed = True

    new_app = extracted.get("application_url")
    if new_app and new_app != existing.application_url and (
        not existing.application_url
        or _has_tracking_tokens(existing.application_url)
        or (is_linkedin_url(existing.application_url) and not is_linkedin_url(new_app))
    ):
        existing.application_url = new_app
        changed = True
        core_changed = True

    existing_skills = list(existing.required_skills or [])
    new_skills = list(extracted.get("required_skills") or [])
    merged_skills = list(dict.fromkeys([*existing_skills, *new_skills]))
    if len(merged_skills) > len(existing_skills):
        existing.required_skills = merged_skills
        changed = True

    if core_changed:
        if existing.verification_status != "VERIFIED":
            existing.classification = classification_result["classification"]
            existing.eligibility_match_score = classification_result["eligibility_match_score"]
            existing.eligibility_reason = classification_result["eligibility_reason"]
        existing.employer_verified = existing.employer_verified or validation_result["employer_verified"]
        existing.application_link_status = (
            validation_result["application_link_status"]
            if existing.application_link_status == "UNVERIFIED"
            else existing.application_link_status
        )
        if existing.verification_status == "NEEDS_VERIFICATION" and validation_result["verification_status"] != "NEEDS_VERIFICATION":
            existing.verification_status = validation_result["verification_status"]
        existing.is_duplicate_of_existing = existing.is_duplicate_of_existing or validation_result["is_duplicate_of_existing"]
        if not existing.duplicate_job_record_id and validation_result.get("duplicate_job_record_id"):
            existing.duplicate_job_record_id = validation_result["duplicate_job_record_id"]

    if changed:
        existing_notes = list(existing.validation_notes or [])
        for note in [*combined_notes, "Enriched existing record with newly extracted fields"]:
            if note and note not in existing_notes:
                existing_notes.append(note)
        existing.validation_notes = existing_notes
        db.commit()
        db.refresh(existing)


async def ingest_single_candidate(
    db: Session,
    *,
    collection_source: str,
    post_url: str | None = None,
    raw_text: str | None = None,
    raw_subject: str | None = None,
    gmail_message_id: str | None = None,
    title_hint: str | None = None,
    company_hint: str | None = None,
    location_hint: str | None = None,
    application_url_hint: str | None = None,
    career_page_url_hint: str | None = None,
    posted_date_hint: str | None = None,
    fetch_public_metadata: bool = False,
    verify_live_links: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[LinkedInOpportunity, bool]:
    """Run Phases 1-4 for one opportunity candidate and persist idempotently."""
    combined_text = (raw_text or "").strip()
    extra_notes: list[str] = []

    if fetch_public_metadata and (post_url or career_page_url_hint):
        target_to_inspect = career_page_url_hint or post_url
        pub = await inspect_public_url_safely(target_to_inspect, transport=transport)
        if pub["auth_wall"]:
            extra_notes.append("Target LinkedIn URL requires sign-in (auth wall respected; no scraping/bypass performed)")
        elif pub["ok"] and pub["text"]:
            combined_text = "\n".join(filter(None, [combined_text, pub["text"]]))
            if not title_hint and pub.get("title"):
                title_hint = pub["title"]

    extracted = extract_opportunity_fields(
        raw_text=combined_text,
        post_url=post_url,
        title_hint=title_hint,
        company_hint=company_hint,
        location_hint=location_hint,
        application_url_hint=application_url_hint,
        career_page_url_hint=career_page_url_hint,
        posted_date_hint=posted_date_hint,
        raw_subject=raw_subject,
    )

    classification_result = classify_linkedin_opportunity(
        extracted,
        raw_text=combined_text,
    )

    validation_result = await validate_linkedin_opportunity(
        db,
        extracted=extracted,
        classification_result=classification_result,
        raw_text=combined_text,
        verify_live_links=verify_live_links,
        transport=transport,
    )
    quality = extracted.get("extraction_quality") or {}
    quality_note = (
        f"Extraction quality: {quality.get('grade', 'UNKNOWN')} "
        f"({quality.get('score', 0)}/{quality.get('max_score', 6)})"
        if quality
        else None
    )
    combined_notes = [
        *extra_notes,
        *(validation_result.get("validation_notes") or []),
        *([quality_note] if quality_note else []),
    ]

    uid = compute_opportunity_uid(
        post_url=extracted.get("original_post_url"),
        company_name=extracted.get("company_name"),
        normalized_title=extracted.get("normalized_title") or "",
        application_url=extracted.get("application_url"),
        gmail_message_id=gmail_message_id,
    )

    existing = _find_existing_linkedin_record(
        db,
        uid=uid,
        post_url=extracted.get("original_post_url"),
        company_name=extracted.get("company_name"),
        normalized_title=extracted.get("normalized_title") or "",
        application_url=extracted.get("application_url"),
    )
    if existing is not None:
        _enrich_existing_record(
            db,
            existing,
            extracted=extracted,
            classification_result=classification_result,
            validation_result=validation_result,
            combined_text=combined_text,
            raw_subject=raw_subject,
            gmail_message_id=gmail_message_id,
            combined_notes=combined_notes,
        )
        return existing, False

    persisted_title = extracted.get("job_title") or "Role Not Specified"
    persisted_norm_title = extracted.get("normalized_title") or "role not specified"

    record = LinkedInOpportunity(
        opportunity_uid=uid,
        collection_source=collection_source,
        gmail_message_id=gmail_message_id,
        source_url=extracted.get("original_post_url"),
        raw_subject=raw_subject,
        raw_text=combined_text or None,
        company_name=extracted.get("company_name"),
        matched_company_id=validation_result.get("matched_company_id"),
        job_title=persisted_title,
        normalized_title=persisted_norm_title,
        location=extracted.get("location"),
        experience_requirement=extracted.get("experience_requirement"),
        graduation_year_eligibility=extracted.get("graduation_year_eligibility"),
        required_skills=extracted.get("required_skills") or [],
        salary=extracted.get("salary"),
        application_url=extracted.get("application_url"),
        career_page_url=extracted.get("career_page_url"),
        recruiter_email=extracted.get("recruiter_email"),
        posted_date=extracted.get("posted_date"),
        deadline=extracted.get("deadline"),
        classification=classification_result["classification"],
        eligibility_match_score=classification_result["eligibility_match_score"],
        eligibility_reason=classification_result["eligibility_reason"],
        employer_verified=validation_result["employer_verified"],
        official_website_url=validation_result.get("official_website_url"),
        application_link_status=validation_result["application_link_status"],
        verification_status=validation_result["verification_status"],
        is_expired=validation_result["is_expired"],
        is_duplicate_of_existing=validation_result["is_duplicate_of_existing"],
        duplicate_job_record_id=validation_result.get("duplicate_job_record_id"),
        suspicious_flags=validation_result.get("suspicious_flags") or [],
        validation_notes=combined_notes,
        user_status="NEW",
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record, True


async def ingest_email_notification_text(
    db: Session,
    *,
    subject: str | None = None,
    plain_text: str | None = None,
    html_body: str | None = None,
    gmail_message_id: str | None = None,
    verify_live_links: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    candidates = parse_email_notification(
        subject=subject,
        plain_text=plain_text,
        html_body=html_body,
        gmail_message_id=gmail_message_id,
    )
    created: list[LinkedInOpportunity] = []
    duplicates: list[LinkedInOpportunity] = []

    for item in candidates:
        rec, is_new = await ingest_single_candidate(
            db,
            collection_source=item["collection_source"],
            post_url=item.get("post_url"),
            raw_text=item.get("raw_text"),
            raw_subject=item.get("raw_subject"),
            gmail_message_id=item.get("gmail_message_id"),
            title_hint=item.get("title_hint"),
            company_hint=item.get("company_hint"),
            location_hint=item.get("location_hint"),
            application_url_hint=item.get("application_url_hint"),
            career_page_url_hint=item.get("career_page_url_hint"),
            posted_date_hint=item.get("posted_date_hint"),
            verify_live_links=verify_live_links,
            transport=transport,
        )
        if is_new:
            created.append(rec)
        else:
            duplicates.append(rec)

    return {
        "parsed_candidates": len(candidates),
        "created": created,
        "duplicates": duplicates,
    }


async def sync_gmail_alerts_pipeline(
    db: Session,
    *,
    max_results: int = 10,
    access_token_override: str | None = None,
    verify_live_links: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    candidates = await fetch_gmail_job_alerts(
        max_results=max_results,
        access_token_override=access_token_override,
        transport=transport,
    )
    created: list[LinkedInOpportunity] = []
    duplicates: list[LinkedInOpportunity] = []

    for item in candidates:
        rec, is_new = await ingest_single_candidate(
            db,
            collection_source=item["collection_source"],
            post_url=item.get("post_url"),
            raw_text=item.get("raw_text"),
            raw_subject=item.get("raw_subject"),
            gmail_message_id=item.get("gmail_message_id"),
            title_hint=item.get("title_hint"),
            company_hint=item.get("company_hint"),
            location_hint=item.get("location_hint"),
            application_url_hint=item.get("application_url_hint"),
            career_page_url_hint=item.get("career_page_url_hint"),
            posted_date_hint=item.get("posted_date_hint"),
            verify_live_links=verify_live_links,
            transport=transport,
        )
        if is_new:
            created.append(rec)
        else:
            duplicates.append(rec)

    return {
        "fetched_candidates": len(candidates),
        "created": created,
        "duplicates": duplicates,
    }
