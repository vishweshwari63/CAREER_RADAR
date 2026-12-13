"""Transactional importer for verified coverage jobs from data/safe_verified_import_preview.json.

Defaults to --dry-run (no database writes). Rejects unverified, manual-review,
expired, duplicate, or invalid items, and preserves all existing jobs and sources.
"""

from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import SessionLocal
from backend.app.models.models import Company, Job, JobSkill, JobSource, ScanHistory
from import_approved_fresher_jobs import (
    _find_duplicate_job,
    _next_record_id_start,
    normalize_title,
    normalize_url,
)

DEFAULT_SAFE_PREVIEW = Path("data/safe_verified_import_preview.json")
DEFAULT_AUDIT_JOBS = Path("data/full_registry_audit_jobs.json")
ALLOWED_CATEGORIES = {"FRESHER", "INTERNSHIP", "GRADUATE_TRAINEE", "EXPERIENCED"}


def _category_to_job_fields(category: str) -> dict[str, str]:
    if category == "INTERNSHIP":
        return {
            "opportunity_type": "INTERNSHIP",
            "eligibility_status": "INTERNSHIP",
            "publication_status": "VERIFIED_ACTIVE",
            "review_status": "APPROVED",
        }
    if category == "GRADUATE_TRAINEE":
        return {
            "opportunity_type": "GRADUATE_TRAINEE",
            "eligibility_status": "FRESHER_ELIGIBLE",
            "publication_status": "VERIFIED_ACTIVE",
            "review_status": "APPROVED",
        }
    if category == "FRESHER":
        return {
            "opportunity_type": "EMPLOYMENT",
            "eligibility_status": "FRESHER_ELIGIBLE",
            "publication_status": "VERIFIED_ACTIVE",
            "review_status": "APPROVED",
        }
    return {
        "opportunity_type": "EMPLOYMENT",
        "eligibility_status": "NOT_FRESHER_ELIGIBLE",
        "publication_status": "VERIFIED_ACTIVE",
        "review_status": "APPROVED",
    }


