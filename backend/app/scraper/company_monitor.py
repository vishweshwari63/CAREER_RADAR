import asyncio
from datetime import datetime, timedelta, timezone
import hashlib

import httpx
from sqlalchemy import select

from backend.app.core.database import SessionLocal
from backend.app.matching.job_normalizer import normalize_text, normalize_url
from backend.app.models.models import Company, Job, ScanHistory
from backend.app.scraper.career_finder import (
    check_website,
    find_career_page,
    validate_career_response,
)
from backend.app.scraper.spa_renderer import SpaBrowserSession, render_spa_page

COMPANY_MONITORING_STATUSES = (
    "OPENINGS_DETECTED",
    "NO_OPENINGS_FOUND",
    "CAREER_PAGE_NOT_FOUND",
    "ACCESS_RESTRICTED",
    "SCAN_FAILED",
    "NOT_YET_SCANNED",
)


def compute_description_hash(text: str | None) -> str | None:
    norm = normalize_text(text or "")
    if not norm:
        return None
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:32]


def resolve_company_monitoring_status(
    company: Company,
    *,
    active_job_count: int = 0,
) -> str:
    """Derive canonical company career-page monitoring status without conflating errors with zero jobs."""
    scan_status = (company.last_scan_status or "").upper()
    verif_status = (company.verification_status or "").upper()

    if scan_status in {"ACCESS_RESTRICTED", "HTTP_403", "HTTP_429", "WAF_BLOCKED"}:
        return "ACCESS_RESTRICTED"
    if scan_status in {"SCAN_FAILED", "WEBSITE_UNAVAILABLE", "FAILED"}:
        return "SCAN_FAILED"
    if active_job_count > 0:
        return "OPENINGS_DETECTED"
    if not company.last_scanned_at and verif_status != "CAREER_PAGE_FOUND":
        if verif_status == "NO_CAREER_PAGE_FOUND":
            return "CAREER_PAGE_NOT_FOUND"
        if verif_status == "WEBSITE_UNAVAILABLE":
            return "SCAN_FAILED"
        return "NOT_YET_SCANNED"
    if not company.career_url or verif_status == "NO_CAREER_PAGE_FOUND":
        return "CAREER_PAGE_NOT_FOUND"
    if not company.last_scanned_at:
        return "NOT_YET_SCANNED"
    return "NO_OPENINGS_FOUND"


def evaluate_company_job_deltas(
    existing_jobs: list[Job],
    observed_jobs: list[dict],
    *,
    scan_succeeded: bool,
    now: datetime | None = None,
) -> dict[str, list[dict]]:
    """Detect newly published jobs, changed descriptions, and removed/closed vacancies non-destructively.

    When scan_succeeded is False (e.g. ACCESS_RESTRICTED or SCAN_FAILED), no existing
    vacancies are ever marked removed or closed.
    """
    ts = now or datetime.now(timezone.utc)
    by_url: dict[str, Job] = {}
    by_title: dict[str, Job] = {}
    for job in existing_jobs:
        if job.application_url:
            nu = normalize_url(job.application_url)
            if nu:
                by_url[nu] = job
        if job.source_url:
            su = normalize_url(job.source_url)
            if su:
                by_url[su] = job
        nt = normalize_text(job.normalized_title or job.job_title)
        if nt:
            by_title[nt] = job

    seen_ids: set[str] = set()
    new_jobs: list[dict] = []
    changed_descriptions: list[dict] = []
    removed_or_closed: list[dict] = []

    for item in observed_jobs:
        app_u = normalize_url(item.get("application_url") or item.get("source_url") or "")
        t_norm = normalize_text(item.get("job_title") or "")
        match = (app_u and by_url.get(app_u)) or (t_norm and by_title.get(t_norm))
        obs_hash = compute_description_hash(item.get("description"))

        if match is None:
            new_jobs.append({
                "job_title": item.get("job_title"),
                "application_url": item.get("application_url") or item.get("source_url"),
                "description_hash": obs_hash,
            })
        else:
            seen_ids.add(match.record_id)
            old_hash = compute_description_hash(match.description)
            if obs_hash and old_hash and obs_hash != old_hash:
                changed_descriptions.append({
                    "record_id": match.record_id,
                    "job_title": match.job_title,
                    "old_hash": old_hash,
                    "new_hash": obs_hash,
                    "detected_at": ts.isoformat(),
                })

    if scan_succeeded and observed_jobs:
        for job in existing_jobs:
            if job.record_id not in seen_ids and not job.is_expired:
                removed_or_closed.append({
                    "record_id": job.record_id,
                    "job_title": job.job_title,
                    "previous_publication_status": job.publication_status,
                })

    return {
        "new_jobs": new_jobs,
        "changed_descriptions": changed_descriptions,
        "removed_or_closed": removed_or_closed,
    }


