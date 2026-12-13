"""Schema migration & backfill plan for CareerRadar Universal Job Intelligence.

Defaults to --dry-run (no database modifications). Generates a migration plan and
dry-run backfill report at data/migration_dry_run_report.json before applying any DDL
or data backfill. Preserves all existing companies, jobs, job_sources, and job_skills.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from sqlalchemy import inspect, text

from backend.app.core.database import engine
from backend.app.matching.job_classifier import classify_job_universal
from backend.app.matching.profile import load_candidate_profile
from backend.app.routers.companies import (
    _get_category_lookup,
    extract_area_from_address,
    resolve_company_category,
)
from backend.app.scraper.job_content_extractor import (
    extract_graduation_years,
    extract_location,
    extract_qualifications,
)

BASE_DIR = Path(__file__).resolve().parent
DRY_RUN_REPORT_PATH = BASE_DIR / "data" / "migration_dry_run_report.json"

DDL_STATEMENTS: list[str] = [
    # Ensure missing application tracker table exists too
    """
    CREATE TABLE IF NOT EXISTS job_applications (
        id SERIAL PRIMARY KEY,
        application_key VARCHAR(255) NOT NULL UNIQUE,
        record_id VARCHAR(30) REFERENCES jobs(record_id) ON DELETE SET NULL,
        company_id INTEGER REFERENCES companies(id) ON DELETE SET NULL,
        company_name VARCHAR(255),
        job_title VARCHAR(500) NOT NULL,
        city VARCHAR(100),
        opportunity_type VARCHAR(50),
        eligibility_status VARCHAR(50),
        job_url TEXT,
        application_url TEXT,
        status VARCHAR(50) NOT NULL DEFAULT 'SAVED',
        notes TEXT,
        saved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        applied_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_job_applications_record_id ON job_applications (record_id)",
    "CREATE INDEX IF NOT EXISTS ix_job_applications_company_id ON job_applications (company_id)",
    "CREATE INDEX IF NOT EXISTS ix_job_applications_status_updated ON job_applications (status, updated_at DESC)",
    # Companies enrichments
    "ALTER TABLE companies ADD COLUMN IF NOT EXISTS industry VARCHAR(100)",
    "ALTER TABLE companies ADD COLUMN IF NOT EXISTS area VARCHAR(150)",
    "CREATE INDEX IF NOT EXISTS ix_companies_industry ON companies (industry)",
    # Jobs universal classification & lifecycle columns
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS employment_type VARCHAR(50) NOT NULL DEFAULT 'UNKNOWN'",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS candidate_eligibility VARCHAR(50) NOT NULL DEFAULT 'UNKNOWN'",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS eligibility_reason TEXT",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS location VARCHAR(255)",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS area VARCHAR(150)",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS experience_min_months INTEGER",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS experience_max_months INTEGER",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS experience_level VARCHAR(50) NOT NULL DEFAULT 'NOT_SPECIFIED'",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS original_experience_text VARCHAR(255)",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS industry VARCHAR(100)",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS industries JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS job_function VARCHAR(120)",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS required_qualifications JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS graduation_years JSONB NOT NULL DEFAULT '[]'::jsonb",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS salary_text VARCHAR(255)",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS salary_min INTEGER",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS salary_max INTEGER",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS salary_currency VARCHAR(20)",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS application_url TEXT",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS source_url TEXT",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS ats_platform VARCHAR(100)",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS is_expired BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS first_discovered_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
    "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS last_verified_at TIMESTAMPTZ",
    # Query indexes
    "CREATE INDEX IF NOT EXISTS ix_jobs_employment_type ON jobs (employment_type)",
    "CREATE INDEX IF NOT EXISTS ix_jobs_candidate_eligibility ON jobs (candidate_eligibility)",
    "CREATE INDEX IF NOT EXISTS ix_jobs_experience_level ON jobs (experience_level)",
    "CREATE INDEX IF NOT EXISTS ix_jobs_experience_months ON jobs (experience_min_months, experience_max_months)",
    "CREATE INDEX IF NOT EXISTS ix_jobs_industry ON jobs (industry)",
    "CREATE INDEX IF NOT EXISTS ix_jobs_job_function ON jobs (job_function)",
    "CREATE INDEX IF NOT EXISTS ix_jobs_area ON jobs (area)",
    "CREATE INDEX IF NOT EXISTS ix_jobs_is_expired ON jobs (is_expired)",
]


