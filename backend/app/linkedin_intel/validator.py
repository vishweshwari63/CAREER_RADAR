"""Phase 4 — Employer verification, link validation, expiry, deduplication, and scam checks."""

from __future__ import annotations

from datetime import date, datetime
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.discovery.company_discovery import normalize_company_name
from backend.app.discovery.job_review_pipeline import (
    ATS_OR_FORM_HOSTS,
    _get_root_domain,
    evaluate_application_response,
)
from backend.app.linkedin_intel.extractor import clean_extracted_url, is_linkedin_url
from backend.app.matching.job_normalizer import normalize_text, normalize_url
from backend.app.models.models import Company, Job, JobSource, LinkedInOpportunity

EXPIRED_TEXT_RE = re.compile(
    r"\b(?:no\s+longer\s+accepting\s+applications|position\s+has\s+been\s+filled|"
    r"applications?\s+closed|job\s+(?:is\s+)?expired|posting\s+closed|vacancy\s+closed|"
    r"last\s+date\s+passed)\b",
    re.I,
)


def _match_existing_company(db: Session, extracted: dict[str, Any]) -> Company | None:
    company_name = (extracted.get("company_name") or "").strip()
    norm_target = normalize_company_name(company_name) if company_name else ""

    app_url = extracted.get("career_page_url") or extracted.get("application_url")
    app_root = _get_root_domain(app_url) if app_url and not is_linkedin_url(app_url) else ""

    companies = db.scalars(select(Company)).all()
    if norm_target:
        for comp in companies:
            if normalize_company_name(comp.name) == norm_target:
                return comp

    if app_root and not any(app_root == h or app_root.endswith("." + h) for h in ATS_OR_FORM_HOSTS):
        for comp in companies:
            comp_root = _get_root_domain(comp.website)
            career_root = _get_root_domain(comp.career_url)
            if app_root and (app_root == comp_root or app_root == career_root):
                return comp

    return None


def _check_existing_careerradar_duplicate(
    db: Session,
    *,
    matched_company: Company | None,
    normalized_title: str,
    candidate_urls: list[str],
) -> tuple[bool, str | None, str | None]:
    norm_urls = {normalize_url(u) for u in candidate_urls if u and not is_linkedin_url(u)}
    norm_urls.discard(None)

    if norm_urls:
        sources = db.scalars(select(JobSource)).all()
        for src in sources:
            src_canon = normalize_url(src.canonical_url or src.source_url)
            src_raw = normalize_url(src.source_url)
            if (src_canon and src_canon in norm_urls) or (src_raw and src_raw in norm_urls):
                return True, src.job_id, f"Matches existing CareerRadar job {src.job_id} by URL"

    if matched_company is not None and normalized_title:
        comp_jobs = db.scalars(select(Job).where(Job.company_id == matched_company.id)).all()
        for job in comp_jobs:
            if normalize_text(job.normalized_title or job.job_title) == normalized_title:
                return (
                    True,
                    job.record_id,
                    f"Matches existing CareerRadar job {job.record_id} ({job.job_title}) at {matched_company.name}",
                )

    return False, None, None


def _parse_deadline_expired(deadline: str | None) -> bool:
    if not deadline:
        return False
    cleaned = deadline.strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y"):
        try:
            dt = datetime.strptime(cleaned, fmt).date()
            return dt < date.today()
        except ValueError:
            continue
    return False


