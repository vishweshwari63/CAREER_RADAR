from datetime import datetime, timezone
import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import Text, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session, selectinload

from backend.app.core.database import get_db
from backend.app.linkedin_intel.live_jobs_feed import job_checked_at, job_feed_state, start_job_refresh
from backend.app.matching.job_classifier import (
    CANDIDATE_ELIGIBILITY_STATES,
    EMPLOYMENT_TYPES,
    EXPERIENCE_LEVELS,
    INDUSTRY_GROUPS,
)
from backend.app.models.models import Company, Job, JobSkill, JobSource
from backend.app.verification.service import compute_job_verification_snapshot

router = APIRouter(prefix="/api/jobs", tags=["Jobs"])

FRESHER_SHORTLIST_PATH = Path("data/fresher_application_shortlist.json")
FRESHER_PREVIEW_PATH = Path("data/fresher_import_preview.json")

EXPIRED_PUBLICATION_STATUSES = ("EXPIRED", "EXPIRED_OR_CLOSED", "CLOSED")

EXPERIENCE_RANGE_BOUNDS: dict[str, tuple[int | None, int | None]] = {
    "0_YEARS": (0, 0),
    "0_1_YEARS": (0, 12),
    "0_2_YEARS": (0, 24),
    "1_3_YEARS": (12, 36),
    "3_5_YEARS": (36, 60),
    "5_8_YEARS": (60, 96),
    "8_PLUS_YEARS": (96, None),
}

CATEGORY_VIEW_INDUSTRIES: dict[str, tuple[str, ...]] = {
    "it": ("IT and Software", "Data and Analytics"),
    "engineering": ("Engineering", "Electronics and Embedded Systems", "Manufacturing"),
    "finance_banking": ("Finance and Accounting", "Banking and Insurance"),
    "sales_marketing": ("Sales and Marketing",),
    "operations_management": ("Business and Operations", "Logistics and Supply Chain", "HR and Recruitment"),
    "healthcare": ("Healthcare",),
    "government": ("Government and Public Sector",),
}


def _format_experience_display(job: Job) -> str | None:
    if job.original_experience_text:
        return job.original_experience_text
    if job.experience_min_months is not None or job.experience_max_months is not None:
        lo = job.experience_min_months or 0
        hi = job.experience_max_months
        if lo == 0 and hi == 0:
            return "0 years"
        if hi is None:
            return f"{lo // 12}+ years" if lo >= 12 and lo % 12 == 0 else f"{lo}+ months"
        if hi < 12:
            return f"{lo}–{hi} months"
        return f"{lo // 12}–{hi // 12} years"
    exp_mentions = job.experience_mentions or []
    return exp_mentions[0] if exp_mentions else None


