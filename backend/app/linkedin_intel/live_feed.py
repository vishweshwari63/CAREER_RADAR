"""Live employer-page checks for the LinkedIn Intel display."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from backend.app.core.database import SessionLocal
from backend.app.discovery.job_review_pipeline import evaluate_application_response, extract_visible_text
from backend.app.linkedin_intel.extractor import clean_extracted_url, extract_linkedin_job_id
from backend.app.matching.job_normalizer import normalize_text
from backend.app.models.models import LinkedInOpportunity
from backend.app.verification.source_classifier import classify_source_url
from backend.app.verification.url_resolver import resolve_application_url
from backend.app.linkedin_intel.validator import _parse_deadline_expired

FRESH_FOR = timedelta(minutes=5)
_checked_at = None
_live_ids: set[int] = set()
_row_checked_at: dict[int, datetime] = {}
_task: asyncio.Task | None = None
_error = False


def identity_keys(row) -> set[str]:
    keys = set()
    for url in (row.source_url, row.application_url):
        if not url:
            continue
        li_id = extract_linkedin_job_id(url)
        if li_id:
            keys.add(f"linkedin:{li_id}")
            continue
        if url == row.source_url and url != row.application_url:
            continue  # A single hiring post may describe multiple jobs.
        parsed = urlsplit(clean_extracted_url(url) or "")
        if parsed.scheme in ("http", "https") and parsed.hostname and parsed.path.strip("/"):
            # Keep query parameters, which can identify different vacancies.
            keys.add("url:" + urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), parsed.query, "")))
    return keys


def deduplicate_by_identity(ordered, key_fn):
    """Keep the first item per connected set of vacancy identifiers."""
    groups = []
    for row in ordered:
        keys = set(key_fn(row))
        matches = [i for i, group in enumerate(groups) if group and group[1] & keys]
        if not matches:
            groups.append([row, keys])
            continue
        first = matches[0]
        groups[first][1].update(keys)
        for i in matches[1:]:
            groups[first][1].update(groups[i][1])
            groups[i] = None
    return [group[0] for group in groups if group]


def _row_preference_key(row):
    title = (getattr(row, "job_title", None) or "").strip()
    generic_title = (not title) or title.lower() in {"unspecified software role", "engineer"} or title.startswith("http")
    return (
        getattr(row, "user_status", None) in {"SAVED", "APPLIED"},
        not generic_title,
        bool((getattr(row, "company_name", None) or "").strip()),
        bool(getattr(row, "matched_company_id", None)),
        bool((getattr(row, "location", None) or "").strip()),
        row.id,
    )


def deduplicate_rows(rows):
    """Prefer saved/applied and complete records when copies exist."""
    ordered = sorted(rows, key=_row_preference_key, reverse=True)
    return deduplicate_by_identity(ordered, identity_keys)


async def check_live_row(row, transport=None) -> bool:
    if row.is_expired or _parse_deadline_expired(row.deadline) or row.suspicious_flags or not row.application_url:
        return False
    company = row.matched_company
    company_name = getattr(row, "company_name", None) or (company.name if company else None)
    if not company_name:
        return False
    website = company.website if company else None
    career = company.career_url if company else None
    initial = classify_source_url(row.application_url, company_website=website, company_career_url=career)
    if initial["source_category"] not in {"ATS_PLATFORM", "OFFICIAL_CAREER_PAGE"}:
        return False
    if initial["source_category"] == "OFFICIAL_CAREER_PAGE" and not initial["is_official_company_domain"]:
        return False
    resolution = await resolve_application_url(
        row.source_url, application_url=row.application_url, company_website=website,
        company_career_url=career, follow_live_redirects=True, transport=transport,
    )
    if (resolution.get("http_status") != 200 or resolution.get("resolution_error")
            or resolution.get("access_restricted") or not resolution.get("resolved_application_url")
            or resolution.get("source_category") not in {"ATS_PLATFORM", "OFFICIAL_CAREER_PAGE"}):
        return False
    final_info = classify_source_url(resolution["resolved_application_url"], company_website=website, company_career_url=career)
    if final_info["source_category"] == "OFFICIAL_CAREER_PAGE" and not final_info["is_official_company_domain"]:
        return False
    path = urlsplit(resolution["resolved_application_url"]).path
    if final_info["source_category"] == "OFFICIAL_CAREER_PAGE" and not re.search(
            r"/(?:jobs?|positions?|vacancies|careers|opportunities|requisitions?)/[^/]+", path, re.I):
        return False
    html = resolution.get("response_html") or ""
    evaluation = evaluate_application_response(row.application_url, 200, resolution.get("final_url"), html, row.job_title)
    if not evaluation["active"]:
        return False
    visible = normalize_text(extract_visible_text(html))
    title = normalize_text(row.job_title)
    # A generic careers page or unrelated vacancy is insufficient evidence.
    return bool(title and normalize_text(company_name) in visible and re.search(r"\b" + re.escape(title) + r"\b", visible)
                and any(signal in visible for signal in ("apply", "application", "responsibilities", "qualifications")))


def feed_state():
    now = datetime.now(timezone.utc)
    fresh = bool(_checked_at and now - _checked_at < FRESH_FOR and not _error)
    ids = {i for i in _live_ids if i in _row_checked_at and now - _row_checked_at[i] < FRESH_FOR} if fresh else set()
    return {"fresh": fresh, "refreshing": bool(_task and not _task.done()),
            "checked_at": _checked_at, "error": _error}, ids


def checked_at_for(row_id):
    return _row_checked_at.get(row_id)


async def _refresh():
    global _checked_at, _live_ids, _row_checked_at, _error
    try:
        with SessionLocal() as db:
            rows = db.scalars(select(LinkedInOpportunity).options(selectinload(LinkedInOpportunity.matched_company))).all()
            semaphore = asyncio.Semaphore(5)
            async def check(row):
                async with semaphore:
                    try:
                        return (row.id, datetime.now(timezone.utc)) if await asyncio.wait_for(check_live_row(row), timeout=6) else None
                    except (httpx.HTTPError, ValueError, TimeoutError):
                        return None
            results = await asyncio.gather(*(check(row) for row in rows))
            times = dict(result for result in results if result is not None)
            confirmed = set(times)
            _live_ids = {r.id for r in deduplicate_rows([r for r in rows if r.id in confirmed])}
            _row_checked_at = {i: times[i] for i in _live_ids}
        _checked_at = datetime.now(timezone.utc)
        _error = False
    except Exception:
        _live_ids = set()
        _row_checked_at = {}
        _checked_at = None
        _error = True


def start_refresh(force=False):
    global _task
    state, _ = feed_state()
    if not state["refreshing"] and (force or not state["fresh"]):
        _task = asyncio.create_task(_refresh())
    return feed_state()[0]


async def monitor_live_feed():
    """Refresh both feeds while the API is running, including at startup."""
    from backend.app.linkedin_intel.live_jobs_feed import start_job_refresh

    while True:
        start_refresh(force=True)
        start_job_refresh(force=True)
        await asyncio.sleep(FRESH_FOR.total_seconds())