def audit_and_plan(apply: bool = False) -> dict[str, Any]:
    insp = inspect(engine)
    existing_tables = insp.get_table_names()
    company_cols = {c["name"] for c in insp.get_columns("companies")}
    job_cols = {c["name"] for c in insp.get_columns("jobs")}

    desired_company_cols = {"industry", "area"}
    desired_job_cols = {
        "employment_type",
        "candidate_eligibility",
        "eligibility_reason",
        "location",
        "area",
        "experience_min_months",
        "experience_max_months",
        "experience_level",
        "original_experience_text",
        "industry",
        "industries",
        "job_function",
        "required_qualifications",
        "graduation_years",
        "salary_text",
        "salary_min",
        "salary_max",
        "salary_currency",
        "application_url",
        "source_url",
        "ats_platform",
        "is_expired",
        "first_discovered_at",
        "last_verified_at",
    }

    missing_tables = [t for t in ("job_applications",) if t not in existing_tables]
    missing_company_cols = sorted(desired_company_cols - company_cols)
    missing_job_cols = sorted(desired_job_cols - job_cols)

    profile = load_candidate_profile()
    cat_lookup = _get_category_lookup()

    with engine.connect() as conn:
        comp_rows = conn.execute(
            text("SELECT id, name, place_id, website, address, city, ats_platform FROM companies ORDER BY id")
        ).mappings().all()
        job_rows = conn.execute(
            text(
                "SELECT record_id, company_id, job_title, normalized_title, description, "
                "source_type, extraction_status, opportunity_type, eligibility_status, "
                "publication_status, review_status, technologies, experience_mentions, "
                "quality_issues, is_duplicate, created_at, updated_at "
                "FROM jobs ORDER BY record_id"
            )
        ).mappings().all()
        src_rows = conn.execute(
            text("SELECT job_id, source_url, canonical_url, source_type FROM job_sources ORDER BY id")
        ).mappings().all()

    sources_by_job: dict[str, list[dict[str, Any]]] = {}
    for s in src_rows:
        sources_by_job.setdefault(s["job_id"], []).append(dict(s))

    comp_by_id = {c["id"]: dict(c) for c in comp_rows}
    company_updates: list[dict[str, Any]] = []
    for c in comp_rows:
        # Lightweight proxy for resolve_company_category
        class _CompProxy:
            pass
        proxy = _CompProxy()
        proxy.place_id = c["place_id"]
        proxy.website = c["website"]
        proxy.name = c["name"]
        proxy.city = c["city"]
        ind = resolve_company_category(proxy, cat_lookup)  # type: ignore[arg-type]
        area = extract_area_from_address(c["city"], c["address"])
        if ind or area:
            company_updates.append({"id": c["id"], "industry": ind, "area": area})

    job_updates: list[dict[str, Any]] = []
    exp_level_counts = Counter()
    industry_counts = Counter()
    elig_counts = Counter()

    for row in job_rows:
        comp = comp_by_id.get(row["company_id"], {})
        comp_ind = next((u["industry"] for u in company_updates if u["id"] == row["company_id"]), None)
        comp_area = extract_area_from_address(comp.get("city"), comp.get("address"))
        desc = row["description"] or ""
        title = row["job_title"] or ""

        quals = extract_qualifications(f"{title}\n{desc}")
        grad_years = extract_graduation_years(desc)
        loc = extract_location(desc) or comp.get("city")
        area = extract_area_from_address(comp.get("city"), loc) or comp_area

        job_srcs = sources_by_job.get(row["record_id"], [])
        first_src = job_srcs[0]["source_url"] if job_srcs else None

        classified = classify_job_universal(
            {
                "job_title": title,
                "description": desc,
                "opportunity_type": row["opportunity_type"],
                "experience_mentions": row["experience_mentions"] or [],
                "technologies": row["technologies"] or [],
                "required_qualifications": quals,
                "graduation_years": grad_years,
            },
            profile=profile,
            company_industry=comp_ind,
        )

        # Keep existing eligibility_status if already specific, else backfill from legacy mapping
        existing_elig = (row["eligibility_status"] or "UNKNOWN").upper()
        next_legacy_elig = (
            classified["legacy_eligibility_status"]
            if existing_elig == "UNKNOWN"
            else existing_elig
        )

        pub_status = (row["publication_status"] or "UNVERIFIED").upper()
        is_exp = pub_status in {"EXPIRED", "EXPIRED_OR_CLOSED", "CLOSED"}

        exp_level_counts[classified["experience_level"]] += 1
        industry_counts[classified["industry"]] += 1
        elig_counts[classified["candidate_eligibility"]] += 1

        job_updates.append({
            "record_id": row["record_id"],
            "job_title": title,
            "company": comp.get("name"),
            "employment_type": classified["employment_type"],
            "eligibility_status": next_legacy_elig,
            "candidate_eligibility": classified["candidate_eligibility"],
            "eligibility_reason": classified["eligibility_reason"],
            "location": loc,
            "area": area,
            "experience_min_months": classified["experience_min_months"],
            "experience_max_months": classified["experience_max_months"],
            "experience_level": classified["experience_level"],
            "original_experience_text": classified["original_experience_text"],
            "industry": classified["industry"],
            "industries": classified["industries"],
            "job_function": classified["job_function"],
            "required_qualifications": quals,
            "graduation_years": grad_years,
            "salary_text": classified["salary_text"],
            "salary_min": classified["salary_min"],
            "salary_max": classified["salary_max"],
            "salary_currency": classified["salary_currency"],
            "source_url": first_src,
            "application_url": first_src,
            "ats_platform": comp.get("ats_platform"),
            "is_expired": is_exp,
            "first_discovered_at": row["created_at"],
            "last_verified_at": row["updated_at"] if pub_status == "VERIFIED_ACTIVE" else None,
        })

    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dry_run": not apply,
        "database_modified": False,
        "existing_state": {
            "tables": existing_tables,
            "companies_count": len(comp_rows),
            "jobs_count": len(job_rows),
            "job_sources_count": len(src_rows),
        },
        "schema_plan": {
            "missing_tables_to_create": missing_tables,
            "missing_company_columns": missing_company_cols,
            "missing_job_columns": missing_job_cols,
            "ddl_statements_count": len(DDL_STATEMENTS),
        },
        "backfill_plan": {
            "companies_to_enrich": len(company_updates),
            "existing_jobs_preserved_and_enriched": len(job_updates),
            "experience_level_distribution": dict(exp_level_counts),
            "industry_distribution": dict(industry_counts),
            "candidate_eligibility_distribution": dict(elig_counts),
            "sample_job_backfills": [
                {
                    "record_id": u["record_id"],
                    "company": u["company"],
                    "job_title": u["job_title"],
                    "industry": u["industry"],
                    "industries": u["industries"],
                    "job_function": u["job_function"],
                    "experience_level": u["experience_level"],
                    "experience_min_months": u["experience_min_months"],
                    "experience_max_months": u["experience_max_months"],
                    "original_experience_text": u["original_experience_text"],
                    "candidate_eligibility": u["candidate_eligibility"],
                }
                for u in job_updates[:15]
            ],
        },
    }

    if apply:
        with engine.begin() as conn:
            for stmt in DDL_STATEMENTS:
                conn.execute(text(stmt))

            for cu in company_updates:
                conn.execute(
                    text(
                        "UPDATE companies SET "
                        "industry = COALESCE(industry, :industry), "
                        "area = COALESCE(area, :area) "
                        "WHERE id = :id"
                    ),
                    cu,
                )

            for ju in job_updates:
                conn.execute(
                    text(
                        "UPDATE jobs SET "
                        "employment_type = :employment_type, "
                        "eligibility_status = :eligibility_status, "
                        "candidate_eligibility = :candidate_eligibility, "
                        "eligibility_reason = :eligibility_reason, "
                        "location = COALESCE(location, :location), "
                        "area = COALESCE(area, :area), "
                        "experience_min_months = :experience_min_months, "
                        "experience_max_months = :experience_max_months, "
                        "experience_level = :experience_level, "
                        "original_experience_text = :original_experience_text, "
                        "industry = :industry, "
                        "industries = CAST(:industries AS jsonb), "
                        "job_function = :job_function, "
                        "required_qualifications = CAST(:required_qualifications AS jsonb), "
                        "graduation_years = CAST(:graduation_years AS jsonb), "
                        "salary_text = COALESCE(salary_text, :salary_text), "
                        "salary_min = COALESCE(salary_min, :salary_min), "
                        "salary_max = COALESCE(salary_max, :salary_max), "
                        "salary_currency = COALESCE(salary_currency, :salary_currency), "
                        "source_url = COALESCE(source_url, :source_url), "
                        "application_url = COALESCE(application_url, :application_url), "
                        "ats_platform = COALESCE(ats_platform, :ats_platform), "
                        "is_expired = :is_expired, "
                        "first_discovered_at = COALESCE(first_discovered_at, :first_discovered_at), "
                        "last_verified_at = COALESCE(last_verified_at, :last_verified_at) "
                        "WHERE record_id = :record_id"
                    ),
                    {
                        **ju,
                        "industries": json.dumps(ju["industries"], ensure_ascii=False),
                        "required_qualifications": json.dumps(ju["required_qualifications"], ensure_ascii=False),
                        "graduation_years": json.dumps(ju["graduation_years"], ensure_ascii=False),
                    },
                )
        report["database_modified"] = True

    DRY_RUN_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    DRY_RUN_REPORT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Universal CareerRadar DB migration (dry-run by default).")
    parser.add_argument("--apply", action="store_true", help="Apply DDL and transactional backfill.")
    args = parser.parse_args()
    result = audit_and_plan(apply=args.apply)
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