def serialize_job(job: Job, *, live_checked_at=None) -> dict:
    snap = compute_job_verification_snapshot(job)
    application_url = snap["resolved_application_url"] or job.application_url
    if not application_url and job.sources:
        first_src = job.sources[0].source_url
        if first_src and snap["source_category"] not in {"LINKEDIN_POST", "JOB_BOARD_OR_THIRD_PARTY"}:
            application_url = first_src

    source_url = job.source_url
    if not source_url and job.sources:
        source_url = job.sources[0].source_url

    exp_mentions = job.experience_mentions or []
    is_fresher_eligible = (
        (job.experience_level or "").upper() in {"FRESHER", "ENTRY_LEVEL"}
        or (job.eligibility_status or "").upper() == "FRESHER_ELIGIBLE"
        or "fresher" in (job.job_title or "").lower()
    )

    industries = list(job.industries or ([] if not job.industry or job.industry == "Unknown" else [job.industry]))

    return {
        "record_id": job.record_id,
        "company_id": job.company_id,
        "company": job.company.name if job.company else None,
        "city": job.company.city if job.company else None,
        "location": job.location or (job.company.city if job.company else None),
        "area": job.area or (job.company.area if job.company else None),
        "job_title": job.job_title,
        "normalized_title": job.normalized_title,
        "description": job.description,
        "opportunity_type": job.opportunity_type,
        "employment_type": job.employment_type or "UNKNOWN",
        "eligibility_status": job.eligibility_status,
        "candidate_eligibility": job.candidate_eligibility or "UNKNOWN",
        "eligibility_reason": job.eligibility_reason,
        "publication_status": job.publication_status,
        "review_status": job.review_status,
        "verification_status": snap["verification_status"],
        "source_category": snap["source_category"],
        "application_availability": snap["application_availability"],
        "has_valid_application_destination": snap["has_valid_application_destination"],
        "resolved_application_url": snap["resolved_application_url"],
        "company_career_url": snap["company_career_url"],
        "verification_confidence": snap["verification_confidence"],
        "verification_evidence": snap["verification_evidence"],
        "confidence_disclaimer": snap["confidence_disclaimer"],
        "verification_reason": snap["verification_reason"],
        "industry": job.industry or "Unknown",
        "industries": industries,
        "job_function": job.job_function,
        "experience_min_months": job.experience_min_months,
        "experience_max_months": job.experience_max_months,
        "experience_level": job.experience_level or "NOT_SPECIFIED",
        "original_experience_text": job.original_experience_text,
        "required_qualifications": job.required_qualifications or [],
        "graduation_years": job.graduation_years or [],
        "salary_text": job.salary_text,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "salary_currency": job.salary_currency,
        "technologies": job.technologies or [],
        "experience_mentions": exp_mentions,
        "experience": _format_experience_display(job),
        "is_fresher_eligible": is_fresher_eligible,
        "application_url": application_url,
        "source_url": source_url,
        "ats_platform": job.ats_platform or (job.company.ats_platform if job.company else None),
        "source_type": job.source_type,
        "is_expired": bool(job.is_expired or (job.publication_status or "").upper() in EXPIRED_PUBLICATION_STATUSES),
        "quality_issues": job.quality_issues or [],
        "is_duplicate": job.is_duplicate,
        "duplicate_of": job.duplicate_of,
        "sources": [
            {
                "source_url": s.source_url,
                "canonical_url": s.canonical_url,
                "source_type": s.source_type,
            }
            for s in job.sources
        ],
        "skills": [s.skill_name for s in job.skills],
        "first_discovered_at": job.first_discovered_at or job.created_at,
        "last_verified_at": job.last_verified_at,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        **({"verification_status": "VERIFIED", "application_availability": "DIRECT_APPLICATION_OPEN",
            "has_valid_application_destination": True, "resolved_application_url": job.application_url,
            "last_verified_at": live_checked_at,
            "verification_reason": "Employer listing checked live for matching title and application signals"}
           if live_checked_at else {}),
    }


def _industry_match_clause(industry_name: str):
    return or_(
        func.lower(Job.industry) == industry_name.lower(),
        cast(Job.industries, Text).ilike(f'%"{industry_name}"%'),
    )


def _apply_experience_filter(query, experience: str):
    exp_raw = experience.strip()
    exp_upper = exp_raw.upper().replace("-", "_").replace(" ", "_")
    exp_lower = exp_raw.lower()

    if exp_upper in EXPERIENCE_RANGE_BOUNDS:
        lo, hi = EXPERIENCE_RANGE_BOUNDS[exp_upper]
        if lo == 0 and hi == 0:
            return query.where(
                or_(
                    Job.experience_level == "FRESHER",
                    and_(Job.experience_min_months == 0, or_(Job.experience_max_months == 0, Job.experience_max_months.is_(None))),
                )
            )
        if hi is None:
            return query.where(Job.experience_min_months >= lo)
        return query.where(
            Job.experience_min_months.is_not(None),
            Job.experience_min_months <= hi,
            or_(Job.experience_max_months.is_(None), Job.experience_max_months >= lo),
        )

    if exp_upper in EXPERIENCE_LEVELS:
        return query.where(Job.experience_level == exp_upper)

    if exp_lower in {"fresher", "0", "0-1", "fresher (0-1 yrs)"}:
        return query.where(
            or_(
                Job.experience_level.in_(["FRESHER", "ENTRY_LEVEL"]),
                Job.eligibility_status == "FRESHER_ELIGIBLE",
                Job.job_title.ilike("%fresher%"),
            )
        )
    if exp_lower == "internship":
        return query.where(
            or_(
                Job.experience_level == "INTERNSHIP",
                Job.employment_type == "INTERNSHIP",
                Job.opportunity_type == "INTERNSHIP",
                Job.job_title.ilike("%intern%"),
            )
        )
    if exp_lower in {"graduate trainee", "graduate_trainee", "trainee"}:
        return query.where(
            or_(
                Job.employment_type == "TRAINEE",
                Job.opportunity_type.in_(["GRADUATE_TRAINEE", "GRADUATE_ENGINEERING_TRAINEE", "TRAINING_PROGRAM"]),
                Job.job_title.ilike("%trainee%"),
            )
        )
    if exp_lower == "experienced":
        return query.where(
            or_(
                Job.experience_level.in_(["JUNIOR_MID", "MID_LEVEL", "SENIOR", "LEAD_PRINCIPAL"]),
                Job.experience_min_months >= 12,
                Job.eligibility_status == "NOT_FRESHER_ELIGIBLE",
            )
        )
    return query.where(
        or_(
            Job.original_experience_text.ilike(f"%{exp_raw}%"),
            cast(Job.experience_mentions, Text).ilike(f"%{exp_raw}%"),
        )
    )


