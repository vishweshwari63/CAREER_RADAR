"""Phase 1 — Canonical source categorization for discovered job opportunities."""

from __future__ import annotations

from typing import Any

from backend.app.discovery.job_review_pipeline import ATS_OR_FORM_HOSTS, _get_root_domain
from backend.app.linkedin_intel.extractor import classify_single_url, clean_extracted_url
from backend.app.scraper.ats_detector import detect_ats_platform

SOURCE_CATEGORIES = (
    "OFFICIAL_CAREER_PAGE",
    "ATS_PLATFORM",
    "LINKEDIN_JOB",
    "LINKEDIN_POST",
    "JOB_BOARD_OR_THIRD_PARTY",
    "UNKNOWN",
)

SUPPORTED_ATS_PLATFORMS = {
    "Greenhouse",
    "Lever",
    "Workday",
    "SmartRecruiters",
    "Ashby",
    "Recruitee",
    "Darwinbox",
    "Zoho Recruit",
    "Keka",
    "Freshteam",
    "Workable",
    "BambooHR",
    "iCIMS",
    "RippleHire",
    "Oracle Recruiting",
    "SAP SuccessFactors",
    "Jobvite",
}

JOB_BOARD_DOMAINS = (
    "naukri.com",
    "indeed.com",
    "unstop.com",
    "internshala.com",
    "wellfound.com",
    "angel.co",
    "foundit.in",
    "monsterindia.com",
    "glassdoor.com",
    "glassdoor.co.in",
    "shine.com",
    "timesjobs.com",
    "cutshort.io",
    "instahyre.com",
    "hirist.tech",
    "freshersworld.com",
    "simplyhired.com",
    "ziprecruiter.com",
    "dice.com",
    "weekday.works",
)


def _matches_domain(root: str, domain_list: tuple[str, ...]) -> bool:
    if not root:
        return False
    return any(root == d or root.endswith(f".{d}") for d in domain_list)


def classify_source_url(
    url: str | None,
    *,
    company_website: str | None = None,
    company_career_url: str | None = None,
) -> dict[str, Any]:
    """Classify an opportunity URL into canonical CareerRadar source categories.

    LinkedIn posts and third-party job boards are never marked as official
    company application URLs.
    """
    cleaned = clean_extracted_url(url)
    if not cleaned:
        return {
            "source_category": "UNKNOWN",
            "ats_platform": None,
            "is_official_company_domain": False,
            "is_supported_ats": False,
            "can_be_official_application_url": False,
            "cleaned_url": None,
            "reason": "URL is missing or malformed",
        }

    url_kind = classify_single_url(cleaned)
    root = _get_root_domain(cleaned)
    ats = detect_ats_platform(url=cleaned)
    ats_name = ats if ats and ats != "Custom" else None

    if url_kind == "LINKEDIN_POST_URL":
        return {
            "source_category": "LINKEDIN_POST",
            "ats_platform": None,
            "is_official_company_domain": False,
            "is_supported_ats": False,
            "can_be_official_application_url": False,
            "cleaned_url": cleaned,
            "reason": "LinkedIn post URL is a social post, not an official company application URL",
        }

    if url_kind == "LINKEDIN_JOB_URL":
        return {
            "source_category": "LINKEDIN_JOB",
            "ats_platform": None,
            "is_official_company_domain": False,
            "is_supported_ats": False,
            "can_be_official_application_url": False,
            "cleaned_url": cleaned,
            "reason": "LinkedIn job posting link (not an official direct company portal)",
        }

    if url_kind in {"LINKEDIN_SEARCH_RESULTS_URL", "LINKEDIN_OTHER_URL", "NON_JOB_UTILITY_URL"}:
        return {
            "source_category": "JOB_BOARD_OR_THIRD_PARTY",
            "ats_platform": None,
            "is_official_company_domain": False,
            "is_supported_ats": False,
            "can_be_official_application_url": False,
            "cleaned_url": cleaned,
            "reason": f"Non-application utility/search URL ({url_kind})",
        }

    if ats_name in SUPPORTED_ATS_PLATFORMS or _matches_domain(root, ATS_OR_FORM_HOSTS):
        return {
            "source_category": "ATS_PLATFORM",
            "ats_platform": ats_name or "Recognized ATS",
            "is_official_company_domain": False,
            "is_supported_ats": True,
            "can_be_official_application_url": True,
            "cleaned_url": cleaned,
            "reason": f"Recognized ATS platform ({ats_name or root})",
        }

    if _matches_domain(root, JOB_BOARD_DOMAINS):
        return {
            "source_category": "JOB_BOARD_OR_THIRD_PARTY",
            "ats_platform": None,
            "is_official_company_domain": False,
            "is_supported_ats": False,
            "can_be_official_application_url": False,
            "cleaned_url": cleaned,
            "reason": f"Third-party job board domain ({root}) cannot be labeled official company apply URL",
        }

    company_roots = {
        r for r in (_get_root_domain(company_website), _get_root_domain(company_career_url)) if r
    }
    if root and root in company_roots:
        return {
            "source_category": "OFFICIAL_CAREER_PAGE",
            "ats_platform": ats_name,
            "is_official_company_domain": True,
            "is_supported_ats": bool(ats_name),
            "can_be_official_application_url": True,
            "cleaned_url": cleaned,
            "reason": f"Matches verified company domain ({root})",
        }

    if url_kind == "OFFICIAL_CAREER_URL":
        return {
            "source_category": "OFFICIAL_CAREER_PAGE",
            "ats_platform": ats_name,
            "is_official_company_domain": False,
            "is_supported_ats": bool(ats_name),
            "can_be_official_application_url": True,
            "cleaned_url": cleaned,
            "reason": "Direct company career-path URL",
        }

    return {
        "source_category": "JOB_BOARD_OR_THIRD_PARTY",
        "ats_platform": ats_name,
        "is_official_company_domain": False,
        "is_supported_ats": bool(ats_name),
        "can_be_official_application_url": False,
        "cleaned_url": cleaned,
        "reason": f"External unconfirmed domain ({root or 'unknown'})",
    }