SCAN_INTERVAL_HOURS = 6
CONCURRENCY = 3


async def scan_company(
    client,
    semaphore,
    company_data,
    browser_session: SpaBrowserSession | None = None,
):
    async with semaphore:
        company_id = company_data["id"]
        website = company_data["website"]
        previous_career_url = company_data.get("career_url")
        previous_verification_status = company_data.get("verification_status")

        if not website:
            return {
                "id": company_id,
                "status": "NEEDS_RESEARCH",
                "verification_status": "NEEDS_RESEARCH",
                "career_url": None,
                "ats_platform": None,
                "preserve_existing_career_url": False,
                "reason": "No website registered",
            }

        if not website.startswith(("http://", "https://")):
            website = "https://" + website

        website_result = await check_website(client, website)

        if not website_result["accessible"] or not website_result["final_url"]:
            code = website_result.get("status_code")
            is_restricted = code in (401, 403, 429)
            return {
                "id": company_id,
                "status": "ACCESS_RESTRICTED" if is_restricted else "SCAN_FAILED",
                "verification_status": (
                    "CAREER_PAGE_FOUND"
                    if previous_verification_status == "CAREER_PAGE_FOUND"
                    else ("MANUAL_REVIEW" if is_restricted else "WEBSITE_UNAVAILABLE")
                ),
                "career_url": previous_career_url if previous_verification_status == "CAREER_PAGE_FOUND" else None,
                "ats_platform": company_data.get("ats_platform") if previous_verification_status == "CAREER_PAGE_FOUND" else None,
                "preserve_existing_career_url": previous_verification_status == "CAREER_PAGE_FOUND",
                "reason": website_result.get("error") or f"HTTP {code}",
            }

        final_url = website_result["final_url"]
        homepage_html = website_result.get("html", "")

        # Periodically revalidate an existing career URL with strict content checks.
        if previous_career_url:
            try:
                response = await client.get(
                    previous_career_url,
                    follow_redirects=True,
                    timeout=18,
                )

                validation = validate_career_response(
                    candidate_url=previous_career_url,
                    status_code=response.status_code,
                    final_url=str(response.url),
                    html_text=response.text or "",
                    website_url=final_url,
                    homepage_html=homepage_html,
                    from_homepage_link=True,
                )

                if (
                    response.status_code < 400
                    and validation["status"] == "MANUAL_REVIEW"
                    and "SPA shell" in (validation.get("reason") or "")
                ):
                    spa_res = await render_spa_page(
                        str(response.url),
                        browser_session=browser_session,
                    )
                    if spa_res["ok"] and spa_res["html"]:
                        validation = validate_career_response(
                            candidate_url=previous_career_url,
                            status_code=spa_res["status_code"] or response.status_code,
                            final_url=spa_res["final_url"] or str(response.url),
                            html_text=spa_res["html"],
                            website_url=final_url,
                            homepage_html=homepage_html,
                            from_homepage_link=True,
                        )

                if validation["status"] == "CAREER_PAGE_FOUND":
                    return {
                        "id": company_id,
                        "status": "CAREER_PAGE_ACCESSIBLE",
                        "verification_status": "CAREER_PAGE_FOUND",
                        "career_url": validation["career_url"],
                        "ats_platform": validation["ats_platform"],
                        "preserve_existing_career_url": False,
                        "reason": validation["reason"],
                    }

                if response.status_code in (401, 403, 429):
                    return {
                        "id": company_id,
                        "status": "ACCESS_RESTRICTED",
                        "verification_status": (
                            "CAREER_PAGE_FOUND"
                            if previous_verification_status == "CAREER_PAGE_FOUND"
                            else "MANUAL_REVIEW"
                        ),
                        "career_url": previous_career_url,
                        "ats_platform": company_data.get("ats_platform"),
                        "preserve_existing_career_url": True,
                        "reason": f"HTTP {response.status_code} access restricted on career page",
                    }

                if validation["status"] == "MANUAL_REVIEW":
                    return {
                        "id": company_id,
                        "status": "MANUAL_REVIEW",
                        "verification_status": (
                            "CAREER_PAGE_FOUND"
                            if previous_verification_status == "CAREER_PAGE_FOUND"
                            else "MANUAL_REVIEW"
                        ),
                        "career_url": previous_career_url,
                        "ats_platform": validation["ats_platform"] or company_data.get("ats_platform"),
                        "preserve_existing_career_url": True,
                        "reason": validation["reason"],
                    }

                # Rejected (e.g., login page, soft 404, 404/410) -> clear and rediscover below.

            except httpx.HTTPError as error:
                if previous_verification_status == "CAREER_PAGE_FOUND":
                    return {
                        "id": company_id,
                        "status": "SCAN_FAILED",
                        "verification_status": "CAREER_PAGE_FOUND",
                        "career_url": previous_career_url,
                        "ats_platform": company_data.get("ats_platform"),
                        "preserve_existing_career_url": True,
                        "reason": f"Transient error revalidating verified URL: {type(error).__name__}",
                    }

        # Discover and validate career URL from homepage links, subdomains, and paths.
        career_result = await find_career_page(
            client,
            final_url,
            homepage_html=homepage_html,
            browser_session=browser_session,
        )

        verif_status = career_result["verification_status"]
        if verif_status == "CAREER_PAGE_FOUND":
            scan_status = "CAREER_PAGE_ACCESSIBLE"
        elif verif_status == "MANUAL_REVIEW":
            scan_status = "MANUAL_REVIEW"
        else:
            scan_status = "NO_CAREER_PAGE_FOUND"

        # Preserve an already-verified career URL if rediscovery comes up empty.
        has_verified_existing = bool(
            previous_career_url and previous_verification_status == "CAREER_PAGE_FOUND"
        )
        if not career_result.get("career_url") and has_verified_existing:
            return {
                "id": company_id,
                "status": "MANUAL_REVIEW",
                "verification_status": "CAREER_PAGE_FOUND",
                "career_url": previous_career_url,
                "ats_platform": company_data.get("ats_platform"),
                "preserve_existing_career_url": True,
                "reason": career_result.get("reason") or "Preserved existing verified career URL",
            }

        return {
            "id": company_id,
            "status": scan_status,
            "verification_status": verif_status,
            "career_url": career_result["career_url"],
            "ats_platform": career_result["ats_platform"],
            "preserve_existing_career_url": False,
            "reason": career_result.get("reason"),
        }


