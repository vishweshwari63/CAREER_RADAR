import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.matching.job_classifier import INDUSTRY_GROUPS
from backend.app.models.models import Job

router = APIRouter(
    prefix="/api/sources",
    tags=["Sources"],
)

BASE_DIR = Path(__file__).resolve().parents[3]
REGISTRY_FILE = BASE_DIR / "data" / "source_registry.json"
REPORT_FILE = BASE_DIR / "data" / "job_board_collection_report.json"
PORTAL_AUDIT_FILE = BASE_DIR / "data" / "portal_integration_audit.json"
AUDIT_REPORT_FILE = BASE_DIR / "data" / "full_registry_audit_report.json"

# These adapters already exist in the ATS collection engine.
ATS_ADAPTERS = {"Greenhouse", "Lever", "Workday"}


@router.get("")
def get_sources(db: Session = Depends(get_db)):
    if not REGISTRY_FILE.exists():
        raise HTTPException(
            status_code=500,
            detail="Source registry file not found",
        )

    try:
        registry = json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))

        readiness = {}
        if REPORT_FILE.exists():
            report = json.loads(REPORT_FILE.read_text(encoding="utf-8"))
            readiness = {
                item["source"]: item
                for item in report.get("results", [])
            }

        portal_audit = (
            json.loads(PORTAL_AUDIT_FILE.read_text(encoding="utf-8"))
            if PORTAL_AUDIT_FILE.exists()
            else {}
        )
        registry_audit = (
            json.loads(AUDIT_REPORT_FILE.read_text(encoding="utf-8"))
            if AUDIT_REPORT_FILE.exists()
            else {}
        )

        results = []
        inaccessible_sources = []

        for source in registry:
            name = source["name"]
            category = source["category"]
            check = readiness.get(name, {})

            adapter_available = (
                name in ATS_ADAPTERS
                if category == "ATS"
                else check.get("adapter_available", False)
            )
            readiness_status = check.get("status", "NOT_CHECKED")
            status = source.get("status")

            entry = {
                "name": name,
                "category": category,
                "integration": source.get("integration"),
                "status": status,
                "adapter_available": adapter_available,
                "readiness_status": readiness_status,
            }
            results.append(entry)

            if status != "ACTIVE" or not adapter_available:
                inaccessible_sources.append({
                    "name": name,
                    "category": category,
                    "status": status,
                    "reason": (
                        "Rate limited (HTTP 429)"
                        if status == "RATE_LIMITED"
                        else "Authorization / partner API required; unauthorized scraping disabled"
                    ),
                })

        # Transparently report industry coverage gaps and inaccessible company pages
        industry_rows = db.execute(
            select(Job.industry, func.count())
            .where(Job.is_duplicate.is_(False))
            .group_by(Job.industry)
        ).all()
        industry_counts = {(row[0] or "Unknown"): row[1] for row in industry_rows}
        unpopulated_industries = [
            ind for ind in INDUSTRY_GROUPS if industry_counts.get(ind, 0) == 0
        ]

        audit_summary = registry_audit.get("summary") or {}

        return {
            "total_sources": len(results),
            "ats_count": sum(item["category"] == "ATS" for item in results),
            "job_board_count": sum(item["category"] == "JOB_BOARD" for item in results),
            "results": results,
            "transparency": {
                "inaccessible_or_pending_sources": inaccessible_sources,
                "ats_without_dedicated_api_adapter": portal_audit.get(
                    "ats_platforms_without_dedicated_api_adapter", []
                ),
                "company_audit_failures": {
                    "websites_unavailable": audit_summary.get("failed_websites", 0),
                    "no_career_page_found": audit_summary.get("no_career_page_found", 0),
                    "manual_review_companies": audit_summary.get("manual_review_companies", 0),
                },
                "unsupported_or_unpopulated_industries": unpopulated_industries,
            },
        }

    except json.JSONDecodeError:
        raise HTTPException(
            status_code=500,
            detail="Invalid JSON in source registry or readiness report",
        )
