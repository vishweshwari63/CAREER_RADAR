"""Audit all 433 extracted jobs, validate employer identity & URLs, and generate a safe import preview."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select

from backend.app.core.database import SessionLocal
from backend.app.discovery.job_review_pipeline import (
    ATS_OR_FORM_HOSTS,
    _get_root_domain,
)
from backend.app.matching.job_normalizer import normalize_text, normalize_url
from backend.app.models.models import Company, Job, JobSource

BASE_DIR = Path(__file__).resolve().parents[3]
RAW_433_FILE = BASE_DIR / "data" / "full_registry_audit_jobs.json"
REVIEW_REPORT_FILE = BASE_DIR / "data" / "job_review_report.json"
SOURCE_REGISTRY_FILE = BASE_DIR / "data" / "source_registry.json"
JOB_BOARD_REPORT_FILE = BASE_DIR / "data" / "job_board_collection_report.json"
ATS_REPORT_FILE = BASE_DIR / "data" / "ats_collection_report.json"

AUDIT_433_OUTPUT_FILE = BASE_DIR / "data" / "audit_433_jobs_report.json"
SAFE_PREVIEW_OUTPUT_FILE = BASE_DIR / "data" / "safe_verified_import_preview.json"
PORTAL_AUDIT_OUTPUT_FILE = BASE_DIR / "data" / "portal_integration_audit.json"

CATEGORIES = (
    "FRESHER",
    "INTERNSHIP",
    "GRADUATE_TRAINEE",
    "EXPERIENCED",
    "NEEDS_MANUAL_REVIEW",
    "EXPIRED",
    "DUPLICATE",
    "INVALID",
)


def _strip_mailto_query(url: str) -> str:
    addr = url[len("mailto:"):].split("?", 1)[0].strip()
    return addr.split("@", 1)[-1].lower() if "@" in addr else ""


def validate_employer_identity(
    company: Company | None,
    candidate_url: str | None,
) -> tuple[bool, str]:
    if company is None:
        return False, "Employer not found in registered PostgreSQL companies table"
    if not candidate_url:
        return False, "Missing application/source URL"

    if candidate_url.lower().startswith("mailto:"):
        mail_domain = _strip_mailto_query(candidate_url)
        comp_root = _get_root_domain(company.website)
        if mail_domain and comp_root and (mail_domain == comp_root or mail_domain.endswith("." + comp_root)):
            return True, f"Official employer email domain ({mail_domain})"
        return False, f"Email domain ({mail_domain}) does not match employer domain ({comp_root})"

    host = (urlparse(candidate_url).hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in ATS_OR_FORM_HOSTS):
        return True, f"Authorized ATS / hiring platform ({host})"

    app_root = _get_root_domain(candidate_url)
    comp_root = _get_root_domain(company.website) if company.website else ""
    career_root = _get_root_domain(company.career_url) if company.career_url else ""
    if app_root and (app_root == comp_root or app_root == career_root):
        return True, f"Matches registered employer domain ({app_root})"

    return False, f"Application domain ({app_root}) differs from registered employer ({comp_root or career_root})"


def audit_portal_integrations(db_companies: list[Company]) -> dict[str, Any]:
    registry = (
        json.loads(SOURCE_REGISTRY_FILE.read_text(encoding="utf-8"))
        if SOURCE_REGISTRY_FILE.exists()
        else []
    )
    jb_report = (
        json.loads(JOB_BOARD_REPORT_FILE.read_text(encoding="utf-8"))
        if JOB_BOARD_REPORT_FILE.exists()
        else {}
    )
    ats_report = (
        json.loads(ATS_REPORT_FILE.read_text(encoding="utf-8"))
        if ATS_REPORT_FILE.exists()
        else {}
    )

    ats_db_counts = Counter(c.ats_platform for c in db_companies if c.ats_platform)

    working_adapters = [
        {
            "name": "GreenhouseAdapter",
            "category": "ATS",
            "status": "WORKING",
            "companies_detected_in_db": ats_db_counts.get("Greenhouse", 0),
            "notes": "Public Greenhouse boards JSON API adapter ready",
        },
        {
            "name": "LeverAdapter",
            "category": "ATS",
            "status": "WORKING",
            "companies_detected_in_db": ats_db_counts.get("Lever", 0),
            "notes": "Public Lever postings JSON API adapter ready",
        },
        {
            "name": "WorkdayAdapter",
            "category": "ATS",
            "status": "RATE_LIMITED_READY",
            "companies_detected_in_db": ats_db_counts.get("Workday", 0),
            "notes": "Public Workday CXS adapter implemented with bounded 429 retry/backoff; Temenos hit HTTP 429 in last run",
            "last_run_result": ats_report.get("results", []),
        },
        {
            "name": "Company Career Page Pipeline (HTTPX + Playwright SPA + PDF)",
            "category": "COMPANY_CAREER_PAGES",
            "status": "WORKING",
            "companies_detected_in_db": sum(1 for c in db_companies if bool(c.career_url)),
            "notes": "Primary verified job source across static HTML, sitemapindex, SPA, and PDF descriptions",
        },
        {
            "name": "LinkedIn Job Post Intelligence (Authorized Gmail OAuth + Manual Intake)",
            "category": "AUTHORIZED_INGESTION",
            "status": "READY_PENDING_OAUTH_AND_MIGRATION",
            "companies_detected_in_db": None,
            "notes": "Requires authorized Gmail OAuth sign-in and migrate_linkedin_opportunities.py for server sync",
        },
    ]

    disconnected_portals = []
    for item in registry:
        if item.get("category") == "JOB_BOARD":
            disconnected_portals.append({
                "name": item.get("name"),
                "category": "JOB_BOARD",
                "status": "DISCONNECTED",
                "integration_state": item.get("integration"),
                "registry_status": item.get("status"),
                "adapter_available": False,
                "reason": "Authorization / partner API access required; unauthorized scraping disabled",
            })

    ats_without_api_adapter = [
        {"platform": plat, "companies_detected_in_db": count, "collection_method": "HTML/SPA career-page fallback"}
        for plat, count in sorted(ats_db_counts.items())
        if plat not in {"Greenhouse", "Lever", "Workday"}
    ]

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "working_adapters": working_adapters,
        "disconnected_portals": disconnected_portals,
        "disconnected_portal_count": len(disconnected_portals),
        "ats_platforms_without_dedicated_api_adapter": ats_without_api_adapter,
        "job_board_report_summary": {
            "total_sources": jb_report.get("total_sources", len(disconnected_portals)),
            "ready_sources": jb_report.get("ready_sources", 0),
            "not_connected": jb_report.get("not_connected", len(disconnected_portals)),
        },
    }


def run_verified_coverage_audit() -> dict[str, Any]:
    raw_433: list[dict[str, Any]] = json.loads(RAW_433_FILE.read_text(encoding="utf-8"))
    review_report: dict[str, Any] = json.loads(REVIEW_REPORT_FILE.read_text(encoding="utf-8"))

    # Map normalized URL -> pre-executed HTTP link validation entry from job_review_report.json
    review_by_url: dict[str, dict[str, Any]] = {}
    for item in review_report.get("jobs", []):
        for url_key in ("original_job_url", "direct_application_url"):
            norm = normalize_url(item.get(url_key))
            if norm and norm not in review_by_url:
                review_by_url[norm] = item

    with SessionLocal() as db:
        db_companies = db.scalars(select(Company).order_by(Company.id)).all()
        comp_by_id = {c.id: c for c in db_companies}
        existing_jobs = db.scalars(select(Job)).all()
        existing_sources = db.scalars(select(JobSource)).all()

    db_source_url_map = {}
    for src in existing_sources:
        for raw_u in (src.canonical_url, src.source_url):
            nu = normalize_url(raw_u)
            if nu and nu not in db_source_url_map:
                db_source_url_map[nu] = src.job_id

    db_comp_title_map = {
        (j.company_id, normalize_text(j.normalized_title or j.job_title)): j.record_id
        for j in existing_jobs
    }

    seen_urls: set[str] = set()
    seen_comp_titles: set[tuple[int | None, str]] = set()

    categorized_items: list[dict[str, Any]] = []
    counts = Counter({cat: 0 for cat in CATEGORIES})
    rejected_count = 0

    new_verified_jobs: list[dict[str, Any]] = []

    for idx, raw in enumerate(raw_433):
        company_id = raw.get("company_id")
        company = comp_by_id.get(company_id)
        src_url = raw.get("source_url")
        app_url = raw.get("application_url") or src_url
        norm_src = normalize_url(src_url)
        norm_app = normalize_url(app_url)
        norm_title = normalize_text(raw.get("job_title"))

        rev_match = review_by_url.get(norm_app or "") or review_by_url.get(norm_src or "")
        link_val = (rev_match or {}).get("link_validation") or {"status": "UNVERIFIED", "active": False}
        link_status = str(link_val.get("status") or "UNVERIFIED")

        emp_verified, emp_reason = validate_employer_identity(company, app_url or src_url)

        # Check DB duplicate first
        db_dup_id = (
            db_source_url_map.get(norm_src or "")
            or db_source_url_map.get(norm_app or "")
            or db_comp_title_map.get((company_id, norm_title))
        )
        if not db_dup_id and rev_match and rev_match.get("db_match", {}).get("matched"):
            db_dup_id = rev_match["db_match"].get("record_id")

        in_batch_dup = bool(
            (norm_app and norm_app in seen_urls)
            or (norm_src and norm_src in seen_urls)
            or (company_id is not None and norm_title and (company_id, norm_title) in seen_comp_titles)
        )
        if norm_src:
            seen_urls.add(norm_src)
        if norm_app:
            seen_urls.add(norm_app)
        if company_id is not None and norm_title:
            seen_comp_titles.add((company_id, norm_title))

        raw_expired = bool(raw.get("is_expired")) or link_status == "EXPIRED_OR_CLOSED"
        rev_cat = (rev_match or {}).get("review_category") or "REVIEW_REQUIRED"

        # Mutually exclusive classification across all 433 records
        reason_list: list[str] = []
        if db_dup_id or in_batch_dup or rev_cat == "DUPLICATE":
            final_category = "DUPLICATE"
            reason_list.append(
                f"Duplicate of existing DB job {db_dup_id}" if db_dup_id else "Duplicate within 433-record batch"
            )
        elif raw_expired or rev_cat == "EXPIRED_OR_CLOSED":
            final_category = "EXPIRED"
            reason_list.append(link_val.get("reason") or "Expired or closed job listing")
            rejected_count += 1
        elif (
            raw.get("extraction_status") != "success"
            or not emp_verified
            or link_status in {"INVALID", "UNRELATED_REDIRECT", "WAF_OR_AUTH_BLOCKED", "LOW_CONFIDENCE_PAGE"}
        ):
            final_category = "INVALID"
            if not emp_verified:
                reason_list.append(emp_reason)
            if link_status in {"INVALID", "UNRELATED_REDIRECT", "WAF_OR_AUTH_BLOCKED", "LOW_CONFIDENCE_PAGE"}:
                reason_list.append(link_val.get("reason") or f"Link status: {link_status}")
            rejected_count += 1
        elif rev_cat in {"REVIEW_REQUIRED", "UNKNOWN_ELIGIBILITY"}:
            final_category = "NEEDS_MANUAL_REVIEW"
            reason_list.extend(
                (rev_match or {}).get("category_reasons")
                or ["Eligibility or role specificity requires manual verification before import"]
            )
            rejected_count += 1
        elif rev_cat == "FRESHER_ELIGIBLE":
            final_category = "FRESHER"
            reason_list.append(emp_reason)
        elif rev_cat == "INTERNSHIP":
            final_category = "INTERNSHIP"
            reason_list.append(emp_reason)
        elif rev_cat == "GRADUATE_ENGINEERING_TRAINEE":
            final_category = "GRADUATE_TRAINEE"
            reason_list.append(emp_reason)
        elif rev_cat == "EXPERIENCED":
            final_category = "EXPERIENCED"
            reason_list.append(emp_reason)
        else:
            final_category = "NEEDS_MANUAL_REVIEW"
            rejected_count += 1

        counts[final_category] += 1

        entry = {
            "raw_index": idx,
            "company_id": company_id,
            "company": company.name if company else raw.get("company"),
            "city": company.city if company else None,
            "job_title": raw.get("job_title"),
            "category": final_category,
            "employer_verified": emp_verified,
            "employer_check": emp_reason,
            "application_link_status": link_status,
            "original_job_url": src_url,
            "application_url": app_url,
            "ats_platform": company.ats_platform if company else None,
            "required_skills": raw.get("technologies") or [],
            "experience_mentions": raw.get("experience_mentions") or [],
            "duplicate_of_db_record_id": db_dup_id,
            "reasons": reason_list,
        }
        categorized_items.append(entry)

        if final_category in {"FRESHER", "INTERNSHIP", "GRADUATE_TRAINEE", "EXPERIENCED"}:
            new_verified_jobs.append(entry)

    portal_audit = audit_portal_integrations(db_companies)

    audit_payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database_modified": False,
        "existing_db_state_preserved": {
            "total_companies": len(db_companies),
            "total_jobs": len(existing_jobs),
            "total_job_sources": len(existing_sources),
        },
        "total_audited": len(categorized_items),
        "category_counts": {cat: counts[cat] for cat in CATEGORIES},
        "summary_metrics": {
            "new_verified_jobs": len(new_verified_jobs),
            "fresher_opportunities": counts["FRESHER"],
            "internships": counts["INTERNSHIP"],
            "graduate_trainee": counts["GRADUATE_TRAINEE"],
            "experienced_jobs": counts["EXPERIENCED"],
            "needs_manual_review": counts["NEEDS_MANUAL_REVIEW"],
            "expired_jobs": counts["EXPIRED"],
            "duplicates": counts["DUPLICATE"],
            "invalid_jobs": counts["INVALID"],
            "jobs_rejected_during_validation": rejected_count,
        },
        "jobs": categorized_items,
    }

    safe_preview_payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dry_run": True,
        "database_modified": False,
        "existing_jobs_preserved": len(existing_jobs),
        "existing_job_sources_preserved": len(existing_sources),
        "policy": {
            "employer_identity_verified_required": True,
            "active_application_url_required": True,
            "exclude_unverified_and_unknown_eligibility": True,
            "exclude_expired_duplicate_invalid": True,
        },
        "counts": audit_payload["summary_metrics"],
        "verified_new_jobs_ready_for_import": new_verified_jobs,
    }

    AUDIT_433_OUTPUT_FILE.write_text(json.dumps(audit_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    SAFE_PREVIEW_OUTPUT_FILE.write_text(json.dumps(safe_preview_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    PORTAL_AUDIT_OUTPUT_FILE.write_text(json.dumps(portal_audit, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "audit_summary": audit_payload["summary_metrics"],
        "category_counts": audit_payload["category_counts"],
        "total_audited": audit_payload["total_audited"],
        "portal_summary": {
            "working_adapters": [w["name"] for w in portal_audit["working_adapters"]],
            "disconnected_portals": [d["name"] for d in portal_audit["disconnected_portals"]],
            "ats_without_api_adapter": portal_audit["ats_platforms_without_dedicated_api_adapter"],
        },
    }


if __name__ == "__main__":
    print(json.dumps(run_verified_coverage_audit(), indent=2))
