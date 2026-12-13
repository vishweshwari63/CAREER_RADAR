"""Phase 3 — Canonical Opportunity Verification Status & Application Availability."""

from __future__ import annotations

from typing import Any

from backend.app.discovery.job_review_pipeline import evaluate_application_response

CANONICAL_VERIFICATION_STATUSES = (
    "VERIFIED",
    "NEEDS_VERIFICATION",
    "UNVERIFIED",
    "EXPIRED",
    "CLOSED",
    "ACCESS_RESTRICTED",
    "INVALID_URL",
)

APPLICATION_AVAILABILITY_STATES = (
    "DIRECT_APPLICATION_OPEN",
    "CAREER_PAGE_ONLY",
    "CLOSED_OR_EXPIRED",
    "ACCESS_RESTRICTED",
    "UNAVAILABLE",
)

_CLOSED_KEYWORDS = (
    "position has been filled",
    "applications closed",
    "job is closed",
    "this job is closed",
    "vacancy closed",
    "closed",
)


def _has_application_form_signals(html_text: str) -> bool:
    lower = (html_text or "").lower()
    if not lower:
        return False
    return any(
        tok in lower
        for tok in (
            "apply now",
            "apply for this job",
            "submit application",
            "application-form",
            "greenhouse.io",
            "lever.co",
            "myworkdayjobs",
            "responsibilities",
            "qualifications",
        )
    )


