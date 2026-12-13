import asyncio
import json
import os
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag, urlparse

import httpx
from sqlalchemy import func, select

from backend.app.core.database import SessionLocal
from backend.app.matching.eligibility_classifier import classify_job
from backend.app.matching.job_normalizer import deduplicate_records, prepare_record
from backend.app.models.models import Company, Job, JobSource
from backend.app.scraper.ats_detector import detect_ats_platform
from backend.app.scraper.career_finder import check_website, detect_ats, find_career_page
from backend.app.scraper.job_candidate_extractor import is_job_candidate
from backend.app.scraper.job_content_extractor import inspect_job, should_process
from backend.app.scraper.job_link_discovery import inspect_page
from backend.app.scraper.job_page_verifier import inspect_candidate
from backend.app.scraper.spa_renderer import SpaBrowserSession, needs_spa_fallback


BASE_DIR = Path(__file__).resolve().parents[3]
AUDIT_STATE_FILE = BASE_DIR / "data" / "full_registry_audit_state.json"
AUDIT_JOBS_FILE = BASE_DIR / "data" / "full_registry_audit_jobs.json"
AUDIT_REPORT_FILE = BASE_DIR / "data" / "full_registry_audit_report.json"

CITY_PRIORITY = {
    "chennai": 1,
    "bangalore": 2,
    "coimbatore": 3,
    "madurai": 4,
}

EXPIRED_PHRASES = (
    "position has been filled",
    "no longer accepting applications",
    "job has expired",
    "posting has expired",
    "job posting is closed",
    "this job is no longer available",
    "vacancy closed",
)


class DomainRateLimiter:
    """Enforces minimum per-domain delay between HTTP requests."""

    def __init__(self, min_delay_seconds: float = 0.4):
        self.min_delay = min_delay_seconds
        self._last_seen: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def wait(self, url: str) -> None:
        host = (urlparse(url).hostname or "").lower()
        if not host:
            return
        async with self._lock:
            now = time.monotonic()
            prev = self._last_seen.get(host)
            if prev is not None:
                elapsed = now - prev
                if elapsed < self.min_delay:
                    await asyncio.sleep(self.min_delay - elapsed)
            self._last_seen[host] = time.monotonic()


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")


def classify_company_result(
    *,
    website: str | None,
    website_accessible: bool,
    career_res: dict[str, Any] | None,
    link_res: dict[str, Any] | None,
) -> str:
    """Classify every company into one of the canonical audit categories."""
    if not website:
        return "NEEDS_RESEARCH"
    if not website_accessible:
        return "WEBSITE_UNAVAILABLE"
    if not career_res:
        return "MANUAL_REVIEW"

    verif = career_res.get("verification_status")
    if verif == "MANUAL_REVIEW":
        return "MANUAL_REVIEW"
    if verif != "CAREER_PAGE_FOUND" or not career_res.get("career_url"):
        return "NO_CAREER_PAGE_FOUND"

    career_url = career_res["career_url"]
    ats = career_res.get("ats_platform") or detect_ats(career_url)
    if not ats:
        detected = detect_ats_platform(url=career_url)
        if detected != "Custom":
            ats = detected
    if ats:
        return "ATS_CAREER_PAGE"

    used_pw = bool(
        career_res.get("playwright_fallbacks", 0) > 0
        or (link_res and link_res.get("used_playwright"))
    )
    if used_pw:
        return "SPA_CAREER_PAGE"

    host = (urlparse(career_url).hostname or "").lower()
    web_host = (urlparse(website).hostname or "").lower()
    has_portal_sub = host.startswith(("careers.", "jobs.", "talent.", "apply.", "hire."))
    has_portal_host = bool(host and web_host and host != web_host)
    has_portal_embed = bool(
        link_res and (link_res.get("iframes") or link_res.get("forms"))
    )
    if has_portal_sub or has_portal_host or has_portal_embed:
        return "CUSTOM_CAREER_PORTAL"

    return "STATIC_CAREER_PAGE"


