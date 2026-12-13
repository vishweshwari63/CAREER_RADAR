"""Universal job importer for CareerRadar (IT & non-IT, all experience levels).

Defaults to --dry-run (no database writes).
Rules enforced:
- Never excludes a job because it is non-IT or experienced.
- Preserves all existing database jobs, sources, and skills.
- Deduplicates by canonical source/application URL and (company_id, normalized_title).
- Marks genuinely expired jobs with is_expired=True and publication_status='EXPIRED'
  so they are never presented as active.
- Rejects non-job marketing/location pages and training-institute ads.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import SessionLocal
from backend.app.discovery.job_review_pipeline import (
    GENERIC_TITLES,
    TRAINING_INSTITUTE_RE,
)
from backend.app.discovery.verified_coverage_audit import validate_employer_identity
from backend.app.matching.job_classifier import classify_job_universal
from backend.app.matching.job_normalizer import normalize_text, normalize_url
from backend.app.matching.profile import load_candidate_profile
from backend.app.models.models import Company, Job, JobSkill, JobSource, ScanHistory
from backend.app.routers.companies import (
    _get_category_lookup,
    extract_area_from_address,
    resolve_company_category,
)
from backend.app.scraper.job_content_extractor import (
    extract_graduation_years,
    extract_location,
    extract_opportunity_type,
    extract_qualifications,
)
from import_approved_fresher_jobs import (
    _find_duplicate_job,
    _next_record_id_start,
    normalize_title,
)

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_AUDIT_JOBS = BASE_DIR / "data" / "full_registry_audit_jobs.json"
DEFAULT_REVIEW_REPORT = BASE_DIR / "data" / "job_review_report.json"
DRY_RUN_IMPORT_REPORT = BASE_DIR / "data" / "universal_import_dry_run_report.json"

NON_JOB_LOCATION_OR_GENERIC_TITLES = GENERIC_TITLES | {
    "massachusetts",
    "new york",
    "oregon",
    "pennsylvania",
    "canada",
    "china",
    "hong kong",
    "india",
    "japan",
    "korea",
    "malaysia",
    "philippines",
    "bangalore and gurgaon",
    "business",
    "our application process",
    "a culture where learning, innovation, and you thrive",
    "culture",
    "life at data patterns",
    "training & development",
    "mission, vision and values",
    "internships",
    "internship",
    "careers",
    "career",
    "current openings",
}

TRAINING_AD_TITLE_RE = re.compile(
    r"\b(?:training\s+in\s+chennai|course\s+training|inplant\s+training|"
    r"internship\s+projects?|final\s+year\s+students\s+internship|"
    r"it\s+course\s+and\s+internship)\b",
    re.I,
)

MARKETING_BLOG_TITLE_RE = re.compile(
    r"^(?:reduce\s+\d+%|unlock\s+next-level|grow\.\s*create\.|build\s+a\s+future)",
    re.I,
)


def _clean_job_title(raw_title: str) -> str:
    title = re.sub(r"\s+", " ", (raw_title or "")).strip()
    title = re.sub(r"^(?:apply\s+now\s*:\s*|join\s+us\s+as\s+(?:a|an)\s+)", "", title, flags=re.I)
    title = re.sub(r"\s*\|\s*[^|]{3,50}$", "", title)
    title = re.sub(r"\s*[:\-]\s*$", "", title)
    return title.strip()


def run_universal_import(
    *,
    db: Session | None = None,
    audit_jobs_path: Path = DEFAULT_AUDIT_JOBS,
    review_report_path: Path = DEFAULT_REVIEW_REPORT,
    dry_run: bool = True,
) -> dict[str, Any]:
    if not audit_jobs_path.exists():
        raise FileNotFoundError(f"Audit jobs file not found: {audit_jobs_path}")

    raw_jobs: list[dict[str, Any]] = json.loads(audit_jobs_path.read_text(encoding="utf-8"))
    review_by_url: dict[str, dict[str, Any]] = {}
    if review_report_path.exists():
        rev = json.loads(review_report_path.read_text(encoding="utf-8"))
        for item in rev.get("jobs", []):
            for k in ("original_job_url", "direct_application_url"):
                nu = normalize_url(item.get(k))
                if nu and nu not in review_by_url:
                    review_by_url[nu] = item

    profile = load_candidate_profile()
    cat_lookup = _get_category_lookup()

    owns_session = db is None
    session = SessionLocal() if owns_session else db

    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry_run,
        "database_modified": False,
        "total_candidates_scanned": len(raw_jobs),
        "eligible_to_insert": [],
        "inserted": [],
        "skipped_non_job_or_training": [],
        "skipped_unverified_url_or_employer": [],
        "skipped_duplicates": [],
        "summary": {},
    }

    seen_batch_urls: set[str] = set()
    seen_batch_comp_titles: set[tuple[int, str]] = set()
    ind_counter = Counter()
    exp_counter = Counter()
    elig_counter = Counter()
    pub_counter = Counter()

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
                    scan_type="UNIVERSAL_JOB_IMPORT",
                    status="RUNNING",
                    records_discovered=len(raw_jobs),
                    records_saved=0,
                    records_failed=0,
                    started_at=datetime.now(timezone.utc),
                )
                session.add(scan_entry)
                session.flush()

            for raw in raw_jobs:
                company_name = str(raw.get("company") or "").strip()
                cleaned_title = _clean_job_title(str(raw.get("job_title") or ""))
                title_lower = normalize_text(cleaned_title)
                desc = str(raw.get("description") or "").strip()

                if not cleaned_title or title_lower in NON_JOB_LOCATION_OR_GENERIC_TITLES:
                    report["skipped_non_job_or_training"].append({
                        "company": company_name,
                        "job_title": raw.get("job_title"),
                        "reason": "Generic or non-job page title",
                    })
                    continue

                if TRAINING_INSTITUTE_RE.search(company_name) or TRAINING_AD_TITLE_RE.search(cleaned_title):
                    report["skipped_non_job_or_training"].append({
                        "company": company_name,
                        "job_title": cleaned_title,
                        "reason": "Training institute or course advertisement",
                    })
                    continue

                if MARKETING_BLOG_TITLE_RE.search(cleaned_title):
                    report["skipped_non_job_or_training"].append({
                        "company": company_name,
                        "job_title": cleaned_title,
                        "reason": "Marketing article or non-vacancy headline",
                    })
                    continue

                if raw.get("extraction_status") != "success" or len(desc) < 60:
                    report["skipped_non_job_or_training"].append({
                        "company": company_name,
                        "job_title": cleaned_title,
                        "reason": "Extraction failed or insufficient job description",
                    })
                    continue

                opp_type_raw = extract_opportunity_type(desc, cleaned_title)
                if opp_type_raw in {"unknown", "training_program"}:
                    report["skipped_non_job_or_training"].append({
                        "company": company_name,
                        "job_title": cleaned_title,
                        "reason": f"Not a confirmed job vacancy (type={opp_type_raw})",
                    })
                    continue

                opp_type = opp_type_raw.upper()

                company = (
                    session.get(Company, int(raw["company_id"]))
                    if raw.get("company_id") is not None
                    else session.scalar(select(Company).where(Company.name == company_name))
                )
                if company is None:
                    report["skipped_unverified_url_or_employer"].append({
                        "company": company_name,
                        "job_title": cleaned_title,
                        "reason": "Company not registered in companies table",
                    })
                    continue

                src_url = str(raw.get("source_url") or "").strip()
                app_url = str(raw.get("application_url") or src_url).strip()
                emp_ok, emp_reason = validate_employer_identity(company, app_url or src_url)
                if not emp_ok:
                    report["skipped_unverified_url_or_employer"].append({
                        "company": company.name,
                        "job_title": cleaned_title,
                        "reason": emp_reason,
                    })
                    continue

                norm_src = normalize_url(src_url)
                norm_app = normalize_url(app_url)
                rev_item = review_by_url.get(norm_app or "") or review_by_url.get(norm_src or "")
                link_val = (rev_item or {}).get("link_validation") or {}
                link_status = str(link_val.get("status") or "").upper()
                is_expired = bool(raw.get("is_expired")) or link_status == "EXPIRED_OR_CLOSED"

                if not is_expired and link_status in {"INVALID", "UNRELATED_REDIRECT", "WAF_OR_AUTH_BLOCKED", "LOW_CONFIDENCE_PAGE"}:
                    report["skipped_unverified_url_or_employer"].append({
                        "company": company.name,
                        "job_title": cleaned_title,
                        "reason": link_val.get("reason") or f"Link status {link_status}",
                    })
                    continue

                cand_urls = [u for u in dict.fromkeys([norm_src, norm_app]) if u]
                norm_role = normalize_title(cleaned_title)

                # In-batch deduplication
                if any(u in seen_batch_urls for u in cand_urls) or (company.id, norm_role) in seen_batch_comp_titles:
                    report["skipped_duplicates"].append({
                        "company": company.name,
                        "job_title": cleaned_title,
                        "reason": "Duplicate within import batch",
                    })
                    continue

                # Database deduplication
                dup_id, dup_reason = _find_duplicate_job(
                    session,
                    company_id=company.id,
                    normalized_role=norm_role,
                    candidate_urls=cand_urls,
                    existing_db_record_id=None,
                )
                if dup_id:
                    report["skipped_duplicates"].append({
                        "company": company.name,
                        "job_title": cleaned_title,
                        "existing_record_id": dup_id,
                        "reason": dup_reason,
                    })
                    continue

                for u in cand_urls:
                    seen_batch_urls.add(u)
                if norm_role:
                    seen_batch_comp_titles.add((company.id, norm_role))

                comp_cat = resolve_company_category(company, cat_lookup)
                quals = raw.get("required_qualifications") or extract_qualifications(f"{cleaned_title}\n{desc}")
                grad_years = raw.get("graduation_years") or extract_graduation_years(desc)
                loc = raw.get("location") or extract_location(desc) or company.city
                area = extract_area_from_address(company.city, loc) or extract_area_from_address(company.city, company.address)

                classified = classify_job_universal(
                    {
                        "job_title": cleaned_title,
                        "description": desc,
                        "opportunity_type": opp_type,
                        "experience_mentions": raw.get("experience_mentions") or [],
                        "technologies": raw.get("technologies") or [],
                        "skills": raw.get("skills_required") or [],
                        "required_qualifications": quals,
                        "graduation_years": grad_years,
                    },
                    profile=profile,
                    company_industry=comp_cat,
                )

                if is_expired:
                    pub_status = "EXPIRED"
                    rev_status = "EXPIRED"
                elif link_status in {"VALID_ACTIVE", "VALID_EMAIL"}:
                    pub_status = "VERIFIED_ACTIVE"
                    rev_status = "APPROVED"
                else:
                    pub_status = "UNVERIFIED"
                    rev_status = "PENDING_VERIFICATION"

                rid = f"CR-{next_num:05d}"
                next_num += 1

                ind_counter[classified["industry"]] += 1
                exp_counter[classified["experience_level"]] += 1
                elig_counter[classified["candidate_eligibility"]] += 1
                pub_counter[pub_status] += 1

                summary_row = {
                    "record_id": rid,
                    "company_id": company.id,
                    "company": company.name,
                    "job_title": cleaned_title,
                    "industry": classified["industry"],
                    "industries": classified["industries"],
                    "job_function": classified["job_function"],
                    "employment_type": classified["employment_type"],
                    "experience_level": classified["experience_level"],
                    "experience_min_months": classified["experience_min_months"],
                    "experience_max_months": classified["experience_max_months"],
                    "original_experience_text": classified["original_experience_text"],
                    "candidate_eligibility": classified["candidate_eligibility"],
                    "publication_status": pub_status,
                    "is_expired": is_expired,
                    "location": loc,
                    "area": area,
                    "salary_text": classified["salary_text"],
                    "application_url": app_url,
                }
                report["eligible_to_insert"].append(summary_row)

                if dry_run:
                    continue

                now = datetime.now(timezone.utc)
                job = Job(
                    record_id=rid,
                    company_id=company.id,
                    job_title=cleaned_title,
                    normalized_title=norm_role,
                    description=desc,
                    source_type=str(raw.get("source_type") or "CAREER_PAGE"),
                    extraction_status="success",
                    opportunity_type=opp_type,
                    employment_type=classified["employment_type"],
                    eligibility_status=classified["legacy_eligibility_status"],
                    candidate_eligibility=classified["candidate_eligibility"],
                    eligibility_reason=classified["eligibility_reason"],
                    publication_status=pub_status,
                    review_status=rev_status,
                    location=loc,
                    area=area,
                    experience_min_months=classified["experience_min_months"],
                    experience_max_months=classified["experience_max_months"],
                    experience_level=classified["experience_level"],
                    original_experience_text=classified["original_experience_text"],
                    industry=classified["industry"],
                    industries=classified["industries"],
                    job_function=classified["job_function"],
                    required_qualifications=quals,
                    graduation_years=grad_years,
                    salary_text=classified["salary_text"],
                    salary_min=classified["salary_min"],
                    salary_max=classified["salary_max"],
                    salary_currency=classified["salary_currency"],
                    application_url=app_url,
                    source_url=src_url,
                    ats_platform=raw.get("ats_platform") or company.ats_platform,
                    technologies=classified["skills"],
                    experience_mentions=list(raw.get("experience_mentions") or []),
                    quality_issues=[],
                    is_expired=is_expired,
                    is_duplicate=False,
                    first_discovered_at=now,
                    last_verified_at=now if pub_status == "VERIFIED_ACTIVE" else None,
                )
                session.add(job)
                session.flush()

                seen_src: set[str] = set()
                for raw_u in (src_url, app_url):
                    nu = normalize_url(raw_u)
                    if not raw_u or not nu or nu in seen_src:
                        continue
                    seen_src.add(nu)
                    session.add(
                        JobSource(
                            job_id=rid,
                            source_url=raw_u,
                            canonical_url=nu,
                            source_type=job.source_type,
                        )
                    )

                seen_sk: set[str] = set()
                for sk in classified["skills"]:
                    sk_clean = str(sk).strip()
                    if sk_clean and sk_clean.lower() not in seen_sk:
                        seen_sk.add(sk_clean.lower())
                        session.add(JobSkill(job_id=rid, skill_name=sk_clean))

                report["inserted"].append(summary_row)

            if not dry_run and scan_entry is not None:
                scan_entry.status = "SUCCESS"
                scan_entry.records_saved = len(report["inserted"])
                scan_entry.completed_at = datetime.now(timezone.utc)
                session.flush()

        if not dry_run:
            report["database_modified"] = True

        report["summary"] = {
            "eligible_to_insert": len(report["eligible_to_insert"]),
            "inserted": len(report["inserted"]),
            "skipped_non_job_or_training": len(report["skipped_non_job_or_training"]),
            "skipped_unverified_url_or_employer": len(report["skipped_unverified_url_or_employer"]),
            "skipped_duplicates": len(report["skipped_duplicates"]),
            "industry_breakdown": dict(ind_counter),
            "experience_level_breakdown": dict(exp_counter),
            "candidate_eligibility_breakdown": dict(elig_counter),
            "publication_status_breakdown": dict(pub_counter),
        }

        if owns_session:
            DRY_RUN_IMPORT_REPORT.parent.mkdir(parents=True, exist_ok=True)
            DRY_RUN_IMPORT_REPORT.write_text(
                json.dumps(report, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        return report
    except Exception:
        if not dry_run:
            session.rollback()
        raise
    finally:
        if owns_session:
            session.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Universal CareerRadar job importer (dry-run by default).")
    parser.add_argument("--apply", action="store_true", help="Commit new IT and non-IT jobs transactionally.")
    args = parser.parse_args()
    rep = run_universal_import(dry_run=not args.apply)
    print(json.dumps(rep["summary"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
