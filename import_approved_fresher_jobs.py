"""Transactional importer for verified fresher opportunities.

Strict safety guarantees:
1. Defaults to dry-run mode (zero database writes unless apply=True / --apply).
2. Only processes the READY_TO_APPLY bucket; never auto-imports INTERNSHIP,
   ELIGIBILITY_REVIEW, NOT_RELEVANT, or EXISTING_DATABASE_RECORD items.
3. Deduplicates against existing jobs by URL (canonical/source) and
   (company_id, normalized_title) while preserving all existing verified
   Company, Job, and JobSource rows untouched.
4. Executes inside a single database transaction with explicit rollback on
   any failure so partial imports cannot happen.
"""

from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Callable
from urllib.parse import urlparse, urlunparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import SessionLocal
from backend.app.models.models import Company, Job, JobSkill, JobSource, ScanHistory

DEFAULT_PREVIEW_PATH = Path("data/fresher_import_preview.json")
DEFAULT_AUDIT_JOBS_PATH = Path("data/full_registry_audit_jobs.json")

NEVER_AUTO_IMPORT_BUCKETS = (
    "INTERNSHIP",
    "ELIGIBILITY_REVIEW",
    "NOT_RELEVANT",
    "EXISTING_DATABASE_RECORD",
)


def normalize_url(url: str | None) -> str | None:
    if not url:
        return None
    raw = str(url).strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    path = parsed.path.rstrip("/") or ""
    normalized = parsed._replace(
        scheme=parsed.scheme.lower(),
        netloc=parsed.netloc.lower(),
        path=path,
        fragment="",
    )
    return urlunparse(normalized)


def normalize_title(title: str | None) -> str:
    if not title:
        return ""
    cleaned = re.sub(r"[^a-z0-9+.#]+", " ", str(title).lower())
    return " ".join(cleaned.split())


def parse_record_number(record_id: str | None) -> int:
    if not record_id:
        return 0
    match = re.match(r"^CR-(\d+)$", str(record_id).strip())
    return int(match.group(1)) if match else 0


def map_classification_to_job_fields(candidate: dict[str, Any]) -> dict[str, str]:
    classification = str(candidate.get("classification") or "").upper()
    verification_status = str(candidate.get("verification_status") or "").upper()
    role = str(candidate.get("role") or "")
    lower_role = role.lower()

    if "intern" in lower_role or classification == "INTERNSHIP":
        opportunity_type = "INTERNSHIP"
    elif "trainee" in lower_role or "graduate engineer" in lower_role:
        opportunity_type = "GRADUATE_TRAINEE"
    else:
        opportunity_type = "EMPLOYMENT"

    if verification_status == "VERIFIED_READY_TO_APPLY" or classification == "READY_TO_APPLY":
        eligibility_status = "FRESHER_ELIGIBLE"
        publication_status = "VERIFIED_ACTIVE"
        review_status = "APPROVED"
    else:
        eligibility_status = "REVIEW_REQUIRED"
        publication_status = "UNVERIFIED"
        review_status = "NEEDS_REVIEW"

    return {
        "opportunity_type": opportunity_type,
        "eligibility_status": eligibility_status,
        "publication_status": publication_status,
        "review_status": review_status,
    }


