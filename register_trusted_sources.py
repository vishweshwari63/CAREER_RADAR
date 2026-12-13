"""Duplicate-safe registration and monitoring setup for trusted employers and sources.

Defaults to --dry-run (writes preview JSON only, zero PostgreSQL modifications).
Requires --apply to insert/update records after approval and migrate_company_sources.py.
"""

from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import SessionLocal
from backend.app.discovery.company_discovery import normalize_company_name
from backend.app.models.models import Company, CompanySource

PREVIEW_OUT = Path("data/trusted_company_registration_preview.json")
DISCOVERED_TRUSTED_FILE = Path("data/trusted_companies_discovery_audit.json")

PRIORITY_COMPANIES: list[dict[str, Any]] = [
    {
        "name": "Aptean",
        "aliases": ["aptean india", "aptean software"],
        "city": "Bengaluru",
        "address": "Bengaluru, Karnataka & Madurai, Tamil Nadu, India",
        "website": "https://www.aptean.com/",
        "career_url": "https://careers.aptean.com/jobs/locations/city/Bengaluru",
        "ats_platform": "iCIMS",
        "verification_status": "CAREER_PAGE_FOUND",
        "monitoring_enabled": True,
        "sources": [
            {
                "source_url": "https://careers.aptean.com/jobs/locations/city/Madurai",
                "source_type": "LOCATION_CAREER_PAGE",
                "location_filter": "Madurai",
                "location_aliases": ["Madurai"],
                "ats_platform": "iCIMS",
                "extraction_status": "ACTIVE",
                "last_discovered_job_count": 1,
                "monitoring_enabled": True,
                "metadata_json": {"api_endpoint": "https://careers.aptean.com/api/jobs"},
            },
            {
                "source_url": "https://careers.aptean.com/jobs/locations/city/Bengaluru",
                "source_type": "LOCATION_CAREER_PAGE",
                "location_filter": "Bengaluru",
                "location_aliases": ["Bengaluru", "Bangalore"],
                "ats_platform": "iCIMS",
                "extraction_status": "ACTIVE",
                "last_discovered_job_count": 13,
                "monitoring_enabled": True,
                "metadata_json": {"api_endpoint": "https://careers.aptean.com/api/jobs"},
            },
        ],
    },
    {
        "name": "Remnow Solutions",
        "aliases": ["remnow"],
        "city": "Madurai",
        "address": "Madurai, Tamil Nadu, India",
        "website": "https://remnow.co.in/",
        "career_url": "https://remnow.co.in/careers",
        "ats_platform": "Custom",
        "verification_status": "NO_CAREER_PAGE_FOUND",
        "last_scan_status": "NO_OPEN_ROLES",
        "monitoring_enabled": True,
        "sources": [
            {
                "source_url": "https://remnow.co.in/careers",
                "source_type": "CAREER_PAGE",
                "location_filter": "Madurai",
                "location_aliases": ["Madurai"],
                "ats_platform": "Custom",
                "extraction_status": "NO_OPEN_ROLES",
                "last_discovered_job_count": 0,
                "monitoring_enabled": True,
                "metadata_json": {
                    "contact_email": "info@remnow.co.in",
                    "open_application_notice": True,
                    "note": "No open roles listed right now; open application email extracted.",
                },
            }
        ],
    },
    {
        "name": "LTM",
        "aliases": ["ltimindtree", "l&t infotech", "larsen & toubro infotech", "mindtree"],
        "city": "Chennai",
        "address": "Chennai & Pan-India Operations, India",
        "website": "https://www.ltm.com/",
        "career_url": "https://www.ltm.com/india-careers",
        "ats_platform": "RippleHire",
        "verification_status": "CAREER_PAGE_FOUND",
        "monitoring_enabled": True,
        "sources": [
            {
                "source_url": "https://www.ltm.com/india-careers",
                "source_type": "CAREER_HUB",
                "location_filter": "India",
                "location_aliases": ["India"],
                "ats_platform": "Custom",
                "extraction_status": "CAREER_HUB",
                "last_discovered_job_count": 0,
                "monitoring_enabled": True,
                "metadata_json": {"brand_aliases": ["LTIMindtree", "LTM"]},
            },
            {
                "source_url": "https://ltimindtree.ripplehire.com/candidate/?token=xviyQvbnyYZdGtozXoNm&lang=en&source=CAREERSITE#list/search=Fullstack&geo=India",
                "source_type": "ATS_PORTAL",
                "location_filter": "India",
                "location_aliases": ["India"],
                "ats_platform": "RippleHire",
                "extraction_status": "EXTRACTION_FAILED",
                "failure_reason": "RippleHire Backbone/RequireJS SPA rendered empty body in Chromium and disconnected POST /candidatejobsearch",
                "last_discovered_job_count": 0,
                "monitoring_enabled": True,
                "metadata_json": {
                    "brand_aliases": ["LTIMindtree", "LTM"],
                    "search_filter": "Fullstack",
                    "geo_filter": "India",
                },
            },
        ],
    },
]


