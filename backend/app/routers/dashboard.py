from fastapi import APIRouter, Depends
from sqlalchemy import func, select, true
from backend.app.linkedin_intel.live_jobs_feed import job_feed_state
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.matching.job_classifier import INDUSTRY_GROUPS
from backend.app.models.models import Company, Job

router = APIRouter(
    prefix="/api/dashboard",
    tags=["Dashboard"],
)


def count_jobs(db, column, value, visible=true()):
    values = list(value) if isinstance(value, (list, tuple, set)) else [value]
    return (
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.is_duplicate.is_(False), visible, column.in_(values))
        )
        or 0
    )


@router.get("/stats")
def get_dashboard_stats(live_only: bool = False, db: Session = Depends(get_db)):
    visible = Job.record_id.in_(job_feed_state()[1]) if live_only else true()
    total_jobs = (
        db.scalar(
            select(func.count()).select_from(Job).where(Job.is_duplicate.is_(False), visible)
        )
        or 0
    )

    total_companies = db.scalar(select(func.count()).select_from(Company)) or 0

    expired_jobs = (
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.is_duplicate.is_(False), visible,
                (Job.is_expired.is_(True))
                | (Job.publication_status.in_(["EXPIRED", "EXPIRED_OR_CLOSED", "CLOSED"])),
            )
        )
        or 0
    )
    active_jobs = total_jobs - expired_jobs

    industry_rows = db.execute(
        select(Job.industry, func.count())
        .where(Job.is_duplicate.is_(False), visible)
        .group_by(Job.industry)
    ).all()
    industry_counts = {(row[0] or "Unknown"): row[1] for row in industry_rows}

    exp_rows = db.execute(
        select(Job.experience_level, func.count())
        .where(Job.is_duplicate.is_(False), visible)
        .group_by(Job.experience_level)
    ).all()
    exp_counts = {(row[0] or "NOT_SPECIFIED"): row[1] for row in exp_rows}

    cand_rows = db.execute(
        select(Job.candidate_eligibility, func.count())
        .where(Job.is_duplicate.is_(False), visible)
        .group_by(Job.candidate_eligibility)
    ).all()
    cand_counts = {(row[0] or "UNKNOWN"): row[1] for row in cand_rows}

    it_jobs = industry_counts.get("IT and Software", 0)
    unknown_ind_jobs = industry_counts.get("Unknown", 0)
    non_it_jobs = max(0, total_jobs - it_jobs - unknown_ind_jobs)

    supported_present = [ind for ind in INDUSTRY_GROUPS if industry_counts.get(ind, 0) > 0]
    industries_without_jobs = [ind for ind in INDUSTRY_GROUPS if industry_counts.get(ind, 0) == 0]

    return {
        "total_companies": total_companies,
        "total_jobs": total_jobs,
        "active_jobs": active_jobs,
        "expired_jobs": expired_jobs,
        "it_vs_non_it": {
            "it": it_jobs,
            "non_it": non_it_jobs,
            "unknown": unknown_ind_jobs,
        },
        "opportunity_types": {
            "employment": count_jobs(db, Job.opportunity_type, "EMPLOYMENT", visible),
            "internship": count_jobs(db, Job.opportunity_type, "INTERNSHIP", visible),
            "training_program": count_jobs(db, Job.opportunity_type, ["TRAINING_PROGRAM", "GRADUATE_TRAINEE"], visible),
            "unknown": count_jobs(db, Job.opportunity_type, "UNKNOWN", visible),
        },
        "eligibility": {
            "fresher": count_jobs(db, Job.eligibility_status, ["FRESHER", "FRESHER_ELIGIBLE"], visible),
            "experienced": count_jobs(db, Job.eligibility_status, ["EXPERIENCED", "NOT_FRESHER_ELIGIBLE"], visible),
            "unknown": count_jobs(db, Job.eligibility_status, "UNKNOWN", visible),
        },
        "candidate_eligibility": cand_counts,
        "experience_levels": exp_counts,
        "industries": industry_counts,
        "industry_coverage": {
            "supported_count": len(INDUSTRY_GROUPS),
            "populated_industries": supported_present,
            "unpopulated_industries": industries_without_jobs,
        },
        "verification": {
            "manual_review": count_jobs(db, Job.review_status, "MANUAL_REVIEW", visible),
            "pending_verification": count_jobs(db, Job.review_status, "PENDING_VERIFICATION", visible),
            "unverified_publications": count_jobs(db, Job.publication_status, "UNVERIFIED", visible),
        },
    }
