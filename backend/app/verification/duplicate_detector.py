"""Phase 6 — Non-Destructive Cross-Source Duplicate Detection."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.discovery.company_discovery import normalize_company_name
from backend.app.linkedin_intel.extractor import clean_extracted_url, extract_linkedin_job_id
from backend.app.matching.job_normalizer import normalize_text, normalize_url
from backend.app.models.models import Company, Job, JobSource, LinkedInOpportunity
from backend.app.verification.url_resolver import extract_ats_job_id


def _canon(url: str | None) -> str | None:
    cleaned = clean_extracted_url(url)
    if not cleaned:
        return None
    return normalize_url(cleaned)


def detect_opportunity_duplicates(
    db: Session,
    *,
    exclude_job_record_id: str | None = None,
    exclude_linkedin_id: int | None = None,
    company_name: str | None = None,
    job_title: str | None = None,
    location: str | None = None,
    source_url: str | None = None,
    application_url: str | None = None,
) -> dict[str, Any]:
    """Identify duplicate candidates across jobs and linkedin_opportunities without deleting or merging."""
    candidates: list[dict[str, Any]] = []
    seen_refs: set[tuple[str, str]] = set()

    target_li_id = extract_linkedin_job_id(source_url) or extract_linkedin_job_id(application_url)
    target_ats_id = extract_ats_job_id(application_url) or extract_ats_job_id(source_url)
    target_canon_urls = {u for u in (_canon(source_url), _canon(application_url)) if u}
    norm_company = normalize_company_name(company_name or "") if company_name else ""
    norm_title = normalize_text(job_title or "") if job_title else ""
    norm_loc = normalize_text(location or "") if location else ""

    def add_candidate(entity_type: str, entity_id: str, title: str, reason: str) -> None:
        ref = (entity_type, entity_id)
        if ref not in seen_refs:
            seen_refs.add(ref)
            candidates.append(
                {
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "job_title": title,
                    "reason": reason,
                }
            )

    # 1. Inspect jobs + job_sources
    companies_by_id = {c.id: c.name for c in db.scalars(select(Company)).all()}
    job_sources_by_job: dict[str, list[JobSource]] = {}
    for src in db.scalars(select(JobSource)).all():
        job_sources_by_job.setdefault(src.job_id, []).append(src)

    for job in db.scalars(select(Job)).all():
        if exclude_job_record_id and job.record_id == exclude_job_record_id:
            continue
        job_urls = [job.application_url, job.source_url] + [
            s.canonical_url or s.source_url for s in job_sources_by_job.get(job.record_id, [])
        ]
        job_li_ids = {extract_linkedin_job_id(u) for u in job_urls if u} - {None}
        job_ats_ids = {extract_ats_job_id(u) for u in job_urls if u} - {None}
        job_canon = {_canon(u) for u in job_urls if u} - {None}

        if target_li_id and target_li_id in job_li_ids:
            add_candidate("JOB", job.record_id, job.job_title, f"Same LinkedIn numeric job ID ({target_li_id})")
            continue
        if target_ats_id and target_ats_id in job_ats_ids:
            add_candidate("JOB", job.record_id, job.job_title, f"Same ATS job ID ({target_ats_id})")
            continue
        if target_canon_urls and target_canon_urls.intersection(job_canon):
            add_candidate("JOB", job.record_id, job.job_title, "Same canonical application/source URL")
            continue

        comp_name = companies_by_id.get(job.company_id, "")
        job_comp = normalize_company_name(comp_name) if comp_name else ""
        job_title_norm = normalize_text(job.normalized_title or job.job_title)
        job_loc_norm = normalize_text(job.location or "")
        if norm_company and norm_title and job_comp == norm_company and job_title_norm == norm_title:
            if not norm_loc or not job_loc_norm or norm_loc == job_loc_norm:
                add_candidate("JOB", job.record_id, job.job_title, "Same company, normalized title, and location")

    # 2. Inspect linkedin_opportunities
    try:
        li_rows = db.scalars(select(LinkedInOpportunity)).all()
    except Exception:
        li_rows = []

    for row in li_rows:
        if exclude_linkedin_id is not None and row.id == exclude_linkedin_id:
            continue
        row_urls = [row.source_url, row.application_url]
        row_li_ids = {extract_linkedin_job_id(u) for u in row_urls if u} - {None}
        row_ats_ids = {extract_ats_job_id(u) for u in row_urls if u} - {None}
        row_canon = {_canon(u) for u in row_urls if u} - {None}

        if target_li_id and target_li_id in row_li_ids:
            add_candidate("LINKEDIN_OPPORTUNITY", str(row.id), row.job_title, f"Same LinkedIn numeric job ID ({target_li_id})")
            continue
        if target_ats_id and target_ats_id in row_ats_ids:
            add_candidate("LINKEDIN_OPPORTUNITY", str(row.id), row.job_title, f"Same ATS job ID ({target_ats_id})")
            continue
        if target_canon_urls and target_canon_urls.intersection(row_canon):
            add_candidate("LINKEDIN_OPPORTUNITY", str(row.id), row.job_title, "Same canonical URL")
            continue

        row_comp = normalize_company_name(row.company_name or "") if row.company_name else ""
        row_title_norm = normalize_text(row.normalized_title or row.job_title)
        row_loc_norm = normalize_text(row.location or "")
        if norm_company and norm_title and row_comp == norm_company and row_title_norm == norm_title:
            if not norm_loc or not row_loc_norm or norm_loc == row_loc_norm:
                add_candidate("LINKEDIN_OPPORTUNITY", str(row.id), row.job_title, "Same company, normalized title, and location")

    primary_dup = next((c for c in candidates if c["entity_type"] == "JOB"), candidates[0] if candidates else None)
    return {
        "is_duplicate": bool(candidates),
        "duplicate_of": primary_dup["entity_id"] if primary_dup else None,
        "duplicate_candidates": candidates,
        "match_reasons": list(dict.fromkeys(c["reason"] for c in candidates)),
    }