def evaluate_verification_status(
    *,
    resolution: dict[str, Any],
    job_title: str = "",
    has_company_career_url: bool = False,
    explicit_expired_flag: bool = False,
    live_probed: bool = False,
) -> dict[str, Any]:
    """Determine canonical verification status and application availability.

    Important invariants:
    - HTTP 200 does NOT automatically mean a vacancy is open (soft-404 / closed text checked).
    - HTTP 403 or 429 does NOT automatically mean a vacancy is closed (classified ACCESS_RESTRICTED).
    """
    if resolution.get("is_malformed") and not has_company_career_url:
        return {
            "verification_status": "INVALID_URL",
            "application_availability": "UNAVAILABLE",
            "has_valid_application_destination": False,
            "is_expired": False,
            "retryable": False,
            "legacy_publication_status": "UNVERIFIED",
            "legacy_review_status": "MANUAL_REVIEW",
            "reason": resolution.get("resolution_error") or "Application and source URLs are invalid or missing",
        }

    if explicit_expired_flag:
        return {
            "verification_status": "EXPIRED",
            "application_availability": "CLOSED_OR_EXPIRED",
            "has_valid_application_destination": False,
            "is_expired": True,
            "retryable": False,
            "legacy_publication_status": "EXPIRED",
            "legacy_review_status": "EXPIRED",
            "reason": "Opportunity deadline passed or marked expired",
        }

    if resolution.get("access_restricted"):
        return {
            "verification_status": "ACCESS_RESTRICTED",
            "application_availability": "ACCESS_RESTRICTED",
            "has_valid_application_destination": False,
            "is_expired": False,
            "retryable": True,
            "legacy_publication_status": "UNVERIFIED",
            "legacy_review_status": "MANUAL_REVIEW",
            "reason": f"HTTP {resolution.get('http_status') or 'auth'} access restriction encountered; cannot confirm status without bypassing controls",
        }

    resolved_url = resolution.get("resolved_application_url")
    source_category = resolution.get("source_category") or "UNKNOWN"

    if live_probed:
        if resolution.get("resolution_error"):
            return {
                "verification_status": "NEEDS_VERIFICATION",
                "application_availability": "CAREER_PAGE_ONLY" if has_company_career_url else "UNAVAILABLE",
                "has_valid_application_destination": bool(resolved_url or has_company_career_url),
                "is_expired": False,
                "retryable": True,
                "legacy_publication_status": "UNVERIFIED",
                "legacy_review_status": "PENDING_VERIFICATION",
                "reason": resolution["resolution_error"],
            }

        link_eval = evaluate_application_response(
            resolution.get("original_source_url") or resolved_url or "",
            resolution.get("http_status"),
            resolution.get("final_url"),
            resolution.get("response_html") or "",
            job_title=job_title,
        )
        ev_status = link_eval["status"]
        ev_reason = link_eval.get("reason") or ""

        if ev_status == "WAF_OR_AUTH_BLOCKED":
            return {
                "verification_status": "ACCESS_RESTRICTED",
                "application_availability": "ACCESS_RESTRICTED",
                "has_valid_application_destination": False,
                "is_expired": False,
                "retryable": True,
                "legacy_publication_status": "UNVERIFIED",
                "legacy_review_status": "MANUAL_REVIEW",
                "reason": ev_reason,
            }

        if ev_status == "EXPIRED_OR_CLOSED":
            is_closed = any(tok in ev_reason.lower() for tok in _CLOSED_KEYWORDS)
            return {
                "verification_status": "CLOSED" if is_closed else "EXPIRED",
                "application_availability": "CLOSED_OR_EXPIRED",
                "has_valid_application_destination": False,
                "is_expired": True,
                "retryable": False,
                "legacy_publication_status": "EXPIRED",
                "legacy_review_status": "EXPIRED",
                "reason": ev_reason,
            }

        if ev_status == "INVALID":
            return {
                "verification_status": "INVALID_URL",
                "application_availability": "CAREER_PAGE_ONLY" if has_company_career_url else "UNAVAILABLE",
                "has_valid_application_destination": bool(has_company_career_url),
                "is_expired": False,
                "retryable": True,
                "legacy_publication_status": "UNVERIFIED",
                "legacy_review_status": "MANUAL_REVIEW",
                "reason": ev_reason,
            }

        # ACTIVE HTTP 200 validated response
        if source_category in {"ATS_PLATFORM", "OFFICIAL_CAREER_PAGE"} and resolved_url:
            has_form = _has_application_form_signals(resolution.get("response_html") or "")
            return {
                "verification_status": "VERIFIED",
                "application_availability": "DIRECT_APPLICATION_OPEN",
                "has_valid_application_destination": True,
                "is_expired": False,
                "retryable": False,
                "legacy_publication_status": "VERIFIED_ACTIVE",
                "legacy_review_status": "APPROVED",
                "reason": (
                    "Verified active application page with open listing signals"
                    if has_form
                    else "Verified active company/ATS job page"
                ),
            }

        return {
            "verification_status": "NEEDS_VERIFICATION",
            "application_availability": "CAREER_PAGE_ONLY" if has_company_career_url else "UNAVAILABLE",
            "has_valid_application_destination": bool(has_company_career_url or (resolved_url and source_category != "LINKEDIN_POST")),
            "is_expired": False,
            "retryable": False,
            "legacy_publication_status": "UNVERIFIED",
            "legacy_review_status": "PENDING_VERIFICATION",
            "reason": "HTTP 200 reached third-party/LinkedIn URL; official company destination not yet resolved",
        }

    # Offline / static evaluation (no live HTTP probe requested)
    if source_category == "LINKEDIN_POST":
        return {
            "verification_status": "NEEDS_VERIFICATION",
            "application_availability": "CAREER_PAGE_ONLY" if has_company_career_url else "UNAVAILABLE",
            "has_valid_application_destination": bool(has_company_career_url),
            "is_expired": False,
            "retryable": False,
            "legacy_publication_status": "UNVERIFIED",
            "legacy_review_status": "MANUAL_REVIEW",
            "reason": "LinkedIn post cannot be treated as an official application link",
        }

    if resolved_url and source_category in {"ATS_PLATFORM", "OFFICIAL_CAREER_PAGE"}:
        return {
            "verification_status": "VERIFIED" if has_company_career_url or source_category == "ATS_PLATFORM" else "NEEDS_VERIFICATION",
            "application_availability": "DIRECT_APPLICATION_OPEN",
            "has_valid_application_destination": True,
            "is_expired": False,
            "retryable": False,
            "legacy_publication_status": "VERIFIED_ACTIVE" if (has_company_career_url or source_category == "ATS_PLATFORM") else "UNVERIFIED",
            "legacy_review_status": "APPROVED" if (has_company_career_url or source_category == "ATS_PLATFORM") else "PENDING_VERIFICATION",
            "reason": f"Official/ATS link present ({source_category}); live probe available for freshness check",
        }

    if source_category == "LINKEDIN_JOB":
        return {
            "verification_status": "NEEDS_VERIFICATION",
            "application_availability": "CAREER_PAGE_ONLY" if has_company_career_url else "UNAVAILABLE",
            "has_valid_application_destination": bool(has_company_career_url),
            "is_expired": False,
            "retryable": False,
            "legacy_publication_status": "UNVERIFIED",
            "legacy_review_status": "PENDING_VERIFICATION",
            "reason": "LinkedIn job URL only; direct company/ATS application link needs verification",
        }

    if has_company_career_url:
        return {
            "verification_status": "UNVERIFIED",
            "application_availability": "CAREER_PAGE_ONLY",
            "has_valid_application_destination": True,
            "is_expired": False,
            "retryable": False,
            "legacy_publication_status": "UNVERIFIED",
            "legacy_review_status": "PENDING_VERIFICATION",
            "reason": "Only company career page available; direct listing verification pending",
        }

    return {
        "verification_status": "INVALID_URL" if resolution.get("is_malformed") else "UNVERIFIED",
        "application_availability": "UNAVAILABLE",
        "has_valid_application_destination": False,
        "is_expired": False,
        "retryable": False,
        "legacy_publication_status": "UNVERIFIED",
        "legacy_review_status": "PENDING_VERIFICATION",
        "reason": "No verified application destination or company career page available",
    }