async def validate_linkedin_opportunity(
    db: Session,
    *,
    extracted: dict[str, Any],
    classification_result: dict[str, Any],
    raw_text: str | None = None,
    verify_live_links: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Validate employer identity, URLs, expiry, duplicates, and suspicious flags."""
    notes: list[str] = []
    suspicious_flags = list(classification_result.get("suspicious_flags") or [])

    matched_company = _match_existing_company(db, extracted)
    employer_verified = False
    official_website_url: str | None = None

    if matched_company is not None:
        official_website_url = clean_extracted_url(matched_company.website)
        if matched_company.verification_status == "CAREER_PAGE_FOUND" and matched_company.career_url:
            employer_verified = True
            notes.append(f"Matched verified company record: {matched_company.name} (ID {matched_company.id})")
        elif official_website_url:
            employer_verified = True
            notes.append(f"Matched registered employer: {matched_company.name} ({official_website_url})")
    else:
        notes.append("Employer not yet matched to an official registered company website")

    app_url = extracted.get("application_url") or extracted.get("career_page_url")
    candidate_urls = [
        u for u in [app_url, extracted.get("career_page_url"), extracted.get("original_post_url")] if u
    ]

    # Validate application link domain vs official employer / authorized ATS
    app_link_status = "UNVERIFIED"
    is_expired = bool(EXPIRED_TEXT_RE.search(raw_text or "") or _parse_deadline_expired(extracted.get("deadline")))
    if is_expired:
        app_link_status = "EXPIRED"
        notes.append("Opportunity text or deadline indicates closed/expired posting")

    if app_url and not is_linkedin_url(app_url):
        host = (urlparse(app_url).hostname or "").lower()
        app_root = _get_root_domain(app_url)
        is_ats = any(host == h or host.endswith("." + h) for h in ATS_OR_FORM_HOSTS)
        if is_ats:
            employer_verified = employer_verified or bool(extracted.get("company_name"))
            app_link_status = "ACTIVE" if not is_expired else "EXPIRED"
            notes.append(f"Uses recognized ATS / hiring platform ({host})")
        elif official_website_url and app_root == _get_root_domain(official_website_url):
            employer_verified = True
            app_link_status = "ACTIVE" if not is_expired else "EXPIRED"
            notes.append(f"Application URL matches official employer domain ({app_root})")

        if verify_live_links and not is_expired:
            try:
                async with httpx.AsyncClient(
                    transport=transport,
                    headers={"User-Agent": "CareerRadar/1.0 (+link validator)"},
                    follow_redirects=True,
                    timeout=12,
                ) as client:
                    resp = await client.get(app_url)
                    eval_res = evaluate_application_response(
                        app_url,
                        resp.status_code,
                        str(resp.url),
                        resp.text or "",
                        extracted.get("job_title") or "",
                    )
                    if eval_res["status"] == "EXPIRED_OR_CLOSED":
                        is_expired = True
                        app_link_status = "EXPIRED"
                        notes.append(eval_res["reason"])
                    elif eval_res["status"] == "UNRELATED_REDIRECT":
                        app_link_status = "INVALID"
                        suspicious_flags.append(eval_res["reason"])
                    elif eval_res["status"] == "WAF_OR_AUTH_BLOCKED":
                        app_link_status = "AUTH_WALL"
                        notes.append(eval_res["reason"])
                    elif eval_res["active"]:
                        app_link_status = "ACTIVE"
                    else:
                        app_link_status = "INVALID"
                        notes.append(eval_res["reason"])
            except Exception:
                notes.append("Live application link check timed out or failed")

    # Never mark verified solely because someone posted it on LinkedIn
    post_or_app_url = app_url or extracted.get("original_post_url")
    if not employer_verified and is_linkedin_url(post_or_app_url):
        notes.append("Post link only; official employer website or ATS application URL not yet verified")

    # Recruiter email check vs official website domain
    recruiter_email = extracted.get("recruiter_email")
    if recruiter_email and official_website_url:
        email_domain = recruiter_email.split("@", 1)[1].lower()
        official_root = _get_root_domain(official_website_url)
        if email_domain == official_root or email_domain.endswith("." + official_root):
            employer_verified = True
            notes.append(f"Recruiter email matches official company domain ({email_domain})")

    is_dup_existing, dup_record_id, dup_reason = _check_existing_careerradar_duplicate(
        db,
        matched_company=matched_company,
        normalized_title=extracted.get("normalized_title") or "",
        candidate_urls=candidate_urls,
    )
    if is_dup_existing and dup_reason:
        notes.append(dup_reason)

    # Compute final verification_status
    if suspicious_flags or classification_result.get("classification") == "SUSPICIOUS_OR_UNVERIFIED":
        verification_status = "SUSPICIOUS"
    elif is_expired:
        verification_status = "EXPIRED"
    elif employer_verified and app_link_status == "ACTIVE":
        verification_status = "VERIFIED"
    else:
        verification_status = "NEEDS_VERIFICATION"

    return {
        "matched_company_id": matched_company.id if matched_company else None,
        "employer_verified": employer_verified,
        "official_website_url": official_website_url or (matched_company.career_url if matched_company else None),
        "application_link_status": app_link_status,
        "verification_status": verification_status,
        "is_expired": is_expired,
        "is_duplicate_of_existing": is_dup_existing,
        "duplicate_job_record_id": dup_record_id,
        "suspicious_flags": suspicious_flags,
        "validation_notes": notes,
    }