def _apply_category_view(query, category_view: str):
    view = category_view.strip().lower()
    if view in {"", "all"}:
        return query
    if view == "fresher":
        return query.where(
            or_(Job.experience_min_months.is_(None), Job.experience_min_months < 12),
            or_(Job.candidate_eligibility.is_(None), Job.candidate_eligibility != "NOT_ELIGIBLE"),
            or_(Job.experience_level.is_(None), ~Job.experience_level.in_(["SENIOR", "MID_LEVEL", "LEAD_PRINCIPAL", "JUNIOR_MID"])),
            or_(
                Job.experience_level.in_(["FRESHER", "ENTRY_LEVEL", "INTERNSHIP"]),
                Job.employment_type.in_(["TRAINEE", "INTERNSHIP"]),
                Job.opportunity_type.in_(["GRADUATE_TRAINEE", "INTERNSHIP"]),
                Job.eligibility_status == "FRESHER_ELIGIBLE",
                Job.job_title.ilike("%fresher%"),
                Job.job_title.ilike("%graduate engineer trainee%"),
                Job.job_title.ilike("%associate software engineer%"),
                Job.job_title.ilike("%junior developer%"),
            )
        )
    if view == "non_it":
        return query.where(
            Job.industry.is_not(None),
            Job.industry != "IT and Software",
            Job.industry != "Unknown",
        )
    if view == "internships":
        return query.where(
            or_(
                Job.employment_type.in_(["INTERNSHIP", "APPRENTICESHIP"]),
                Job.experience_level == "INTERNSHIP",
                Job.opportunity_type == "INTERNSHIP",
                _industry_match_clause("Internships and Apprenticeships"),
            )
        )
    if view == "experienced":
        return query.where(
            or_(
                Job.experience_level.in_(["JUNIOR_MID", "MID_LEVEL", "SENIOR", "LEAD_PRINCIPAL"]),
                Job.experience_min_months >= 12,
                Job.eligibility_status == "NOT_FRESHER_ELIGIBLE",
            )
        )
    if view in CATEGORY_VIEW_INDUSTRIES:
        clauses = [_industry_match_clause(ind) for ind in CATEGORY_VIEW_INDUSTRIES[view]]
        return query.where(or_(*clauses))
    return query


def _fresher_first_rank_expr():
    return case(
        (or_(Job.experience_level == "FRESHER", Job.job_title.ilike("%fresher%")), 1),
        (
            or_(
                Job.opportunity_type == "GRADUATE_TRAINEE",
                Job.job_title.ilike("%graduate engineer trainee%"),
                Job.job_title.ilike("%graduate trainee%"),
            ),
            2,
        ),
        (
            or_(
                Job.job_title.ilike("%associate software engineer%"),
                Job.job_title.ilike("%associate%engineer%"),
            ),
            3,
        ),
        (
            or_(
                Job.job_title.ilike("%junior developer%"),
                Job.job_title.ilike("%junior%"),
            ),
            4,
        ),
        (or_(Job.experience_level == "ENTRY_LEVEL", Job.employment_type == "TRAINEE"), 5),
        (
            or_(
                Job.experience_level == "INTERNSHIP",
                Job.employment_type == "INTERNSHIP",
                Job.opportunity_type == "INTERNSHIP",
            ),
            6,
        ),
        else_=7,
    )


