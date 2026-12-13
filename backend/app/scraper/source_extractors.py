"""Location-aware and ATS-specific career source extractors + source monitoring."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
from typing import Any

from bs4 import BeautifulSoup
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.models import CompanySource

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
NO_VACANCY_RE = re.compile(
    r"\b(?:no\s+open\s+roles?\s+(?:listed\s+)?right\s+now|no\s+current\s+openings?|"
    r"currently\s+no\s+open\s+positions?|no\s+vacancies\s+at\s+the\s+moment)\b",
    re.I,
)

SOURCE_MONITOR_INTERVAL_HOURS = 6


def _strip_html(html_text: str | None) -> str:
    if not html_text:
        return ""
    soup = BeautifulSoup(html_text, "lxml")
    return " ".join(soup.get_text(" ", strip=True).split())


def matches_city_filter(
    job_city: str | None,
    *,
    city_filter: str | None,
    location_aliases: list[str] | None = None,
) -> bool:
    """Strictly verify job city against city_filter and explicit aliases without cross-city leakage."""
    if not city_filter:
        return True
    allowed = {city_filter.strip().lower()}
    for alias in location_aliases or []:
        if alias and alias.strip():
            allowed.add(alias.strip().lower())
    actual = (job_city or "").strip().lower()
    return actual in allowed


async def extract_aptean_jibe_jobs(
    client: httpx.AsyncClient,
    *,
    city_filter: str | None = None,
    location_aliases: list[str] | None = None,
    api_url: str = "https://careers.aptean.com/api/jobs",
) -> dict[str, Any]:
    """Extract Aptean (Jibe / iCIMS) jobs with strict client-side city filtering."""
    resp = await client.get(api_url, params={"page": 1, "limit": 100})
    if resp.status_code >= 400:
        return {
            "extraction_status": "EXTRACTION_FAILED",
            "ats_platform": "iCIMS",
            "jobs": [],
            "failure_reason": f"HTTP {resp.status_code} from Aptean Jibe API",
        }

    payload = resp.json()
    raw_jobs = payload.get("jobs") or []
    matched_jobs: list[dict[str, Any]] = []

    for item in raw_jobs:
        data = item.get("data") if isinstance(item, dict) else None
        if not isinstance(data, dict):
            continue
        actual_city = data.get("city")
        if not matches_city_filter(actual_city, city_filter=city_filter, location_aliases=location_aliases):
            continue

        canonical_url = data.get("canonical_url") or (data.get("meta_data") or {}).get("canonical_url")
        apply_url = data.get("apply_url") or canonical_url
        matched_jobs.append({
            "req_id": data.get("req_id"),
            "job_title": data.get("title"),
            "city": actual_city,
            "state": data.get("state"),
            "country": data.get("country"),
            "description": _strip_html(data.get("description")),
            "job_url": canonical_url,
            "application_url": apply_url,
            "ats_platform": "iCIMS",
        })

    return {
        "extraction_status": "ACTIVE" if matched_jobs else "NO_OPEN_ROLES",
        "ats_platform": "iCIMS",
        "total_global_jobs": payload.get("totalCount", len(raw_jobs)),
        "jobs": matched_jobs,
        "failure_reason": None,
    }


async def extract_remnow_careers(
    client: httpx.AsyncClient,
    source_url: str = "https://remnow.co.in/careers",
) -> dict[str, Any]:
    """Inspect Remnow Solutions careers page, distinguishing open-application invites from actual vacancies."""
    resp = await client.get(source_url, follow_redirects=True)
    if resp.status_code >= 400:
        return {
            "extraction_status": "EXTRACTION_FAILED",
            "ats_platform": "Custom",
            "jobs": [],
            "contact_email": None,
            "failure_reason": f"HTTP {resp.status_code} loading Remnow careers",
        }

    soup = BeautifulSoup(resp.text or "", "lxml")
    text = " ".join(soup.get_text(" ", strip=True).split())
    emails = sorted(
        set(
            EMAIL_RE.findall(
                text + " " + " ".join(a.get("href", "") for a in soup.find_all("a", href=True))
            )
        )
    )
    contact_email = emails[0] if emails else None

    if NO_VACANCY_RE.search(text):
        return {
            "extraction_status": "NO_OPEN_ROLES",
            "ats_platform": "Custom",
            "jobs": [],
            "contact_email": contact_email,
            "open_application_notice": True,
            "failure_reason": None,
        }

    return {
        "extraction_status": "NEEDS_REVIEW",
        "ats_platform": "Custom",
        "jobs": [],
        "contact_email": contact_email,
        "open_application_notice": False,
        "failure_reason": "Page structure changed; manual check needed for newly posted vacancies",
    }


async def extract_ripplehire_jobs(
    client: httpx.AsyncClient,
    source_url: str,
    *,
    search_filter: str | None = None,
    geo_filter: str | None = None,
) -> dict[str, Any]:
    """Attempt RippleHire extraction safely; only mark ACTIVE if structured jobs actually return."""
    token_match = re.search(r"token=([A-Za-z0-9]+)", source_url)
    token = token_match.group(1) if token_match else ""
    base = source_url.split("/candidate/", 1)[0].rstrip("/") + "/candidate/"

    try:
        r_page = await client.get(source_url, follow_redirects=True)
        if r_page.status_code >= 400:
            return {
                "extraction_status": "EXTRACTION_FAILED",
                "ats_platform": "RippleHire",
                "jobs": [],
                "failure_reason": f"HTTP {r_page.status_code} loading RippleHire portal",
            }

        params_obj = {
            "token": token,
            "source": "CAREERSITE",
            "search": search_filter or "",
            "geo": geo_filter or "",
            "page": 1,
        }
        r_api = await client.post(
            f"{base}candidatejobsearch",
            data={"careerSiteUrlParams": json.dumps(params_obj), "lang": "en"},
        )
        if r_api.status_code == 200 and "json" in (r_api.headers.get("content-type") or "").lower():
            data = r_api.json()
            vo_list = data.get("jobVoList") or []
            if vo_list:
                jobs = [
                    {
                        "job_title": item.get("jobTitle") or item.get("title"),
                        "location": item.get("location") or item.get("city"),
                        "experience": item.get("experience"),
                        "description": _strip_html(item.get("jobDesc") or item.get("description")),
                        "application_url": f"{base}?token={token}&source=CAREERSITE#detail/job/{item.get('jobSeq')}",
                    }
                    for item in vo_list
                    if item.get("jobTitle") or item.get("title")
                ]
                if jobs:
                    return {
                        "extraction_status": "ACTIVE",
                        "ats_platform": "RippleHire",
                        "jobs": jobs,
                        "failure_reason": None,
                    }

        return {
            "extraction_status": "EXTRACTION_FAILED",
            "ats_platform": "RippleHire",
            "jobs": [],
            "failure_reason": "RippleHire did not return accessible job listings from SPA or JSON search",
        }
    except Exception as exc:
        return {
            "extraction_status": "EXTRACTION_FAILED",
            "ats_platform": "RippleHire",
            "jobs": [],
            "failure_reason": f"{type(exc).__name__}: {exc}",
        }


async def run_source_monitoring_cycle(
    db: Session,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Monitor enabled CompanySource rows and update tracking fields without corrupting verified company data."""
    now = datetime.now(timezone.utc)
    sources = db.scalars(
        select(CompanySource).where(CompanySource.monitoring_enabled.is_(True))
    ).all()

    summaries: list[dict[str, Any]] = []
    async with httpx.AsyncClient(
        transport=transport,
        headers={"User-Agent": "CareerRadar/1.0 (company source monitor)"},
        follow_redirects=True,
        timeout=20,
    ) as client:
        for src in sources:
            url_low = (src.source_url or "").lower()
            if "careers.aptean.com" in url_low:
                res = await extract_aptean_jibe_jobs(
                    client,
                    city_filter=src.location_filter,
                    location_aliases=list(src.location_aliases or []),
                )
            elif "remnow.co.in/careers" in url_low:
                res = await extract_remnow_careers(client, src.source_url)
            elif "ripplehire.com" in url_low:
                meta = src.metadata_json or {}
                res = await extract_ripplehire_jobs(
                    client,
                    src.source_url,
                    search_filter=meta.get("search_filter"),
                    geo_filter=src.location_filter,
                )
            else:
                try:
                    resp = await client.get(src.source_url)
                    res = {
                        "extraction_status": src.extraction_status if resp.status_code < 400 else "EXTRACTION_FAILED",
                        "ats_platform": src.ats_platform,
                        "jobs": [],
                        "failure_reason": None if resp.status_code < 400 else f"HTTP {resp.status_code}",
                    }
                except Exception as exc:
                    res = {
                        "extraction_status": "EXTRACTION_FAILED",
                        "ats_platform": src.ats_platform,
                        "jobs": [],
                        "failure_reason": f"{type(exc).__name__}: {exc}",
                    }

            status = res["extraction_status"]
            job_count = len(res.get("jobs") or [])

            if not dry_run:
                src.extraction_status = status
                src.last_discovered_job_count = job_count
                src.failure_reason = res.get("failure_reason")
                src.next_scheduled_scan = now + timedelta(hours=SOURCE_MONITOR_INTERVAL_HOURS)
                if status in {"ACTIVE", "NO_OPEN_ROLES", "CAREER_HUB"}:
                    src.last_successful_scan = now
                if res.get("contact_email"):
                    meta = dict(src.metadata_json or {})
                    meta["contact_email"] = res["contact_email"]
                    src.metadata_json = meta

            summaries.append({
                "source_id": src.id,
                "company_id": src.company_id,
                "source_url": src.source_url,
                "location_filter": src.location_filter,
                "extraction_status": status,
                "discovered_job_count": job_count,
                "failure_reason": res.get("failure_reason"),
            })

        if not dry_run:
            db.commit()

    return summaries
