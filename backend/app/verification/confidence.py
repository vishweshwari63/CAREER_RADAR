"""Phase 7 — Explainable Heuristic Verification Confidence Scoring."""

from __future__ import annotations

from typing import Any

CONFIDENCE_DISCLAIMER = (
    "Heuristic confidence score derived from URL provenance, ATS recognition, "
    "company verification, and metadata consistency; not proof of employer legitimacy."
)


def compute_verification_confidence(
    *,
    source_category: str,
    ats_platform: str | None,
    verification_status: str,
    application_availability: str,
    employer_verified: bool,
    metadata_validation: dict[str, Any],
) -> dict[str, Any]:
    """Compute an explainable 0-100 confidence score with structured evidence."""
    fields = metadata_validation.get("fields_present") or {}

    is_official = source_category == "OFFICIAL_CAREER_PAGE"
    is_ats = source_category == "ATS_PLATFORM" or bool(ats_platform)
    has_valid_app_page = application_availability == "DIRECT_APPLICATION_OPEN" and verification_status == "VERIFIED"
    has_explicit_status = verification_status in {"VERIFIED", "EXPIRED", "CLOSED", "ACCESS_RESTRICTED"}
    consistent_meta = bool(fields.get("company_name") and fields.get("job_title") and (fields.get("location") or fields.get("skills")))

    evidence = [
        {
            "signal": "official_company_source",
            "label": "Official company career source",
            "points": 25 if is_official else 0,
            "max_points": 25,
            "met": is_official,
            "detail": "Origin matches registered official employer domain" if is_official else "Not directly hosted on company domain",
        },
        {
            "signal": "recognized_ats_source",
            "label": "Recognized ATS platform",
            "points": 20 if is_ats else 0,
            "max_points": 20,
            "met": is_ats,
            "detail": f"Hosted on supported ATS ({ats_platform})" if is_ats else "No recognized ATS domain detected",
        },
        {
            "signal": "valid_application_page",
            "label": "Valid direct application page",
            "points": 20 if has_valid_app_page else 0,
            "max_points": 20,
            "met": has_valid_app_page,
            "detail": "Direct application link verified open" if has_valid_app_page else f"Application availability: {application_availability}",
        },
        {
            "signal": "confirmed_company_identity",
            "label": "Confirmed company in registry",
            "points": 15 if employer_verified else 0,
            "max_points": 15,
            "met": employer_verified,
            "detail": "Matched to verified company record in CareerRadar registry" if employer_verified else "Employer registry verification pending",
        },
        {
            "signal": "explicit_vacancy_status",
            "label": "Explicit vacancy check",
            "points": 10 if has_explicit_status else 0,
            "max_points": 10,
            "met": has_explicit_status,
            "detail": f"Status determined ({verification_status})" if has_explicit_status else "Vacancy status still unverified",
        },
        {
            "signal": "consistent_job_metadata",
            "label": "Consistent job details",
            "points": 10 if consistent_meta else 0,
            "max_points": 10,
            "met": consistent_meta,
            "detail": "Title, company, and skills/location present without conflict" if consistent_meta else "Core metadata incomplete",
        },
    ]

    score = min(100, sum(item["points"] for item in evidence))
    if verification_status in {"EXPIRED", "CLOSED", "INVALID_URL"}:
        score = min(score, 25)
    elif verification_status == "ACCESS_RESTRICTED":
        score = min(score, 65)

    return {
        "score": score,
        "evidence": evidence,
        "disclaimer": CONFIDENCE_DISCLAIMER,
    }