def _parse_iso_date(value: str | None) -> datetime | None:
    if not value or not value.strip():
        return None
    raw = value.strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


@router.get("/live-status")
async def live_job_status():
    return job_feed_state()[0]


@router.post("/live-refresh")
async def refresh_live_jobs(force: bool = False):
    return start_job_refresh(force)


@router.get("")
def get_jobs(
    search: str | None = None,
    job_title: str | None = None,
    opportunity_type: str | None = None,
    employment_type: str | None = None,
    eligibility_status: str | None = None,
    candidate_eligibility: str | None = None,
    publication_status: str | None = None,
    review_status: str | None = None,
    company: str | None = None,
    city: str | None = None,
    location: str | None = None,
    area: str | None = None,
    industry: str | None = None,
    it_scope: str | None = None,
    category_view: str | None = None,
    feed_mode: str | None = None,
    experience: str | None = None,
    experience_level: str | None = None,
    track: str | None = None,
    skill: str | None = None,
    degree: str | None = None,
    graduation_year: str | None = None,
    salary: str | None = None,
    has_salary: bool | None = None,
    source: str | None = None,
    discovered_from: str | None = None,
    discovered_to: str | None = None,
    live_only: bool = False,
    include_expired: bool = False,
    is_duplicate: bool | None = None,

    sort_by: str = Query(
        "newest",
        pattern="^(newest|oldest|company|title|fresher_first|experience_asc|experience_desc)$",
    ),

    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),

    db: Session = Depends(get_db),
):
    query = (
        select(Job)
        .join(Company)
        .options(
            selectinload(Job.company),
            selectinload(Job.sources),
            selectinload(Job.skills),
        )
    )

    if live_only:
        query = query.where(Job.record_id.in_(job_feed_state()[1]))

    # Deduplication guarantee: never repeatedly display duplicate records by default
    if is_duplicate is None:
        query = query.where(Job.is_duplicate.is_(False))
    else:
        query = query.where(Job.is_duplicate == is_duplicate)

    # Expired job guarantee: expired jobs are not presented as active
    explicit_expired_filter = bool(
        publication_status and publication_status.strip().upper() in EXPIRED_PUBLICATION_STATUSES
    )
    if not include_expired and not explicit_expired_filter:
        query = query.where(
            Job.is_expired.is_(False),
            ~Job.publication_status.in_(EXPIRED_PUBLICATION_STATUSES),
        )

    # Full-text search
    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.where(
            or_(
                Job.job_title.ilike(term),
                Job.normalized_title.ilike(term),
                Job.description.ilike(term),
                Job.location.ilike(term),
                Job.area.ilike(term),
                Job.industry.ilike(term),
                Job.job_function.ilike(term),
                Company.name.ilike(term),
                Company.city.ilike(term),
                Job.skills.any(JobSkill.skill_name.ilike(term)),
            )
        )

    if job_title and job_title.strip():
        query = query.where(Job.job_title.ilike(f"%{job_title.strip()}%"))

    if category_view and category_view.strip():
        query = _apply_category_view(query, category_view)

    if industry and industry.strip():
        query = query.where(_industry_match_clause(industry.strip()))

    if it_scope and it_scope.strip():
        scope = it_scope.strip().lower()
        if scope == "it":
            query = query.where(
                or_(
                    _industry_match_clause("IT and Software"),
                    _industry_match_clause("Data and Analytics"),
                )
            )
        elif scope == "non_it":
            query = query.where(
                Job.industry.is_not(None),
                Job.industry != "IT and Software",
                Job.industry != "Unknown",
            )

    if opportunity_type and opportunity_type.strip():
        opp = opportunity_type.strip().upper()
        if opp == "GRADUATE_TRAINEE":
            query = query.where(
                or_(
                    Job.opportunity_type.in_(["GRADUATE_TRAINEE", "GRADUATE_ENGINEERING_TRAINEE", "TRAINING_PROGRAM"]),
                    Job.job_title.ilike("%trainee%"),
                    Job.job_title.ilike("%graduate engineer%"),
                )
            )
        else:
            query = query.where(Job.opportunity_type == opp)

    if employment_type and employment_type.strip():
        query = query.where(Job.employment_type == employment_type.strip().upper())

    if candidate_eligibility and candidate_eligibility.strip():
        query = query.where(Job.candidate_eligibility == candidate_eligibility.strip().upper())

    if eligibility_status and eligibility_status.strip():
        elig_upper = eligibility_status.strip().upper()
        if elig_upper in {"FRESHER", "FRESHER_ELIGIBLE"}:
            query = query.where(Job.eligibility_status.in_(["FRESHER", "FRESHER_ELIGIBLE"]))
        elif elig_upper in {"EXPERIENCED", "NOT_FRESHER_ELIGIBLE"}:
            query = query.where(Job.eligibility_status.in_(["EXPERIENCED", "NOT_FRESHER_ELIGIBLE"]))
        else:
            query = query.where(Job.eligibility_status == elig_upper)

    if publication_status and publication_status.strip():
        pub_upper = publication_status.strip().upper()
        if pub_upper == "ACTIVE":
            query = query.where(Job.publication_status.in_(["VERIFIED_ACTIVE", "ACTIVE"]))
        elif pub_upper == "EXPIRED":
            query = query.where(
                or_(Job.is_expired.is_(True), Job.publication_status.in_(EXPIRED_PUBLICATION_STATUSES))
            )
        else:
            query = query.where(Job.publication_status == pub_upper)

    if review_status and review_status.strip():
        query = query.where(Job.review_status == review_status.strip().upper())

    if company and company.strip():
        query = query.where(Company.name.ilike(f"%{company.strip()}%"))

    loc_term = (location or city or "").strip()
    if loc_term:
        query = query.where(
            or_(
                Company.city.ilike(f"%{loc_term}%"),
                Job.location.ilike(f"%{loc_term}%"),
            )
        )

    if area and area.strip():
        area_term = f"%{area.strip()}%"
        query = query.where(
            or_(
                Job.area.ilike(area_term),
                Company.area.ilike(area_term),
                Company.address.ilike(area_term),
                Job.location.ilike(area_term),
            )
        )

    if track and track.strip():
        t = track.strip().upper()
        if t == "FRESHER":
            query = query.where(
                or_(
                    Job.experience_level.in_(["FRESHER", "ENTRY_LEVEL"]),
                    Job.eligibility_status == "FRESHER_ELIGIBLE",
                    Job.job_title.ilike("%fresher%"),
                    Job.job_title.ilike("%entry level%"),
                )
            )
        elif t == "INTERNSHIP":
            query = query.where(
                or_(
                    Job.opportunity_type == "INTERNSHIP",
                    Job.employment_type == "INTERNSHIP",
                    Job.job_title.ilike("%intern%"),
                )
            )
        elif t in {"GRADUATE_TRAINEE", "GRADUATE_ENGINEERING_TRAINEE"}:
            query = query.where(
                or_(
                    Job.opportunity_type.in_(["GRADUATE_TRAINEE", "GRADUATE_ENGINEERING_TRAINEE", "TRAINING_PROGRAM"]),
                    Job.job_title.ilike("%trainee%"),
                    Job.job_title.ilike("%graduate engineer%"),
                )
            )

    exp_param = experience_level or experience
    if exp_param and exp_param.strip():
        query = _apply_experience_filter(query, exp_param)

    if skill and skill.strip():
        skill_term = f"%{skill.strip()}%"
        query = query.where(
            or_(
                Job.skills.any(JobSkill.skill_name.ilike(skill_term)),
                cast(Job.technologies, Text).ilike(skill_term),
            )
        )

    if degree and degree.strip():
        deg = degree.strip()
        query = query.where(cast(Job.required_qualifications, Text).ilike(f"%{deg}%"))

    if graduation_year and graduation_year.strip():
        gy = graduation_year.strip()
        query = query.where(cast(Job.graduation_years, Text).ilike(f"%{gy}%"))

    if has_salary is True:
        query = query.where(Job.salary_text.is_not(None), func.trim(Job.salary_text) != "")
    elif has_salary is False:
        query = query.where(or_(Job.salary_text.is_(None), func.trim(Job.salary_text) == ""))

    if salary and salary.strip():
        query = query.where(Job.salary_text.ilike(f"%{salary.strip()}%"))

    if source and source.strip():
        src_term = f"%{source.strip()}%"
        query = query.where(
            or_(
                Job.ats_platform.ilike(src_term),
                Job.source_type.ilike(src_term),
                Company.ats_platform.ilike(src_term),
                Job.source_url.ilike(src_term),
                Job.sources.any(JobSource.source_url.ilike(src_term)),
            )
        )

    from_dt = _parse_iso_date(discovered_from)
    if from_dt is not None:
        query = query.where(func.coalesce(Job.first_discovered_at, Job.created_at) >= from_dt)

    to_dt = _parse_iso_date(discovered_to)
    if to_dt is not None:
        query = query.where(func.coalesce(Job.first_discovered_at, Job.created_at) <= to_dt)

    count_query = select(func.count()).select_from(query.order_by(None).subquery())
    total = db.scalar(count_query) or 0

    effective_sort = "fresher_first" if feed_mode == "fresher_first" and sort_by == "newest" else sort_by
    if effective_sort == "fresher_first":
        query = query.order_by(_fresher_first_rank_expr().asc(), Job.created_at.desc(), Job.record_id)
    elif effective_sort == "newest":
        query = query.order_by(Job.created_at.desc(), Job.record_id)
    elif effective_sort == "oldest":
        query = query.order_by(Job.created_at.asc(), Job.record_id)
    elif effective_sort == "company":
        query = query.order_by(Company.name.asc(), Job.job_title.asc())
    elif effective_sort == "title":
        query = query.order_by(Job.job_title.asc())
    elif effective_sort == "experience_asc":
        query = query.order_by(func.coalesce(Job.experience_min_months, 9999).asc(), Job.created_at.desc())
    elif effective_sort == "experience_desc":
        query = query.order_by(func.coalesce(Job.experience_min_months, -1).desc(), Job.created_at.desc())

    jobs = db.scalars(query.limit(limit).offset(offset)).all()

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "count": len(jobs),
        "has_next": offset + len(jobs) < total,
        "has_previous": offset > 0,
        "results": [serialize_job(job, live_checked_at=job_checked_at(job.record_id) if live_only else None) for job in jobs],
    }