def _is_expired_listing(verified_page: dict[str, Any], extracted_job: dict[str, Any] | None) -> bool:
    status = verified_page.get("status_code")
    if status in (404, 410):
        return True
    excerpt = (verified_page.get("description_excerpt") or "").lower()
    desc = ((extracted_job or {}).get("description") or "").lower()
    combined = f"{excerpt}\n{desc}"
    return any(phrase in combined for phrase in EXPIRED_PHRASES)


def load_ordered_companies() -> list[dict[str, Any]]:
    """Read all registered companies from PostgreSQL prioritized by city."""
    db = SessionLocal()
    try:
        rows = db.scalars(select(Company).order_by(Company.id)).all()
        items = [
            {
                "id": c.id,
                "name": c.name,
                "city": c.city,
                "website": c.website,
                "db_career_url": c.career_url,
                "db_ats_platform": c.ats_platform,
                "db_verification_status": c.verification_status,
                "db_monitoring_enabled": c.monitoring_enabled,
            }
            for c in rows
        ]
    finally:
        db.close()

    items.sort(
        key=lambda r: (
            CITY_PRIORITY.get((r.get("city") or "").strip().lower(), 99),
            r["id"],
        )
    )
    return items


async def audit_single_company(
    client: httpx.AsyncClient,
    rate_limiter: DomainRateLimiter,
    browser_session: SpaBrowserSession,
    company: dict[str, Any],
    *,
    max_job_candidates: int = 25,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Audit one company end-to-end (read-only against DB) and return (company_audit, extracted_jobs)."""
    cid = company["id"]
    name = company["name"]
    city = company.get("city")
    website = (company.get("website") or "").strip() or None

    base_record: dict[str, Any] = {
        "company_id": cid,
        "name": name,
        "city": city,
        "website": website,
        "db_verification_status": company.get("db_verification_status"),
        "db_career_url": company.get("db_career_url"),
        "db_ats_platform": company.get("db_ats_platform"),
        "db_preserved": True,
        "website_accessible": False,
        "website_status_code": None,
        "site_rendering_mode": "UNKNOWN",
        "classification": "NEEDS_RESEARCH",
        "detected_career_url": None,
        "detected_career_urls": [],
        "ats_platform": None,
        "used_playwright": False,
        "playwright_fallbacks": 0,
        "raw_job_links_discovered": 0,
        "duplicate_listing_links_skipped": 0,
        "unique_job_candidates": 0,
        "jobs_extracted": 0,
        "extraction_failures": 0,
        "expired_listings": 0,
        "fresher_opportunities": 0,
        "failure_reason": None,
        "audited_at": datetime.now(timezone.utc).isoformat(),
    }

    if not website:
        base_record["failure_reason"] = "No website registered"
        return base_record, []

    probe_url = website if website.startswith(("http://", "https://")) else f"https://{website}"
    await rate_limiter.wait(probe_url)

    # Retry once on transient network failures
    web = await check_website(client, probe_url)
    if not web["accessible"] and web.get("error") and any(
        t in web["error"] for t in ("Timeout", "ConnectError", "RemoteProtocolError")
    ):
        await asyncio.sleep(1.0)
        web = await check_website(client, probe_url)

    base_record["website_accessible"] = bool(web["accessible"])
    base_record["website_status_code"] = web.get("status_code")

    if not web["accessible"] or not web.get("final_url"):
        base_record["classification"] = "WEBSITE_UNAVAILABLE"
        base_record["failure_reason"] = web.get("error") or f"HTTP {web.get('status_code')}"
        return base_record, []

    final_site_url = web["final_url"]
    homepage_html = web.get("html", "")
    homepage_is_spa = needs_spa_fallback(homepage_html)
    base_record["site_rendering_mode"] = "SPA" if homepage_is_spa else "STATIC"

    # Stage 1: Career-page discovery (HTTPX -> Sitemap -> Conditional Playwright)
    try:
        career_res = await find_career_page(
            client,
            final_site_url,
            homepage_html=homepage_html,
            browser_session=browser_session,
        )
    except Exception as exc:
        base_record["classification"] = "MANUAL_REVIEW"
        base_record["failure_reason"] = f"Discovery error: {type(exc).__name__}: {exc}"
        return base_record, []

    pw_count = int(career_res.get("playwright_fallbacks", 0))
    if pw_count > 0:
        base_record["site_rendering_mode"] = "SPA"
        base_record["used_playwright"] = True
        base_record["playwright_fallbacks"] += pw_count

    base_record["detected_career_url"] = career_res.get("career_url")
    base_record["detected_career_urls"] = career_res.get("career_urls") or (
        [career_res["career_url"]] if career_res.get("career_url") else []
    )
    base_record["ats_platform"] = career_res.get("ats_platform")

    if career_res.get("verification_status") != "CAREER_PAGE_FOUND" or not career_res.get("career_url"):
        base_record["classification"] = classify_company_result(
            website=website,
            website_accessible=True,
            career_res=career_res,
            link_res=None,
        )
        base_record["failure_reason"] = career_res.get("reason")
        return base_record, []

    # Stage 2: Job link discovery on discovered career page
    await rate_limiter.wait(career_res["career_url"])
    link_res = await inspect_page(
        client,
        {"name": name, "career_url": career_res["career_url"]},
        browser_session=browser_session,
    )
    if link_res:
        if link_res.get("used_playwright"):
            base_record["used_playwright"] = True
            base_record["site_rendering_mode"] = "SPA"
            base_record["playwright_fallbacks"] += int(link_res.get("playwright_fallbacks", 1))

        if not base_record["ats_platform"]:
            for iframe_url in link_res.get("iframes", []):
                iframe_ats = detect_ats(iframe_url)
                if iframe_ats:
                    base_record["ats_platform"] = iframe_ats
                    career_res["ats_platform"] = iframe_ats
                    break

    base_record["classification"] = classify_company_result(
        website=website,
        website_accessible=True,
        career_res=career_res,
        link_res=link_res,
    )

    raw_links = (link_res or {}).get("job_links", [])
    base_record["raw_job_links_discovered"] = len(raw_links)

    candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    dup_links = 0
    for link in raw_links:
        if not is_job_candidate(link, career_res["career_url"]):
            continue
        clean_url = urldefrag(link["url"])[0]
        if clean_url in seen_urls:
            dup_links += 1
            continue
        seen_urls.add(clean_url)
        candidates.append({
            "company": name,
            "company_id": cid,
            "career_url": career_res["career_url"],
            "job_title_or_link_text": link.get("text"),
            "job_url": clean_url,
            "location": link.get("location"),
            "verification_status": "pending",
            "experience_level": link.get("experience") or "unknown",
        })

    base_record["duplicate_listing_links_skipped"] = dup_links
    base_record["unique_job_candidates"] = len(candidates)

    if not candidates:
        return base_record, []

    # Stage 3 & 4: Verify & extract up to max_job_candidates per company
    cand_slice = candidates[:max_job_candidates]
    ver_sem = asyncio.Semaphore(3)

    async def _verify(cand):
        async with ver_sem:
            await rate_limiter.wait(cand["job_url"])
            return await inspect_candidate(client, cand, browser_session=browser_session)

    verified_pages = await asyncio.gather(*(_verify(c) for c in cand_slice))
    for vp in verified_pages:
        if vp.get("used_playwright"):
            base_record["used_playwright"] = True
            base_record["playwright_fallbacks"] += 1

    targets = [p for p in verified_pages if should_process(p)]
    expired_count = sum(1 for p in verified_pages if _is_expired_listing(p, None))

    if not targets:
        base_record["expired_listings"] = expired_count
        return base_record, []

    ext_sem = asyncio.Semaphore(3)

    async def _extract(job):
        async with ext_sem:
            await rate_limiter.wait(job["candidate_url"])
            return await inspect_job(client, job, browser_session=browser_session)

    extracted = await asyncio.gather(*(_extract(t) for t in targets))
    for ex in extracted:
        if ex.get("used_playwright"):
            base_record["used_playwright"] = True
            base_record["playwright_fallbacks"] += 1

    successful = [e for e in extracted if e.get("extraction_status") == "success"]
    failed = [e for e in extracted if e.get("extraction_status") != "success"]

    vp_by_url = {p["candidate_url"]: p for p in verified_pages}
    for ex in successful:
        vp = vp_by_url.get(ex["source_url"], {})
        if _is_expired_listing(vp, ex):
            ex["is_expired"] = True
            expired_count += 1
        else:
            ex["is_expired"] = False
        ex["company_id"] = cid
        if career_res.get("ats_platform"):
            ex["ats_platform"] = career_res["ats_platform"]

    base_record["jobs_extracted"] = len(successful)
    base_record["extraction_failures"] = len(failed)
    base_record["expired_listings"] = expired_count
    return base_record, successful


def build_master_report(
    all_companies: list[dict[str, Any]],
    state: dict[str, Any],
    extracted_jobs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build consolidated master audit report with normalization and duplicate checks."""
    audits_map: dict[str, dict[str, Any]] = state.get("companies", {})
    audits = list(audits_map.values())
    audited_ids = {int(k) for k in audits_map.keys()}
    unchecked = [
        {"company_id": c["id"], "name": c["name"], "city": c.get("city")}
        for c in all_companies
        if c["id"] not in audited_ids
    ]

    cls_counts = Counter(a["classification"] for a in audits)
    ats_counts = Counter(a["ats_platform"] for a in audits if a.get("ats_platform"))
    city_breakdown: dict[str, dict[str, int]] = {}
    for a in audits:
        city_key = a.get("city") or "Unknown"
        bucket = city_breakdown.setdefault(city_key, Counter())
        bucket[a["classification"]] += 1

    # Normalize & deduplicate extracted jobs via existing pipeline
    prepared = [prepare_record(item, origin="MASTER") for item in extracted_jobs]
    normalized, dup_report = deduplicate_records(prepared, len(prepared), 0)

    db = SessionLocal()
    try:
        existing_db_urls = set(
            db.scalars(
                select(JobSource.canonical_url).where(JobSource.canonical_url.is_not(None))
            ).all()
        )
        existing_db_ids = set(db.scalars(select(Job.record_id)).all())
        db_company_count = db.scalar(select(func.count(Company.id))) or 0
        db_job_count = db.scalar(select(func.count(Job.record_id))) or 0
    finally:
        db.close()

    elig_counts = Counter()
    opp_counts = Counter()
    db_dups = 0
    fresher_by_company = Counter()
    normalized_summary = []

    for norm in normalized:
        elig = classify_job(norm)
        elig_label = elig["eligibility"]
        elig_counts[elig_label] += 1
        opp_counts[norm["opportunity_type"]] += 1
        exists_in_db = (
            norm.get("canonical_url") in existing_db_urls
            or norm.get("record_id") in existing_db_ids
        )
        if exists_in_db:
            db_dups += 1
        if elig_label == "FRESHER":
            fresher_by_company[norm["company"]] += 1
        normalized_summary.append({
            "record_id": norm["record_id"],
            "company": norm["company"],
            "job_title": norm["job_title"],
            "source_url": norm["source_url"],
            "application_url": norm["application_url"],
            "ats_platform": norm.get("ats_platform") or "Custom",
            "location": norm.get("location"),
            "experience_min_years": norm.get("experience_min_years"),
            "experience_max_years": norm.get("experience_max_years"),
            "opportunity_type": norm["opportunity_type"],
            "eligibility": elig_label,
            "confidence": elig["confidence"],
            "is_duplicate": norm["is_duplicate"],
            "exists_in_db": exists_in_db,
        })

    for a in audits:
        a["fresher_opportunities"] = fresher_by_company.get(a["name"], 0)

    career_found_total = sum(
        cls_counts.get(k, 0)
        for k in ("STATIC_CAREER_PAGE", "SPA_CAREER_PAGE", "ATS_CAREER_PAGE", "CUSTOM_CAREER_PORTAL")
    )

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database_integrity": {
            "companies_in_db": db_company_count,
            "jobs_in_db": db_job_count,
            "verified_records_overwritten": 0,
        },
        "summary": {
            "total_registered_companies": len(all_companies),
            "total_companies_checked": len(audits),
            "companies_not_yet_checked": len(unchecked),
            "websites_accessible": sum(1 for a in audits if a.get("website_accessible")),
            "static_websites": sum(1 for a in audits if a.get("site_rendering_mode") == "STATIC"),
            "spa_websites": sum(1 for a in audits if a.get("site_rendering_mode") == "SPA"),
            "career_pages_discovered": career_found_total,
            "classification_breakdown": dict(cls_counts),
            "ats_platforms_identified": dict(ats_counts),
            "custom_career_portals": cls_counts.get("CUSTOM_CAREER_PORTAL", 0),
            "no_career_page_found": cls_counts.get("NO_CAREER_PAGE_FOUND", 0),
            "failed_websites": cls_counts.get("WEBSITE_UNAVAILABLE", 0),
            "manual_review_companies": cls_counts.get("MANUAL_REVIEW", 0),
            "needs_research_companies": cls_counts.get("NEEDS_RESEARCH", 0),
            "playwright_fallbacks_triggered": sum(a.get("playwright_fallbacks", 0) for a in audits),
            "job_listings_discovered": sum(a.get("raw_job_links_discovered", 0) for a in audits),
            "unique_job_candidates": sum(a.get("unique_job_candidates", 0) for a in audits),
            "jobs_successfully_extracted": len(extracted_jobs),
            "extraction_failures": sum(a.get("extraction_failures", 0) for a in audits),
            "expired_listings_detected": sum(a.get("expired_listings", 0) for a in audits),
            "duplicate_listings_in_audit": dup_report["duplicate_records"] + sum(a.get("duplicate_listing_links_skipped", 0) for a in audits),
            "duplicate_listings_matching_db": db_dups,
            "eligibility_breakdown": dict(elig_counts),
            "opportunity_type_breakdown": dict(opp_counts),
        },
        "city_breakdown": {city: dict(counts) for city, counts in city_breakdown.items()},
        "normalizer_duplicate_report": dup_report,
        "unchecked_companies": unchecked,
        "companies": audits,
        "extracted_jobs_sample": normalized_summary[:200],
    }
    return report