def _extract_domain(url: str | None) -> str:
    if not url:
        return ""
    return re.sub(r"^https?://(www\.)?", "", url.strip().lower()).split("/")[0].split("?")[0]


def find_existing_company(
    companies: list[Company],
    *,
    name: str,
    aliases: list[str] | None = None,
    website: str | None = None,
    career_urls: list[str] | None = None,
) -> tuple[Company | None, str | None]:
    candidate_norms = {normalize_company_name(name)}
    for alias in aliases or []:
        if alias:
            candidate_norms.add(normalize_company_name(alias))
    candidate_norms.discard("")

    candidate_domains = {_extract_domain(website)}
    for cu in career_urls or []:
        d = _extract_domain(cu)
        if d:
            candidate_domains.add(d)
    candidate_domains.discard("")

    for comp in companies:
        if normalize_company_name(comp.name) in candidate_norms:
            return comp, f"Matched existing company name (id={comp.id}, name={comp.name})"
        w_dom = _extract_domain(comp.website)
        if w_dom and w_dom in candidate_domains:
            return comp, f"Matched existing website domain ({w_dom}, id={comp.id})"

    return None, None


def _build_additional_verified_candidates() -> list[dict[str, Any]]:
    if not DISCOVERED_TRUSTED_FILE.exists():
        return []
    items = json.loads(DISCOVERED_TRUSTED_FILE.read_text(encoding="utf-8"))
    verified: list[dict[str, Any]] = []
    for row in items:
        if not row.get("verified_accessible") or not row.get("career_url"):
            continue
        verified.append({
            "name": row["name"],
            "aliases": row.get("aliases") or [],
            "city": row["city"],
            "address": f"{row['city']}, India",
            "website": row.get("website_final") or row["website"],
            "career_url": row["career_url"],
            "ats_platform": row.get("ats_platform") or "Custom",
            "verification_status": "CAREER_PAGE_FOUND",
            "monitoring_enabled": True,
            "sources": [
                {
                    "source_url": row["career_url"],
                    "source_type": "CAREER_PAGE",
                    "location_filter": row["city"],
                    "location_aliases": [row["city"]],
                    "ats_platform": row.get("ats_platform") or "Custom",
                    "extraction_status": "PENDING",
                    "last_discovered_job_count": 0,
                    "monitoring_enabled": True,
                    "metadata_json": {"industry": row.get("industry")},
                }
            ],
        })
    return verified


