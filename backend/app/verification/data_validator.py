"""Phase 4 — Job Metadata Validation and 4-Axis Separation."""

from __future__ import annotations

from typing import Any

from backend.app.linkedin_intel.classifier import classify_linkedin_opportunity
from backend.app.linkedin_intel.extractor import is_generic_job_label
from backend.app.matching.job_classifier import (
    classify_industry_and_function,
    evaluate_candidate_eligibility,
    extract_experience_details,
)


def validate_job_metadata(
    *,
    company_name: str | None,
    job_title: str | None,
    location: str | None = None,
    employment_type: str | None = None,
    experience_text: str | None = None,
    experience_min_months: int | None = None,
    experience_max_months: int | None = None,
    experience_level: str | None = None,
    graduation_years: list[str] | str | None = None,
    salary_text: str | None = None,
    skills: list[str] | None = None,
    description: str | None = None,
    application_url: str | None = None,
    posted_date: str | None = None,
    deadline: str | None = None,
    company_industry: str | None = None,
    verification_status: str = "UNVERIFIED",
    source_category: str = "UNKNOWN",
    application_availability: str = "UNAVAILABLE",
) -> dict[str, Any]:
    """Validate 11 job metadata dimensions without inventing missing values.

    Separates:
      1. job_relevance (role/industry relevance; IT companies with non-IT roles stay NON_IT)
      2. candidate_eligibility (2026 B.E. CSE match; software role w/ unknown experience remains discoverable)
      3. source_verification (verification_status + source_category)
      4. application_availability (application_availability + actionability)
    """
    issues: list[str] = []

    clean_company = (company_name or "").strip() or None
    if not clean_company:
        issues.append("missing_company_name")

    clean_title = (job_title or "").strip() or None
    if not clean_title or is_generic_job_label(clean_title):
        issues.append("missing_or_generic_job_title")

    clean_location = (location or "").strip() or None
    if not clean_location:
        issues.append("missing_location")

    clean_emp = (employment_type or "").strip().upper() or "UNKNOWN"

    # Never invent experience when unknown
    exp_details = extract_experience_details(
        description or experience_text or "",
        title=clean_title or "",
        existing_mentions=[experience_text] if experience_text else None,
    )
    resolved_exp_min = experience_min_months if experience_min_months is not None else exp_details.get("experience_min_months")
    resolved_exp_max = experience_max_months if experience_max_months is not None else exp_details.get("experience_max_months")
    resolved_exp_level = (
        experience_level
        if experience_level and experience_level != "NOT_SPECIFIED"
        else exp_details.get("experience_level", "NOT_SPECIFIED")
    )
    if resolved_exp_min is None and resolved_exp_max is None and resolved_exp_level == "NOT_SPECIFIED":
        issues.append("experience_not_specified")

    # Separate job relevance (strictly by job title & description — do not promote non-IT role just because company is IT)
    ind_info = classify_industry_and_function(
        clean_title,
        description or "",
        employment_type=clean_emp,
        company_industry=company_industry,
    )
    primary_industry = ind_info.get("industry") or "Unknown"
    if primary_industry in {"IT and Software", "Data and Analytics"}:
        job_relevance = "IT_SOFTWARE"
    elif primary_industry == "Unknown":
        job_relevance = "UNKNOWN"
    else:
        job_relevance = "NON_IT"

    grad_list = (
        [str(g) for g in graduation_years if str(g).strip()]
        if isinstance(graduation_years, list)
        else ([graduation_years.strip()] if isinstance(graduation_years, str) and graduation_years.strip() else [])
    )

    elig = evaluate_candidate_eligibility(
        {
            "job_title": clean_title or "",
            "description": description or "",
            "employment_type": clean_emp,
            "experience_min_months": resolved_exp_min,
            "experience_max_months": resolved_exp_max,
            "experience_level": resolved_exp_level,
            "graduation_years": grad_list,
            "industry": primary_industry,
            "industries": ind_info.get("industries") or [],
        }
    )

    # Fallback check using LinkedIn classifier so software roles with unknown exp stay discoverable (CHECK_ELIGIBILITY)
    li_cls = classify_linkedin_opportunity(
        {
            "job_title": clean_title,
            "company_name": clean_company,
            "experience_requirement": experience_text,
            "experience_min_years": (resolved_exp_min / 12.0) if resolved_exp_min is not None else None,
            "experience_max_years": (resolved_exp_max / 12.0) if resolved_exp_max is not None else None,
            "experience_min_months": resolved_exp_min,
            "experience_max_months": resolved_exp_max,
            "graduation_year_eligibility": ", ".join(grad_list) if grad_list else None,
            "required_skills": skills or [],
            "application_url": application_url,
        },
        raw_text=description or "",
    )

    cand_status = elig.get("candidate_eligibility") or "UNKNOWN"
    if job_relevance == "IT_SOFTWARE" and resolved_exp_level == "NOT_SPECIFIED" and cand_status == "UNKNOWN":
        cand_status = "NEEDS_REVIEW"

    is_software_discoverable = bool(
        job_relevance == "IT_SOFTWARE"
        or li_cls["classification"] in {"FRESHER", "INTERNSHIP", "GRADUATE_TRAINEE", "RELEVANT_UNSPECIFIED"}
    )

    if not application_url:
        issues.append("missing_application_url")

    fields_present = {
        "company_name": bool(clean_company),
        "job_title": bool(clean_title and not is_generic_job_label(clean_title)),
        "location": bool(clean_location),
        "employment_type": clean_emp != "UNKNOWN",
        "experience_requirements": resolved_exp_level != "NOT_SPECIFIED" or resolved_exp_min is not None,
        "graduation_eligibility": bool(grad_list),
        "salary_or_stipend": bool((salary_text or "").strip()),
        "skills": bool(skills),
        "application_url": bool(application_url),
        "publication_date": bool((posted_date or "").strip()),
        "application_deadline": bool((deadline or "").strip()),
    }

    return {
        "fields_present": fields_present,
        "quality_issues": issues,
        "is_software_discoverable": is_software_discoverable,
        "axes": {
            "job_relevance": {
                "category": job_relevance,
                "primary_industry": primary_industry,
                "industries": ind_info.get("industries") or [],
                "job_function": ind_info.get("job_function"),
            },
            "candidate_eligibility": {
                "status": cand_status,
                "reason": elig.get("eligibility_reason") or li_cls.get("eligibility_reason"),
                "experience_level": resolved_exp_level,
                "graduation_years": grad_list,
            },
            "source_verification": {
                "status": verification_status,
                "source_category": source_category,
            },
            "application_availability": {
                "status": application_availability,
                "actionable": application_availability in {"DIRECT_APPLICATION_OPEN", "CAREER_PAGE_ONLY"},
            },
        },
    }