def _load_audit_job_lookup(audit_jobs_path: Path | None) -> dict[str, dict[str, Any]]:
    if not audit_jobs_path or not audit_jobs_path.exists():
        return {}
    raw = json.loads(audit_jobs_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        return {}
    lookup: dict[str, dict[str, Any]] = {}
    for row in raw:
        if not isinstance(row, dict):
            continue
        for url_key in ("source_url", "application_url"):
            norm = normalize_url(row.get(url_key))
            if norm and norm not in lookup:
                lookup[norm] = row
        company_id = row.get("company_id")
        norm_title = normalize_title(row.get("job_title"))
        if company_id is not None and norm_title:
            composite = f"{company_id}::{norm_title}"
            lookup.setdefault(composite, row)
    return lookup


def _resolve_existing_company(db: Session, candidate: dict[str, Any]) -> Company | None:
    company_id = candidate.get("company_id")
    if company_id is not None:
        company = db.get(Company, int(company_id))
        if company is not None:
            return company
    company_name = str(candidate.get("company") or "").strip()
    if company_name:
        return db.scalar(select(Company).where(Company.name == company_name))
    return None


def _find_duplicate_job(
    db: Session,
    *,
    company_id: int | None,
    normalized_role: str,
    candidate_urls: list[str],
    existing_db_record_id: str | None,
) -> tuple[str | None, str | None]:
    if existing_db_record_id:
        existing_by_id = db.get(Job, existing_db_record_id)
        if existing_by_id is not None:
            return existing_by_id.record_id, "Matched existing_db_record_id"

    if candidate_urls:
        sources = db.scalars(select(JobSource)).all()
        url_set = set(candidate_urls)
        for src in sources:
            src_norm = normalize_url(src.canonical_url or src.source_url)
            raw_norm = normalize_url(src.source_url)
            if (src_norm and src_norm in url_set) or (raw_norm and raw_norm in url_set):
                return src.job_id, f"Matched existing JobSource URL ({src.source_url})"

    if company_id is not None and normalized_role:
        company_jobs = db.scalars(select(Job).where(Job.company_id == company_id)).all()
        for existing_job in company_jobs:
            existing_norm = normalize_title(existing_job.normalized_title or existing_job.job_title)
            if existing_norm == normalized_role:
                return (
                    existing_job.record_id,
                    f"Matched existing job for company_id={company_id} and title={existing_job.job_title}",
                )

    return None, None


def _next_record_id_start(db: Session) -> int:
    existing_ids = db.scalars(select(Job.record_id)).all()
    max_num = 0
    for rid in existing_ids:
        max_num = max(max_num, parse_record_number(rid))
    return max_num + 1


def _build_description(candidate: dict[str, Any], audit_record: dict[str, Any] | None) -> str:
    if audit_record and str(audit_record.get("description") or "").strip():
        return str(audit_record["description"]).strip()
    parts = [
        f"Role: {candidate.get('role')}",
        f"Company: {candidate.get('company')}",
        f"Location: {candidate.get('location') or candidate.get('city') or 'Unspecified'}",
        f"Experience: {candidate.get('experience') or 'Fresher (0 years)'}",
    ]
    grad = candidate.get("graduation_eligibility") or {}
    if isinstance(grad, dict) and grad.get("reason"):
        parts.append(f"Graduation eligibility: {grad['reason']}")
    if candidate.get("application_url"):
        parts.append(f"Application URL: {candidate['application_url']}")
    return "\n".join(parts)


def run_fresher_import(
    *,
    db: Session | None = None,
    preview_path: Path = DEFAULT_PREVIEW_PATH,
    audit_jobs_path: Path | None = DEFAULT_AUDIT_JOBS_PATH,
    dry_run: bool = True,
    on_before_commit: Callable[[Session, list[dict[str, Any]]], None] | None = None,
) -> dict[str, Any]:
    """Import approved READY_TO_APPLY opportunities inside one transaction."""
    if not preview_path.exists():
        raise FileNotFoundError(f"Preview file not found: {preview_path}")

    preview = json.loads(preview_path.read_text(encoding="utf-8"))
    buckets = preview.get("buckets") or {}
    ready_items = list(buckets.get("READY_TO_APPLY") or [])
    audit_lookup = _load_audit_job_lookup(audit_jobs_path)

    owns_session = db is None
    session = SessionLocal() if owns_session else db

    skipped_policy = {
        bucket: len(buckets.get(bucket) or [])
        for bucket in NEVER_AUTO_IMPORT_BUCKETS
    }

    report: dict[str, Any] = {
        "dry_run": dry_run,
        "database_modified": False,
        "rolled_back": False,
        "preview_file": str(preview_path),
        "candidates_reviewed": len(ready_items),
        "skipped_by_policy": skipped_policy,
        "eligible_to_insert": [],
        "inserted": [],
        "skipped_duplicates": [],
        "skipped_unverified": [],
        "errors": [],
    }

    try:
        tx_context = (
            session.begin_nested()
            if not owns_session and session.in_transaction()
            else session.begin()
        ) if not dry_run else nullcontext()

        with tx_context:
            next_num = _next_record_id_start(session)
            scan_entry: ScanHistory | None = None
            if not dry_run:
                scan_entry = ScanHistory(
                    scan_type="FRESHER_CURATED_IMPORT",
                    status="RUNNING",
                    records_discovered=len(ready_items),
                    records_saved=0,
                    records_failed=0,
                    started_at=datetime.now(timezone.utc),
                )
                session.add(scan_entry)
                session.flush()

            for candidate in ready_items:
                role = str(candidate.get("role") or "").strip()
                company_name = str(candidate.get("company") or "").strip()
                norm_job_url = normalize_url(candidate.get("job_url"))
                norm_app_url = normalize_url(candidate.get("application_url"))
                candidate_urls = [u for u in dict.fromkeys([norm_job_url, norm_app_url]) if u]

                if not role or not candidate.get("employer_url_verified") or not candidate_urls:
                    report["skipped_unverified"].append(
                        {
                            "company": company_name,
                            "role": role,
                            "reason": "Missing verified employer URL or role title",
                        }
                    )
                    continue

                if candidate.get("already_in_db"):
                    report["skipped_duplicates"].append(
                        {
                            "company": company_name,
                            "role": role,
                            "existing_record_id": candidate.get("existing_db_record_id"),
                            "reason": "Flagged already_in_db in preview",
                        }
                    )
                    continue

                company = _resolve_existing_company(session, candidate)
                if company is None:
                    report["skipped_unverified"].append(
                        {
                            "company": company_name,
                            "company_id": candidate.get("company_id"),
                            "role": role,
                            "reason": "Employer not present in existing companies table (existing records preserved)",
                        }
                    )
                    continue

                norm_role = normalize_title(role)
                dup_record_id, dup_reason = _find_duplicate_job(
                    session,
                    company_id=company.id,
                    normalized_role=norm_role,
                    candidate_urls=candidate_urls,
                    existing_db_record_id=candidate.get("existing_db_record_id"),
                )
                if dup_record_id:
                    report["skipped_duplicates"].append(
                        {
                            "company": company.name,
                            "role": role,
                            "existing_record_id": dup_record_id,
                            "reason": dup_reason,
                        }
                    )
                    continue

                audit_record = None
                for url in candidate_urls:
                    if url in audit_lookup:
                        audit_record = audit_lookup[url]
                        break
                if audit_record is None and norm_role:
                    audit_record = audit_lookup.get(f"{company.id}::{norm_role}")

                proposed_record_id = f"CR-{next_num:05d}"
                next_num += 1
                fields = map_classification_to_job_fields(candidate)
                skills = [str(s).strip() for s in (candidate.get("skills") or []) if str(s).strip()]
                exp_mentions = (
                    list(audit_record.get("experience_mentions") or [])
                    if audit_record
                    else ([str(candidate["experience"])] if candidate.get("experience") else [])
                )
                source_type = (
                    str(audit_record.get("source_type"))
                    if audit_record and audit_record.get("source_type")
                    else "CAREER_PAGE"
                )
                description = _build_description(candidate, audit_record)

                planned_summary = {
                    "record_id": proposed_record_id,
                    "company_id": company.id,
                    "company": company.name,
                    "job_title": role,
                    "city": candidate.get("city") or company.city,
                    "opportunity_type": fields["opportunity_type"],
                    "eligibility_status": fields["eligibility_status"],
                    "publication_status": fields["publication_status"],
                    "review_status": fields["review_status"],
                    "job_url": candidate.get("job_url"),
                    "application_url": candidate.get("application_url"),
                    "skills": skills,
                }
                report["eligible_to_insert"].append(planned_summary)

                if dry_run:
                    continue

                job = Job(
                    record_id=proposed_record_id,
                    company_id=company.id,
                    job_title=role,
                    normalized_title=norm_role,
                    description=description,
                    source_type=source_type,
                    extraction_status="success",
                    opportunity_type=fields["opportunity_type"],
                    eligibility_status=fields["eligibility_status"],
                    publication_status=fields["publication_status"],
                    review_status=fields["review_status"],
                    technologies=skills,
                    experience_mentions=exp_mentions,
                    quality_issues=[],
                    is_duplicate=False,
                    duplicate_of=None,
                )
                session.add(job)
                session.flush()

                seen_src_urls: set[str] = set()
                for raw_url in [candidate.get("job_url"), candidate.get("application_url")]:
                    norm = normalize_url(raw_url)
                    if not raw_url or not norm or norm in seen_src_urls:
                        continue
                    seen_src_urls.add(norm)
                    session.add(
                        JobSource(
                            job_id=job.record_id,
                            source_url=str(raw_url).strip(),
                            canonical_url=norm,
                            source_type=source_type,
                        )
                    )

                seen_skills: set[str] = set()
                for skill_name in skills:
                    lower_skill = skill_name.lower()
                    if lower_skill in seen_skills:
                        continue
                    seen_skills.add(lower_skill)
                    session.add(JobSkill(job_id=job.record_id, skill_name=skill_name))

                report["inserted"].append(planned_summary)

            if not dry_run:
                if on_before_commit is not None:
                    on_before_commit(session, report["inserted"])
                if scan_entry is not None:
                    scan_entry.status = "SUCCESS"
                    scan_entry.records_saved = len(report["inserted"])
                    scan_entry.completed_at = datetime.now(timezone.utc)
                session.flush()

        if not dry_run:
            report["database_modified"] = True
        return report

    except Exception as exc:
        if not dry_run:
            session.rollback()
            report["rolled_back"] = True
            report["database_modified"] = False
            report["inserted"] = []
        report["errors"].append(str(exc))
        raise
    finally:
        if owns_session:
            session.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Transactional fresher opportunity importer (dry-run by default)."
    )
    parser.add_argument(
        "--preview-file",
        type=Path,
        default=DEFAULT_PREVIEW_PATH,
        help="Path to fresher_import_preview.json",
    )
    parser.add_argument(
        "--audit-jobs-file",
        type=Path,
        default=DEFAULT_AUDIT_JOBS_PATH,
        help="Path to full_registry_audit_jobs.json for description enrichment",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Execute PostgreSQL writes inside a transaction. Omit for dry-run.",
    )
    args = parser.parse_args()

    result = run_fresher_import(
        preview_path=args.preview_file,
        audit_jobs_path=args.audit_jobs_file,
        dry_run=not args.apply,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