def run_registration(
    *,
    db: Session | None = None,
    include_additional_verified: bool = True,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Audit and plan/apply duplicate-safe company and multi-source registration."""
    owns_session = db is None
    session = SessionLocal() if owns_session else db

    candidates = list(PRIORITY_COMPANIES)
    if include_additional_verified:
        candidates.extend(_build_additional_verified_candidates())

    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry_run,
        "database_modified": False,
        "existing_companies_count": 0,
        "planned_companies": [],
        "reused_existing_companies": [],
        "planned_sources": [],
    }

    try:
        tx = (
            (session.begin_nested() if not owns_session and session.in_transaction() else session.begin())
            if not dry_run
            else nullcontext()
        )
        with tx:
            existing_companies = session.scalars(select(Company).order_by(Company.id)).all()
            report["existing_companies_count"] = len(existing_companies)

            for spec in candidates:
                matched, match_reason = find_existing_company(
                    existing_companies,
                    name=spec["name"],
                    aliases=spec.get("aliases"),
                    website=spec.get("website"),
                    career_urls=[s["source_url"] for s in spec.get("sources") or []],
                )

                if matched is not None:
                    report["reused_existing_companies"].append({
                        "company_id": matched.id,
                        "existing_name": matched.name,
                        "candidate_name": spec["name"],
                        "reason": match_reason,
                    })
                    company_obj = matched
                    # Preserve previously verified non-null career_url / ats_platform
                    if not dry_run:
                        if not company_obj.career_url and spec.get("career_url"):
                            company_obj.career_url = spec["career_url"]
                        if not company_obj.ats_platform and spec.get("ats_platform"):
                            company_obj.ats_platform = spec["ats_platform"]
                else:
                    plan_entry = {
                        "name": spec["name"],
                        "aliases": spec.get("aliases") or [],
                        "city": spec["city"],
                        "website": spec["website"],
                        "career_url": spec.get("career_url"),
                        "ats_platform": spec.get("ats_platform"),
                        "verification_status": spec["verification_status"],
                        "monitoring_enabled": spec["monitoring_enabled"],
                        "sources_count": len(spec.get("sources") or []),
                    }
                    report["planned_companies"].append(plan_entry)
                    company_obj = None
                    if not dry_run:
                        company_obj = Company(
                            name=spec["name"],
                            website=spec["website"],
                            address=spec.get("address"),
                            city=spec["city"],
                            business_status="OPERATIONAL",
                            career_url=spec.get("career_url"),
                            ats_platform=spec.get("ats_platform"),
                            verification_status=spec["verification_status"],
                            monitoring_enabled=spec["monitoring_enabled"],
                            last_scan_status=spec.get("last_scan_status"),
                        )
                        session.add(company_obj)
                        session.flush()
                        existing_companies.append(company_obj)

                for src_spec in spec.get("sources") or []:
                    src_summary = {
                        "company": spec["name"],
                        "company_id": company_obj.id if company_obj is not None else None,
                        "source_url": src_spec["source_url"],
                        "source_type": src_spec["source_type"],
                        "location_filter": src_spec.get("location_filter"),
                        "ats_platform": src_spec.get("ats_platform"),
                        "extraction_status": src_spec["extraction_status"],
                        "last_discovered_job_count": src_spec.get("last_discovered_job_count", 0),
                        "monitoring_enabled": src_spec.get("monitoring_enabled", True),
                    }
                    report["planned_sources"].append(src_summary)

                    if not dry_run and company_obj is not None:
                        existing_src = session.scalar(
                            select(CompanySource).where(
                                CompanySource.company_id == company_obj.id,
                                CompanySource.source_url == src_spec["source_url"],
                            )
                        )
                        if existing_src is None:
                            session.add(
                                CompanySource(
                                    company_id=company_obj.id,
                                    source_url=src_spec["source_url"],
                                    source_type=src_spec["source_type"],
                                    location_filter=src_spec.get("location_filter"),
                                    location_aliases=src_spec.get("location_aliases") or [],
                                    ats_platform=src_spec.get("ats_platform"),
                                    last_discovered_job_count=src_spec.get("last_discovered_job_count", 0),
                                    extraction_status=src_spec["extraction_status"],
                                    failure_reason=src_spec.get("failure_reason"),
                                    monitoring_enabled=src_spec.get("monitoring_enabled", True),
                                    metadata_json=src_spec.get("metadata_json") or {},
                                )
                            )

        if not dry_run:
            report["database_modified"] = True
        PREVIEW_OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        return report
    except Exception:
        if not dry_run:
            session.rollback()
        raise
    finally:
        if owns_session:
            session.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Register trusted companies and sources (dry-run by default).")
    parser.add_argument("--apply", action="store_true", help="Commit new companies and company_sources to PostgreSQL.")
    parser.add_argument("--priority-only", action="store_true", help="Only process Aptean, Remnow, and LTM.")
    args = parser.parse_args()
    res = run_registration(
        include_additional_verified=not args.priority_only,
        dry_run=not args.apply,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