@router.get("/filters")
def get_job_filters(db: Session = Depends(get_db)):
    def distinct_values(column):
        return db.scalars(
            select(column)
            .distinct()
            .where(column.is_not(None))
            .order_by(column)
        ).all()

    all_jobs = db.scalars(select(Job)).all()
    degrees: set[str] = set()
    grad_years: set[str] = set()
    present_industries: set[str] = set()
    sources_set: set[str] = set()

    for job in all_jobs:
        for q in (job.required_qualifications or []):
            if q:
                degrees.add(str(q))
        for gy in (job.graduation_years or []):
            if gy:
                grad_years.add(str(gy))
        if job.industry and job.industry != "Unknown":
            present_industries.add(job.industry)
        for ind in (job.industries or []):
            if ind and ind != "Unknown":
                present_industries.add(ind)
        if job.ats_platform:
            sources_set.add(job.ats_platform)
        if job.source_type:
            sources_set.add(job.source_type)

    return {
        "opportunity_types": distinct_values(Job.opportunity_type),
        "employment_types": list(EMPLOYMENT_TYPES),
        "eligibility_statuses": distinct_values(Job.eligibility_status),
        "candidate_eligibility_statuses": list(CANDIDATE_ELIGIBILITY_STATES),
        "publication_statuses": distinct_values(Job.publication_status),
        "review_statuses": distinct_values(Job.review_status),
        "cities": distinct_values(Company.city),
        "areas": distinct_values(Job.area),
        "skills": distinct_values(JobSkill.skill_name),
        "industries": list(INDUSTRY_GROUPS),
        "present_industries": sorted(present_industries),
        "degrees": sorted(degrees),
        "graduation_years": sorted(grad_years),
        "sources": sorted(sources_set),
        "experience_levels": [
            "FRESHER",
            "0_YEARS",
            "0_1_YEARS",
            "0_2_YEARS",
            "1_3_YEARS",
            "3_5_YEARS",
            "5_8_YEARS",
            "8_PLUS_YEARS",
            "INTERNSHIP",
            "NOT_SPECIFIED",
        ],
    }


