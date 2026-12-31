"""Phase 2 — Safe Application URL Resolution & Token Cleaning."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

import httpx
from careerradar_probe_limits import host_limited, record_limit

from backend.app.linkedin_intel.extractor import (
    clean_extracted_url,
    extract_linkedin_job_id,
    is_linkedin_url,
)
from backend.app.verification.source_classifier import classify_source_url

_AUTH_WALL_HINTS = (
    "/login",
    "/signin",
    "/sign-in",
    "/authwall",
    "/checkpoint",
    "/uas/login",
    "captcha",
    "cf-challenge",
)

_BROKEN_URL_TOKENS = ("example.com/none", "/careers/none", "undefined", "null")

_ATS_ID_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Greenhouse", re.compile(r"greenhouse\.io/(?:[^/]+/)?jobs/(\d+)", re.I)),
    ("Lever", re.compile(r"lever\.co/[^/]+/([a-f0-9\-]{8,})", re.I)),
    ("Ashby", re.compile(r"ashbyhq\.com/[^/]+/([a-f0-9\-]{8,})", re.I)),
    ("SmartRecruiters", re.compile(r"smartrecruiters\.com/[^/]+/(\d+[^/?#]*)", re.I)),
    ("Workday", re.compile(r"(?:myworkdayjobs|myworkdaysite)\.com/.*/job/[^/]+/([^/?#]+)", re.I)),
    ("Recruitee", re.compile(r"recruitee\.com/(?:o|offers)/([^/?#]+)", re.I)),
)


def extract_ats_job_id(url: str | None) -> str | None:
    """Extract canonical ATS listing identifier when present."""
    cleaned = clean_extracted_url(url)
    if not cleaned:
        return None
    for _, pat in _ATS_ID_PATTERNS:
        m = pat.search(cleaned)
        if m:
            return m.group(1).strip().lower()
    return None


def _is_malformed_or_placeholder(url: str | None) -> bool:
    if not url:
        return True
    cleaned = clean_extracted_url(url)
    if not cleaned:
        return True
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or "." not in parsed.netloc:
        return True
    lower = cleaned.lower()
    if any(tok in lower for tok in _BROKEN_URL_TOKENS):
        return True
    return False


async def resolve_application_url(
    source_url: str | None,
    *,
    application_url: str | None = None,
    company_website: str | None = None,
    company_career_url: str | None = None,
    follow_live_redirects: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Resolve and sanitize application URLs while preserving original source_url.

    Never bypasses authentication, CAPTCHAs, or WAF restrictions, and never
    invents application links when none exist.
    """
    original_source_url = source_url.strip() if isinstance(source_url, str) and source_url.strip() else None
    cleaned_source_url = clean_extracted_url(original_source_url)
    cleaned_app_candidate = clean_extracted_url(application_url)

    # Do not accept LinkedIn post/search/utility links as an official direct application link
    app_candidate_info = classify_source_url(
        cleaned_app_candidate,
        company_website=company_website,
        company_career_url=company_career_url,
    )
    if cleaned_app_candidate and app_candidate_info["source_category"] in {"LINKEDIN_POST", "JOB_BOARD_OR_THIRD_PARTY"}:
        if is_linkedin_url(cleaned_app_candidate) or "non-application" in (app_candidate_info["reason"] or "").lower():
            resolved_candidate = None
        else:
            resolved_candidate = cleaned_app_candidate
    else:
        resolved_candidate = cleaned_app_candidate

    probe_target = resolved_candidate or cleaned_source_url
    probe_source_info = classify_source_url(
        probe_target,
        company_website=company_website,
        company_career_url=company_career_url,
    )

    if not probe_target or _is_malformed_or_placeholder(probe_target):
        return {
            "original_source_url": original_source_url,
            "cleaned_source_url": cleaned_source_url,
            "resolved_application_url": None,
            "source_category": probe_source_info["source_category"],
            "ats_platform": probe_source_info["ats_platform"],
            "linkedin_job_id": extract_linkedin_job_id(original_source_url),
            "ats_job_id": None,
            "http_status": None,
            "response_html": "",
            "final_url": None,
            "access_restricted": False,
            "is_malformed": bool(original_source_url or application_url),
            "redirect_followed": False,
            "resolution_error": "Malformed or missing application URL",
        }

    http_status: int | None = None
    response_html = ""
    final_url = probe_target
    redirect_followed = False
    access_restricted = False
    resolution_error: str | None = None

    if follow_live_redirects and transport is None and host_limited(probe_target):
        http_status = 429
        access_restricted = True
        resolution_error = 'Host rate-limit cooldown'
    elif follow_live_redirects:
        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                max_redirects=5,
                timeout=12.0,
                transport=transport,
                headers={"User-Agent": "CareerRadarVerificationBot/1.0 (+https://careerradar.local)"},
            ) as client:
                resp = await client.get(probe_target)
                http_status = resp.status_code
                if http_status == 429 and transport is None:
                    record_limit(probe_target, resp.headers.get('Retry-After'))
                    record_limit(str(resp.url), resp.headers.get('Retry-After'))
                raw_final = str(resp.url)
                cleaned_final = clean_extracted_url(raw_final) or raw_final
                redirect_followed = cleaned_final != probe_target
                final_url = cleaned_final
                response_html = resp.text or ""
                lower_final = final_url.lower()
                if http_status in (401, 403, 429) or any(h in lower_final for h in _AUTH_WALL_HINTS):
                    access_restricted = True
        except httpx.HTTPError as exc:
            resolution_error = f"HTTP resolution error: {type(exc).__name__}"

    final_info = classify_source_url(
        final_url,
        company_website=company_website,
        company_career_url=company_career_url,
    )

    # Determine final safe resolved_application_url (never label a LinkedIn post or broken auth redirect as direct apply)
    if _is_malformed_or_placeholder(final_url):
        safe_resolved = None
    elif final_info["source_category"] == "LINKEDIN_POST":
        safe_resolved = None
    elif not resolved_candidate and final_info["source_category"] in {"LINKEDIN_JOB", "JOB_BOARD_OR_THIRD_PARTY"} and not follow_live_redirects:
        # Preserve official direct candidate if explicitly provided, else keep None when source is unprobed social/job-board
        safe_resolved = resolved_candidate
    elif final_info["can_be_official_application_url"]:
        safe_resolved = final_url
    else:
        safe_resolved = resolved_candidate if resolved_candidate and app_candidate_info["can_be_official_application_url"] else final_url if resolved_candidate else None

    return {
        "original_source_url": original_source_url,
        "cleaned_source_url": cleaned_source_url,
        "resolved_application_url": safe_resolved,
        "source_category": final_info["source_category"] if follow_live_redirects else probe_source_info["source_category"],
        "ats_platform": final_info["ats_platform"] or probe_source_info["ats_platform"],
        "linkedin_job_id": extract_linkedin_job_id(final_url) or extract_linkedin_job_id(original_source_url),
        "ats_job_id": extract_ats_job_id(final_url) or extract_ats_job_id(probe_target),
        "http_status": http_status,
        "response_html": response_html,
        "final_url": final_url,
        "access_restricted": access_restricted,
        "is_malformed": False,
        "redirect_followed": redirect_followed,
        "resolution_error": resolution_error,
    }