def apply_monitor_result(company: Company, result: dict, now: datetime) -> dict[str, int]:
    """Apply a scan result onto a Company row while preserving existing verified career URLs."""
    company.last_scanned_at = now
    scan_status = result["status"]
    if scan_status in {"ACCESS_RESTRICTED", "SCAN_FAILED", "WEBSITE_UNAVAILABLE"}:
        # Retry failed/restricted companies earlier than the normal 6-hour interval
        company.next_scan_at = now + timedelta(hours=2)
    else:
        company.next_scan_at = now + timedelta(hours=SCAN_INTERVAL_HOURS)
    company.last_scan_status = scan_status

    accessible = 0
    failed = 0
    career_pages = 0
    manual_review = 0

    if scan_status in {"WEBSITE_UNAVAILABLE", "SCAN_FAILED", "ACCESS_RESTRICTED"}:
        failed += 1
    elif scan_status != "NEEDS_RESEARCH":
        accessible += 1

    has_existing_verified = bool(
        company.career_url and company.verification_status == "CAREER_PAGE_FOUND"
    )

    if result.get("verification_status") == "CAREER_PAGE_FOUND" and result.get("career_url"):
        company.career_url = result["career_url"]
        if result.get("ats_platform"):
            company.ats_platform = result["ats_platform"]
        company.verification_status = "CAREER_PAGE_FOUND"
        career_pages += 1

    elif result.get("verification_status") == "MANUAL_REVIEW":
        manual_review += 1
        if not result.get("preserve_existing_career_url") and not has_existing_verified:
            if result.get("career_url"):
                company.career_url = result["career_url"]
            if result.get("ats_platform"):
                company.ats_platform = result["ats_platform"]
            company.verification_status = "MANUAL_REVIEW"

    elif result.get("status") == "NO_CAREER_PAGE_FOUND":
        if not result.get("preserve_existing_career_url") and not has_existing_verified:
            # Do not overwrite an existing non-null career_url with None; mark status for rescanning.
            if not company.career_url:
                company.ats_platform = None
            company.verification_status = "NO_CAREER_PAGE_FOUND"
            if company.monitoring_enabled is None:
                company.monitoring_enabled = True

    elif result.get("status") in {"WEBSITE_UNAVAILABLE", "NEEDS_RESEARCH", "SCAN_FAILED"}:
        if not result.get("preserve_existing_career_url") and not has_existing_verified:
            target_verif = result.get("verification_status")
            company.verification_status = target_verif if target_verif in {"WEBSITE_UNAVAILABLE", "NEEDS_RESEARCH"} else "WEBSITE_UNAVAILABLE"
            if company.monitoring_enabled is None:
                company.monitoring_enabled = True

    return {
        "accessible": accessible,
        "failed": failed,
        "career_pages": career_pages,
        "manual_review": manual_review,
    }