def run_verified_coverage_import(
    *,
    db: Session | None = None,
    preview_path: Path = DEFAULT_SAFE_PREVIEW,
    audit_jobs_path: Path | None = DEFAULT_AUDIT_JOBS,
    dry_run: bool = True,
) -> dict[str, Any]:
    if not preview_path.exists():
        raise FileNotFoundError(f"Safe preview file not found: {preview_path}")

    preview = json.loads(preview_path.read_text(encoding="utf-8"))
    candidates = list(preview.get("verified_new_jobs_ready_for_import") or [])

    audit_by_url: dict[str, dict[str, Any]] = {}
    if audit_jobs_path and audit_jobs_path.exists():
        for raw in json.loads(audit_jobs_path.read_text(encoding="utf-8")):
            for k in ("source_url", "application_url"):
                nu = normalize_url(raw.get(k))
                if nu and nu not in audit_by_url:
                    audit_by_url[nu] = raw

    owns_session = db is None
    session = SessionLocal() if owns_session else db

    report: dict[str, Any] = {
        "dry_run": dry_run,
        "database_modified": False,
        "candidates_reviewed": len(candidates),
        "eligible_to_insert": [],
        "inserted": [],
        "skipped_unverified": [],
        "skipped_duplicates": [],
    }

    try:
        tx = (
            (session.begin_nested() if not owns_session and session.in_transaction() else session.begin())
            if not dry_run
            else nullcontext()
        )
        with tx:
            next_num = _next_record_id_start(session)
            scan_entry: ScanHistory | None = None
            if not dry_run:
                scan_entry = ScanHistory(
                    scan_type="VERIFIED_COVERAGE_IMPORT",
                    status="RUNNING",
                    records_discovered=len(candidates),
                    records_saved=0,
                    records_failed=0,
                    started_at=datetime.now(timezone.utc),
                )
                session.add(scan_entry)
                session.flush()

            for cand in candidates:
                category = str(cand.get("category") or "").upper()
                link_status = str(cand.get("application_link_status") or "").upper()
                if (
                    category not in ALLOWED_CATEGORIES
                    or not cand.get("employer_verified")
                    or link_status not in {"VALID_ACTIVE", "VALID_EMAIL"}
                ):
                    report["skipped_unverified"].append({
                        "company": cand.get("company"),
                        "job_title": cand.get("job_title"),
                        "reason": "Did not meet strict verified-only import policy",
                    })
                    continue

                company = session.get(Company, cand.get("company_id")) if cand.get("company_id") else None
                if company is None:
                    report["skipped_unverified"].append({
                        "company": cand.get("company"),
                        "job_title": cand.get("job_title"),
                        "reason": "Employer missing from companies table",
                    })
                    continue

                orig_url = cand.get("original_job_url")
                app_url = cand.get("application_url") or orig_url
                norm_urls = [u for u in dict.fromkeys([normalize_url(orig_url), normalize_url(app_url)]) if u]
                norm_role = normalize_title(cand.get("job_title"))

                dup_id, dup_reason = _find_duplicate_job(
                    session,
                    company_id=company.id,
                    normalized_role=norm_role,
                    candidate_urls=norm_urls,
                    existing_db_record_id=cand.get("duplicate_of_db_record_id"),
                )
                if dup_id:
                    report["skipped_duplicates"].append({
                        "company": company.name,
                        "job_title": cand.get("job_title"),
                        "existing_record_id": dup_id,
                        "reason": dup_reason,
                    })
                    continue

                audit_raw = next((audit_by_url[u] for u in norm_urls if u in audit_by_url), {})
                description = str(audit_raw.get("description") or "").strip() or (
                    f"{cand.get('job_title')} at {company.name}. Application URL: {app_url}"
                )
                skills = [str(s).strip() for s in (cand.get("required_skills") or []) if str(s).strip()]
                fields = _category_to_job_fields(category)
                rid = f"CR-{next_num:05d}"
                next_num += 1

                summary = {
                    "record_id": rid,
                    "company_id": company.id,
                    "company": company.name,
                    "job_title": cand.get("job_title"),
                    "category": category,
                    "application_url": app_url,
                }
                report["eligible_to_insert"].append(summary)
                if dry_run:
                    continue

                job = Job(
                    record_id=rid,
                    company_id=company.id,
                    job_title=str(cand.get("job_title") or "").strip(),
                    normalized_title=norm_role,
                    description=description,
                    source_type=str(audit_raw.get("source_type") or "CAREER_PAGE"),
                    extraction_status="success",
                    opportunity_type=fields["opportunity_type"],
                    eligibility_status=fields["eligibility_status"],
                    publication_status=fields["publication_status"],
                    review_status=fields["review_status"],
                    technologies=skills,
                    experience_mentions=list(cand.get("experience_mentions") or []),
                    quality_issues=[],
                    is_duplicate=False,
                )
                session.add(job)
                session.flush()

                seen_src: set[str] = set()
                for raw_u in [orig_url, app_url]:
                    nu = normalize_url(raw_u)
                    if not raw_u or not nu or nu in seen_src:
                        continue
                    seen_src.add(nu)
                    session.add(JobSource(job_id=rid, source_url=str(raw_u).strip(), canonical_url=nu, source_type=job.source_type))

                seen_sk: set[str] = set()
                for sk in skills:
                    if sk.lower() not in seen_sk:
                        seen_sk.add(sk.lower())
                        session.add(JobSkill(job_id=rid, skill_name=sk))

                report["inserted"].append(summary)

            if not dry_run:
                if scan_entry is not None:
                    scan_entry.status = "SUCCESS"
                    scan_entry.records_saved = len(report["inserted"])
                    scan_entry.completed_at = datetime.now(timezone.utc)
                session.flush()

        if not dry_run:
            report["database_modified"] = True
        return report
    except Exception:
        if not dry_run:
            session.rollback()
        raise
    finally:
        if owns_session:
            session.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Safe verified jobs importer (dry-run by default).")
    parser.add_argument("--preview-file", type=Path, default=DEFAULT_SAFE_PREVIEW)
    parser.add_argument("--audit-jobs-file", type=Path, default=DEFAULT_AUDIT_JOBS)
    parser.add_argument("--apply", action="store_true", help="Commit verified new jobs inside a transaction.")
    args = parser.parse_args()
    print(json.dumps(run_verified_coverage_import(preview_path=args.preview_file, audit_jobs_path=args.audit_jobs_file, dry_run=not args.apply), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