@router.get("/fresher-shortlist")
def get_fresher_shortlist():
    shortlist_data = {}
    if FRESHER_SHORTLIST_PATH.exists():
        shortlist_data = json.loads(FRESHER_SHORTLIST_PATH.read_text(encoding="utf-8"))

    preview_buckets = {}
    if FRESHER_PREVIEW_PATH.exists():
        preview_json = json.loads(FRESHER_PREVIEW_PATH.read_text(encoding="utf-8"))
        preview_buckets = preview_json.get("buckets") or {}

    items = []
    seen_urls = set()
    for bucket_name, source_list in [
        ("READY_TO_APPLY", shortlist_data.get("ready_to_apply") or preview_buckets.get("READY_TO_APPLY") or []),
        ("INTERNSHIP", shortlist_data.get("internships") or preview_buckets.get("INTERNSHIP") or []),
        ("ELIGIBILITY_REVIEW", shortlist_data.get("eligibility_review") or preview_buckets.get("ELIGIBILITY_REVIEW") or []),
    ]:
        for entry in source_list:
            key = (entry.get("application_url") or entry.get("job_url") or f"{entry.get('company')}::{entry.get('role')}").lower()
            if key in seen_urls:
                continue
            seen_urls.add(key)

            role_lower = str(entry.get("role") or "").lower()
            if bucket_name == "INTERNSHIP" or "intern" in role_lower:
                opp_type = "INTERNSHIP"
            elif "trainee" in role_lower or "graduate engineer" in role_lower:
                opp_type = "GRADUATE_TRAINEE"
            else:
                opp_type = "EMPLOYMENT"

            elig = "FRESHER_ELIGIBLE" if bucket_name == "READY_TO_APPLY" else (
                "INTERNSHIP" if bucket_name == "INTERNSHIP" else "REVIEW_REQUIRED"
            )

            items.append({
                "record_id": entry.get("existing_db_record_id") or f"SHORTLIST-{entry.get('company_id') or len(items) + 1}",
                "shortlist_bucket": bucket_name,
                "is_shortlist_preview": not bool(entry.get("already_in_db")),
                "company_id": entry.get("company_id"),
                "company": entry.get("company"),
                "city": entry.get("city") or entry.get("location"),
                "job_title": entry.get("role"),
                "opportunity_type": opp_type,
                "eligibility_status": elig,
                "publication_status": "VERIFIED_ACTIVE" if entry.get("employer_url_verified") else "UNVERIFIED",
                "verification_status": entry.get("verification_status"),
                "experience": entry.get("experience"),
                "graduation_eligibility": entry.get("graduation_eligibility"),
                "skills": entry.get("skills") or [],
                "technologies": entry.get("skills") or [],
                "job_url": entry.get("job_url"),
                "application_url": entry.get("application_url") or entry.get("job_url"),
                "ats_platform": entry.get("ats_platform"),
                "reasons": entry.get("reasons") or [],
            })

    return {
        "database_modified": False,
        "candidate_profile": shortlist_data.get("candidate_profile") or {"graduation_year": 2026},
        "summary": {
            "ready_to_apply": sum(1 for i in items if i["shortlist_bucket"] == "READY_TO_APPLY"),
            "internship": sum(1 for i in items if i["shortlist_bucket"] == "INTERNSHIP"),
            "eligibility_review": sum(1 for i in items if i["shortlist_bucket"] == "ELIGIBILITY_REVIEW"),
            "total": len(items),
        },
        "results": items,
    }


@router.get("/{record_id}")
def get_job(record_id: str, live_only: bool = False, db: Session = Depends(get_db)):
    job = db.scalar(
        select(Job)
        .where(Job.record_id == record_id)
        .options(
            selectinload(Job.company),
            selectinload(Job.sources),
            selectinload(Job.skills),
        )
    )

    if not job or (live_only and record_id not in job_feed_state()[1]):
        raise HTTPException(status_code=404, detail="Current job record not found")

    return serialize_job(job, live_checked_at=job_checked_at(record_id) if live_only else None)