async def run_monitor():
    session = SessionLocal()
    now = datetime.now(timezone.utc)

    scan = ScanHistory(
        scan_type="COMPANY_MONITORING",
        status="RUNNING",
        records_discovered=0,
        records_saved=0,
        records_failed=0,
        started_at=now,
    )

    session.add(scan)
    session.commit()

    scan_id = scan.id

    try:
        companies = session.scalars(
            select(Company).where(
                Company.monitoring_enabled.is_(True),
                (Company.next_scan_at.is_(None))
                | (Company.next_scan_at <= now),
            )
        ).all()

        company_data = [
            {
                "id": company.id,
                "website": company.website,
                "career_url": company.career_url,
                "ats_platform": company.ats_platform,
                "verification_status": company.verification_status,
            }
            for company in companies
        ]

        semaphore = asyncio.Semaphore(CONCURRENCY)

        async with httpx.AsyncClient(
            headers={
                "User-Agent": "CareerRadar/1.0 (company monitoring)"
            },
            timeout=18,
        ) as client, SpaBrowserSession() as browser_session:
            tasks = [
                scan_company(client, semaphore, company, browser_session=browser_session)
                for company in company_data
            ]
            results = await asyncio.gather(*tasks)

        accessible = 0
        failed = 0
        career_pages = 0
        manual_review = 0

        for result in results:
            company = session.get(Company, result["id"])
            if not company:
                continue

            counts = apply_monitor_result(company, result, now)
            accessible += counts["accessible"]
            failed += counts["failed"]
            career_pages += counts["career_pages"]
            manual_review += counts["manual_review"]

        scan = session.get(ScanHistory, scan_id)

        scan.records_discovered = len(results)
        scan.records_saved = career_pages
        scan.records_failed = failed
        scan.status = (
            "COMPLETED_WITH_ERRORS"
            if failed
            else "SUCCESS"
        )
        scan.completed_at = datetime.now(timezone.utc)

        session.commit()

        print("\n========== COMPANY MONITOR ==========")
        print("Companies scanned:", len(results))
        print("Accessible websites:", accessible)
        print("Career pages found:", career_pages)
        print("Flagged for manual review:", manual_review)
        print("Failed websites:", failed)
        print("Next scan interval: 6 hours")
        print("=====================================")

    except Exception:
        session.rollback()

        scan = session.get(ScanHistory, scan_id)
        if scan:
            scan.status = "FAILED"
            scan.completed_at = datetime.now(timezone.utc)
            session.commit()

        raise

    finally:
        session.close()


if __name__ == "__main__":
    asyncio.run(run_monitor())