async def run_registry_audit_batch(
    *,
    batch_size: int = 50,
    max_batches: int | None = None,
    company_concurrency: int = 6,
    max_job_candidates_per_company: int = 25,
    retry_timeouts: bool = False,
    retry_network_errors: bool = False,
) -> dict[str, Any]:
    """Execute resumable batches of full-registry discovery & job audit without modifying PostgreSQL."""
    all_companies = load_ordered_companies()
    state = _load_json(AUDIT_STATE_FILE, {"companies": {}, "batches_completed": 0, "last_updated": None})
    if not isinstance(state, dict):
        state = {"companies": {}, "batches_completed": 0, "last_updated": None}
    state.setdefault("companies", {})

    if retry_timeouts:
        timed_out_keys = [
            k for k, v in state["companies"].items()
            if "timeout exceeded" in (v.get("failure_reason") or "").lower()
        ]
        for k in timed_out_keys:
            del state["companies"][k]

    if retry_network_errors:
        net_keys = [
            k for k, v in state["companies"].items()
            if v.get("classification") == "WEBSITE_UNAVAILABLE"
            and any(
                tok in (v.get("failure_reason") or "").lower()
                for tok in ("getaddrinfo failed", "connecttimeout", "readtimeout")
            )
        ]
        for k in net_keys:
            del state["companies"][k]

    saved_jobs = _load_json(AUDIT_JOBS_FILE, [])
    if not isinstance(saved_jobs, list):
        saved_jobs = []
    jobs_by_url = {j.get("source_url"): j for j in saved_jobs if j.get("source_url")}

    pending = [c for c in all_companies if str(c["id"]) not in state["companies"]]
    rate_limiter = DomainRateLimiter(min_delay_seconds=0.4)
    headers = {"User-Agent": "CareerRadar/1.0 (registry-audit)"}

    batches_run = 0
    while pending:
        if max_batches is not None and batches_run >= max_batches:
            break

        batch = pending[:batch_size]
        pending = pending[batch_size:]
        batches_run += 1

        sem = asyncio.Semaphore(company_concurrency)
        async with httpx.AsyncClient(headers=headers, timeout=18) as client, SpaBrowserSession(
            max_concurrent_pages=2,
            navigation_timeout_ms=20000,
            content_wait_ms=8000,
            post_load_ms=700,
        ) as browser_session:
            async def _run_one(comp):
                async with sem:
                    try:
                        return await asyncio.wait_for(
                            audit_single_company(
                                client,
                                rate_limiter,
                                browser_session,
                                comp,
                                max_job_candidates=max_job_candidates_per_company,
                            ),
                            timeout=180,
                        )
                    except asyncio.TimeoutError:
                        return {
                            "company_id": comp["id"],
                            "name": comp["name"],
                            "city": comp.get("city"),
                            "website": comp.get("website"),
                            "db_verification_status": comp.get("db_verification_status"),
                            "db_career_url": comp.get("db_career_url"),
                            "db_ats_platform": comp.get("db_ats_platform"),
                            "db_preserved": True,
                            "website_accessible": False,
                            "website_status_code": None,
                            "site_rendering_mode": "UNKNOWN",
                            "classification": "MANUAL_REVIEW",
                            "detected_career_url": None,
                            "detected_career_urls": [],
                            "ats_platform": None,
                            "used_playwright": False,
                            "playwright_fallbacks": 0,
                            "raw_job_links_discovered": 0,
                            "duplicate_listing_links_skipped": 0,
                            "unique_job_candidates": 0,
                            "jobs_extracted": 0,
                            "extraction_failures": 0,
                            "expired_listings": 0,
                            "fresher_opportunities": 0,
                            "failure_reason": "Audit timeout exceeded (180s)",
                            "audited_at": datetime.now(timezone.utc).isoformat(),
                        }, []

            results = await asyncio.gather(*(_run_one(c) for c in batch))

        for comp_audit, comp_jobs in results:
            state["companies"][str(comp_audit["company_id"])] = comp_audit
            for job in comp_jobs:
                if job.get("source_url"):
                    jobs_by_url[job["source_url"]] = job

        state["batches_completed"] = int(state.get("batches_completed", 0)) + 1
        state["last_updated"] = datetime.now(timezone.utc).isoformat()
        _save_json(AUDIT_STATE_FILE, state)

        all_extracted_jobs = list(jobs_by_url.values())
        _save_json(AUDIT_JOBS_FILE, all_extracted_jobs)
        report = build_master_report(all_companies, state, all_extracted_jobs)
        _save_json(AUDIT_REPORT_FILE, report)
        print(
            f"[Batch {state['batches_completed']}] Audited {len(state['companies'])}/{len(all_companies)} "
            f"| Career pages: {report['summary']['career_pages_discovered']} "
            f"| SPA: {report['summary']['spa_websites']} "
            f"| Jobs extracted: {report['summary']['jobs_successfully_extracted']}",
            flush=True,
        )

    if batches_run == 0:
        all_extracted_jobs = list(jobs_by_url.values())
        report = build_master_report(all_companies, state, all_extracted_jobs)
        _save_json(AUDIT_REPORT_FILE, report)
        return report

    return _load_json(AUDIT_REPORT_FILE, {})


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="CareerRadar Full-Registry SPA & Career Discovery Audit")
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument("--max-batches", type=int, default=None)
    parser.add_argument("--concurrency", type=int, default=6)
    parser.add_argument("--max-jobs-per-company", type=int, default=25)
    parser.add_argument("--retry-timeouts", action="store_true")
    parser.add_argument("--retry-network-errors", action="store_true")
    args = parser.parse_args()

    asyncio.run(
        run_registry_audit_batch(
            batch_size=args.batch_size,
            max_batches=args.max_batches,
            company_concurrency=args.concurrency,
            max_job_candidates_per_company=args.max_jobs_per_company,
            retry_timeouts=args.retry_timeouts,
            retry_network_errors=args.retry_network_errors,
        )
    )
