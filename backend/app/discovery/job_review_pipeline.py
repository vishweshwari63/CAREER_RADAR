import asyncio
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, select

from backend.app.core.database import SessionLocal
from backend.app.matching.eligibility_classifier import classify_job
from backend.app.matching.job_normalizer import (
    deduplicate_records,
    normalize_text,
    normalize_url,
    prepare_record,
)
from backend.app.models.models import Company, Job, JobSource
from backend.app.scraper.job_content_extractor import (
    extract_experience_range,
    extract_graduation_years,
    extract_qualifications,
)
from backend.app.scraper.spa_renderer import (
    SpaBrowserSession,
    extract_visible_text,
    needs_spa_fallback,
)


BASE_DIR = Path(__file__).resolve().parents[3]
AUDIT_JOBS_FILE = BASE_DIR / "data" / "full_registry_audit_jobs.json"
AUDIT_REPORT_FILE = BASE_DIR / "data" / "full_registry_audit_report.json"
JOB_REVIEW_REPORT_FILE = BASE_DIR / "data" / "job_review_report.json"
FRESHER_OPPORTUNITIES_FILE = BASE_DIR / "data" / "fresher_opportunities.json"
IMPORT_PREVIEW_FILE = BASE_DIR / "data" / "import_preview.json"

GENERIC_TITLES = {
    "open positions",
    "join us",
    "apply for job",
    "apply now",
    "apply",
    "careers",
    "career",
    "job description",
    "job details",
    "make your next move.",
    "make your next move",
    "consulting opportunities",
    "talent identification",
    "working at microchip",
    "shaping careers for the long run",
    "career opportunities",
}

TRAINING_INSTITUTE_RE = re.compile(
    r"\b(?:besant\s+technologies|s-?logix|top\s+tech\s+developers|techng|"
    r"hitasoft|credo\s+systemz|fita\s+academy|360digitmg|aimore|datamites|"
    r"greens\s+technologies|boston\s+institute|algoacademy)\b",
    re.I,
)

GRADUATE_TRAINEE_RE = re.compile(
    r"\b(?:graduate\s+engineer(?:ing)?\s+trainee|graduate\s+trainee|"
    r"get\b|software\s+trainee|associate\s+software\s+engineer\s+trainee|"
    r"management\s+trainee|trainee\b)\b",
    re.I,
)

INTERN_TITLE_RE = re.compile(r"\b(?:intern|internship|internships)\b", re.I)

FRESHER_SIGNAL_RE = re.compile(
    r"\b(?:fresher|freshers|entry[- ]level|0\s*(?:-|to|–|—)\s*[01]\s*(?:years?|yrs?))\b",
    re.I,
)

EXPIRED_LINK_PHRASES = (
    "position has been filled",
    "no longer accepting applications",
    "job has expired",
    "posting has expired",
    "job posting is closed",
    "this job is no longer available",
    "this job is closed",
    "vacancy closed",
    "sorry, we couldn't find that job",
    "job not found",
    "page not found",
    "404 not found",
)

ATS_OR_FORM_HOSTS = (
    "greenhouse.io",
    "lever.co",
    "myworkdayjobs.com",
    "myworkdaysite.com",
    "zohorecruit.com",
    "zohorecruit.in",
    "darwinbox.in",
    "darwinbox.com",
    "keka.com",
    "smartrecruiters.com",
    "ashbyhq.com",
    "workable.com",
    "successfactors.com",
    "successfactors.eu",
    "bamboohr.com",
    "icims.com",
    "freshteam.com",
    "forms.gle",
    "docs.google.com",
    "clickup.com",
)

UNRELATED_PATH_TOKENS = (
    "/blog",
    "/news",
    "/article",
    "/services",
    "/products",
    "/about-us",
    "/privacy",
    "/terms",
    "/contact",
    "/login",
    "/signin",
    "/sign-in",
)

PRIORITY_LOCATIONS = [
    "siruseri",
    "sholinganallur",
    "chennai",
    "bengaluru",
    "bangalore",
    "coimbatore",
    "madurai",
]


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")


def _location_priority_rank(city: str | None, location: str | None, address: str | None = None) -> tuple[int, str]:
    blob = f"{location or ''} {city or ''} {address or ''}".lower()
    for idx, term in enumerate(PRIORITY_LOCATIONS):
        if term in blob:
            return idx, term
    return len(PRIORITY_LOCATIONS), (city or location or "other").lower()


def _get_root_domain(url: str | None) -> str:
    if not url:
        return ""
    host = (urlparse(url).hostname or "").lower().strip(".")
    if host.startswith("www."):
        host = host[4:]
    parts = host.split(".")
    if len(parts) >= 3 and parts[-1] in {"in", "uk", "au", "sg"} and parts[-2] in {"co", "com", "org", "net"}:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host


def _is_allowed_redirect(orig_url: str, final_url: str) -> bool:
    orig_root = _get_root_domain(orig_url)
    final_root = _get_root_domain(final_url)
    if orig_root and final_root and orig_root == final_root:
        return True
    final_host = (urlparse(final_url).hostname or "").lower()
    return any(final_host == h or final_host.endswith("." + h) for h in ATS_OR_FORM_HOSTS)


def evaluate_application_response(
    orig_url: str,
    status_code: int | None,
    final_url: str | None,
    html_text: str,
    job_title: str = "",
    *,
    used_playwright: bool = False,
) -> dict[str, Any]:
    """Validate whether a fetched application URL actually leads to an active job/application page."""
    if status_code is None:
        return {
            "status": "INVALID",
            "active": False,
            "http_status": None,
            "final_url": final_url,
            "used_playwright": used_playwright,
            "reason": "Request failed or timed out",
        }

    if status_code in (404, 410):
        return {
            "status": "EXPIRED_OR_CLOSED",
            "active": False,
            "http_status": status_code,
            "final_url": final_url,
            "used_playwright": used_playwright,
            "reason": f"HTTP {status_code} listing not found / expired",
        }

    if status_code in (401, 403, 429):
        return {
            "status": "WAF_OR_AUTH_BLOCKED",
            "active": False,
            "http_status": status_code,
            "final_url": final_url,
            "used_playwright": used_playwright,
            "reason": f"HTTP {status_code} access blocked or authentication required",
        }

    if status_code >= 400:
        return {
            "status": "INVALID",
            "active": False,
            "http_status": status_code,
            "final_url": final_url,
            "used_playwright": used_playwright,
            "reason": f"HTTP {status_code} error",
        }

    resolved = final_url or orig_url
    if not _is_allowed_redirect(orig_url, resolved):
        return {
            "status": "UNRELATED_REDIRECT",
            "active": False,
            "http_status": status_code,
            "final_url": resolved,
            "used_playwright": used_playwright,
            "reason": f"Redirected to unrelated external domain ({_get_root_domain(resolved)})",
        }

    parsed_orig = urlparse(orig_url)
    parsed_res = urlparse(resolved)
    res_path = (parsed_res.path or "/").lower()
    orig_path = (parsed_orig.path or "/").lower()

    if any(tok in res_path for tok in ("/login", "/signin", "/sign-in")):
        return {
            "status": "LOGIN_REQUIRED",
            "active": False,
            "http_status": status_code,
            "final_url": resolved,
            "used_playwright": used_playwright,
            "reason": "Redirected to login/authentication page",
        }

    if orig_path not in ("", "/") and res_path in ("", "/") and not parsed_res.query:
        return {
            "status": "UNRELATED_REDIRECT",
            "active": False,
            "http_status": status_code,
            "final_url": resolved,
            "used_playwright": used_playwright,
            "reason": "Redirected back to root homepage",
        }

    if any(tok in res_path for tok in UNRELATED_PATH_TOKENS) and not any(
        k in res_path for k in ("career", "job", "hiring", "intern", "apply")
    ):
        return {
            "status": "UNRELATED_REDIRECT",
            "active": False,
            "http_status": status_code,
            "final_url": resolved,
            "used_playwright": used_playwright,
            "reason": f"Redirected to non-job path ({res_path})",
        }

    visible = extract_visible_text(html_text)
    lower = visible.lower()

    if any(phrase in lower for phrase in EXPIRED_LINK_PHRASES):
        return {
            "status": "EXPIRED_OR_CLOSED",
            "active": False,
            "http_status": status_code,
            "final_url": resolved,
            "used_playwright": used_playwright,
            "reason": "Page contains expired or closed job indicators",
        }

    if len(visible) < 60:
        return {
            "status": "LOW_CONFIDENCE_PAGE",
            "active": False,
            "http_status": status_code,
            "final_url": resolved,
            "used_playwright": used_playwright,
            "reason": "Insufficient visible job/application content",
        }

    title_tokens = [
        t for t in re.findall(r"[a-z0-9]{3,}", (job_title or "").lower())
        if t not in {"and", "for", "with", "the", "job", "apply", "chennai", "level"}
    ]
    has_title_overlap = any(t in lower for t in title_tokens) if title_tokens else False
    has_job_signals = any(
        k in lower
        for k in (
            "apply",
            "resume",
            "cv",
            "responsibilities",
            "qualifications",
            "requirements",
            "experience",
            "job description",
            "role overview",
            "submit application",
            "skills",
            "opening",
            "intern",
            "trainee",
        )
    )
    has_form = "<form" in (html_text or "").lower() or "<input" in (html_text or "").lower()

    if has_title_overlap or (has_job_signals and (has_form or len(visible) >= 200)):
        return {
            "status": "VALID_ACTIVE",
            "active": True,
            "http_status": status_code,
            "final_url": resolved,
            "used_playwright": used_playwright,
            "reason": "Active job description or application page verified",
        }

    return {
        "status": "LOW_CONFIDENCE_PAGE",
        "active": False,
        "http_status": status_code,
        "final_url": resolved,
        "used_playwright": used_playwright,
        "reason": "Page opened HTTP 200 but lacked clear job/application confirmation",
    }


async def validate_application_urls(
    jobs: list[dict[str, Any]],
    *,
    concurrency: int = 5,
) -> dict[str, dict[str, Any]]:
    """Validate unique application URLs concurrently with conditional Playwright fallback."""
    url_to_title: dict[str, str] = {}
    for j in jobs:
        app_url = (j.get("application_url") or j.get("source_url") or "").strip()
        if app_url and app_url not in url_to_title:
            url_to_title[app_url] = j.get("job_title") or ""

    results: dict[str, dict[str, Any]] = {}
    http_targets: list[str] = []

    for url in url_to_title:
        lower = url.lower()
        if lower.startswith("mailto:"):
            results[url] = {
                "status": "VALID_EMAIL",
                "active": True,
                "http_status": None,
                "final_url": url,
                "used_playwright": False,
                "reason": "Direct email application link",
            }
        elif not lower.startswith(("http://", "https://")):
            results[url] = {
                "status": "INVALID",
                "active": False,
                "http_status": None,
                "final_url": None,
                "used_playwright": False,
                "reason": "Unsupported or missing URL scheme",
            }
        else:
            http_targets.append(url)

    sem = asyncio.Semaphore(concurrency)
    headers = {"User-Agent": "CareerRadar/1.0 (application-link-validator)"}
    domain_last_req: dict[str, float] = {}
    domain_lock = asyncio.Lock()

    async with httpx.AsyncClient(headers=headers, timeout=18) as client, SpaBrowserSession(
        max_concurrent_pages=2,
        navigation_timeout_ms=20000,
        content_wait_ms=8000,
        post_load_ms=600,
    ) as browser_session:
        async def _check_one(url: str):
            async with sem:
                title = url_to_title.get(url, "")
                host = (urlparse(url).hostname or "").lower()
                if host:
                    import time
                    async with domain_lock:
                        now = time.monotonic()
                        prev = domain_last_req.get(host)
                        if prev is not None and now - prev < 0.25:
                            await asyncio.sleep(0.25 - (now - prev))
                        domain_last_req[host] = time.monotonic()

                last_exc: Exception | None = None
                resp = None
                for attempt in range(2):
                    try:
                        resp = await client.get(url, follow_redirects=True, timeout=18)
                        last_exc = None
                        break
                    except httpx.HTTPError as exc:
                        last_exc = exc
                        if attempt == 0:
                            await asyncio.sleep(1.0)

                if resp is None:
                    results[url] = {
                        "status": "INVALID",
                        "active": False,
                        "http_status": None,
                        "final_url": None,
                        "used_playwright": False,
                        "reason": f"{type(last_exc).__name__}: {last_exc}" if last_exc else "Request failed",
                    }
                    return

                ctype = (resp.headers.get("content-type") or "").lower()
                if "pdf" in ctype or url.lower().endswith(".pdf"):
                    results[url] = {
                        "status": "VALID_ACTIVE" if resp.status_code < 400 else "INVALID",
                        "active": resp.status_code < 400,
                        "http_status": resp.status_code,
                        "final_url": str(resp.url),
                        "used_playwright": False,
                        "reason": "PDF job document accessible" if resp.status_code < 400 else f"HTTP {resp.status_code}",
                    }
                    return

                html_text = resp.text or ""
                final_url = str(resp.url)
                status_code = resp.status_code
                used_pw = False

                if status_code < 400 and needs_spa_fallback(html_text):
                    spa_res = await browser_session.render_page(final_url)
                    if spa_res["ok"] and spa_res["html"]:
                        html_text = spa_res["html"]
                        final_url = spa_res["final_url"] or final_url
                        status_code = spa_res["status_code"] or status_code
                        used_pw = True

                results[url] = evaluate_application_response(
                    url,
                    status_code,
                    final_url,
                    html_text,
                    title,
                    used_playwright=used_pw,
                )

        await asyncio.gather(*(_check_one(u) for u in http_targets))

    return results


def load_existing_db_index() -> dict[str, Any]:
    """Load existing PostgreSQL jobs, sources, and companies read-only for deduplication."""
    db = SessionLocal()
    try:
        companies = db.scalars(select(Company)).all()
        comp_by_id = {c.id: c for c in companies}
        comp_by_norm_name = {normalize_text(c.name): c for c in companies}

        db_jobs = db.scalars(select(Job).order_by(Job.record_id)).all()
        sources = db.scalars(select(JobSource)).all()

        sources_by_job: dict[str, list[JobSource]] = {}
        by_canonical_url: dict[str, Job] = {}
        by_company_norm_title: dict[tuple[int, str], list[Job]] = {}

        job_by_id = {j.record_id: j for j in db_jobs}

        for src in sources:
            sources_by_job.setdefault(src.job_id, []).append(src)
            job = job_by_id.get(src.job_id)
            if not job:
                continue
            for raw_u in (src.canonical_url, normalize_url(src.source_url)):
                if raw_u:
                    by_canonical_url[raw_u] = job

        for j in db_jobs:
            nt = normalize_text(j.normalized_title or j.job_title)
            if nt:
                by_company_norm_title.setdefault((j.company_id, nt), []).append(j)

        return {
            "comp_by_id": comp_by_id,
            "comp_by_norm_name": comp_by_norm_name,
            "job_by_id": job_by_id,
            "sources_by_job": sources_by_job,
            "by_canonical_url": by_canonical_url,
            "by_company_norm_title": by_company_norm_title,
            "total_db_jobs": len(db_jobs),
            "total_db_companies": len(companies),
        }
    finally:
        db.close()


def match_against_db(norm_job: dict[str, Any], db_index: dict[str, Any]) -> tuple[Job | None, str | None]:
    """Match a normalized job against existing DB jobs by stable ID, canonical URLs, or company+title."""
    rec_id = norm_job.get("record_id")
    if rec_id and rec_id in db_index["job_by_id"]:
        return db_index["job_by_id"][rec_id], "record_id"

    for u in (
        norm_job.get("canonical_url"),
        norm_job.get("canonical_application_url"),
        normalize_url(norm_job.get("source_url")),
        normalize_url(norm_job.get("application_url")),
    ):
        if u and u in db_index["by_canonical_url"]:
            return db_index["by_canonical_url"][u], "canonical_url"

    # Also match /apply/ variant back to base job URL (e.g. Syncfusion /careers/role/apply/ -> /careers/role/)
    for u in (norm_job.get("canonical_url"), norm_job.get("canonical_application_url")):
        if u and u.endswith("/apply"):
            base_u = u[:-6]
            if base_u in db_index["by_canonical_url"]:
                return db_index["by_canonical_url"][base_u], "canonical_base_url"

    comp = db_index["comp_by_id"].get(norm_job.get("company_id")) or db_index["comp_by_norm_name"].get(
        normalize_text(norm_job.get("company"))
    )
    nt = normalize_text(norm_job.get("normalized_title") or norm_job.get("job_title"))
    if comp and nt:
        matches = db_index["by_company_norm_title"].get((comp.id, nt), [])
        if matches:
            return matches[0], "company_and_normalized_title"

    return None, None


def classify_review_category(
    norm_job: dict[str, Any],
    elig_res: dict[str, Any],
    link_val: dict[str, Any],
    db_match: Job | None,
) -> tuple[str, list[str]]:
    """Classify a normalized job into one of the 8 canonical review buckets."""
    reasons: list[str] = []
    title = (norm_job.get("job_title") or "").strip()
    title_lower = normalize_text(title)
    company = (norm_job.get("company") or "").strip()
    opp_type = (norm_job.get("opportunity_type") or "UNKNOWN").upper()
    elig = (elig_res.get("eligibility") or "UNKNOWN").upper()
    min_yrs = elig_res.get("experience_min_years")
    max_yrs = elig_res.get("experience_max_years")

    if norm_job.get("is_duplicate") or db_match is not None:
        reasons.append("Duplicate of in-audit or existing database job")
        return "DUPLICATE", reasons

    if norm_job.get("is_expired") or link_val.get("status") == "EXPIRED_OR_CLOSED":
        reasons.append(link_val.get("reason") or "Job listing expired or closed")
        return "EXPIRED_OR_CLOSED", reasons

    if not link_val.get("active"):
        reasons.append(f"Application link issue: {link_val.get('status')} ({link_val.get('reason')})")
        return "REVIEW_REQUIRED", reasons

    if TRAINING_INSTITUTE_RE.search(company):
        reasons.append("Company flagged as training institute / coaching center")
        return "REVIEW_REQUIRED", reasons

    if title_lower in GENERIC_TITLES or "GENERIC_TITLE" in (norm_job.get("quality_issues") or []):
        reasons.append(f"Generic or non-specific job title ({title})")
        return "REVIEW_REQUIRED", reasons

    if opp_type in ("UNKNOWN", "TRAINING_PROGRAM"):
        reasons.append(f"Opportunity type is {opp_type}")
        return "REVIEW_REQUIRED", reasons

    if min_yrs is not None and min_yrs >= 15 and INTERN_TITLE_RE.search(title):
        reasons.append(f"Suspicious extracted experience ({min_yrs} yrs) on internship title")
        return "REVIEW_REQUIRED", reasons

    if GRADUATE_TRAINEE_RE.search(title):
        if min_yrs is not None and min_yrs >= 2:
            reasons.append(f"Trainee title but requires {min_yrs}+ years experience")
            return "EXPERIENCED", reasons
        reasons.append("Graduate / Engineering / Software Trainee role")
        return "GRADUATE_ENGINEERING_TRAINEE", reasons

    if opp_type == "INTERNSHIP" or INTERN_TITLE_RE.search(title):
        if "inquiry" in title_lower or "certificate" in title_lower or "course" in title_lower:
            reasons.append("Internship inquiry/course/certificate page rather than active role")
            return "REVIEW_REQUIRED", reasons
        reasons.append("Internship opportunity")
        return "INTERNSHIP", reasons

    if elig == "FRESHER" or (
        FRESHER_SIGNAL_RE.search(title)
        and (min_yrs is None or min_yrs <= 1)
    ):
        reasons.append("Verified fresher eligibility (0–1 years or explicit fresher role)")
        return "FRESHER_ELIGIBLE", reasons

    if elig == "EXPERIENCED" or (min_yrs is not None and min_yrs >= 1):
        reasons.append(f"Requires {min_yrs}+ years experience")
        return "EXPERIENCED", reasons

    if elig == "REVIEW_REQUIRED" or norm_job.get("review_status") == "MANUAL_REVIEW":
        reasons.extend(elig_res.get("evidence") or ["Requires manual verification"])
        return "REVIEW_REQUIRED", reasons

    reasons.append("Eligibility not explicitly stated")
    return "UNKNOWN_ELIGIBILITY", reasons


def _should_update_existing_db_job(
    norm_job: dict[str, Any],
    db_job: Job,
    db_index: dict[str, Any],
    link_val: dict[str, Any],
) -> tuple[bool, list[str]]:
    """Check whether an existing DB job can be safely enriched without overwriting verified fields."""
    if not link_val.get("active") or norm_job.get("is_expired"):
        return False, []

    reasons: list[str] = []
    existing_sources = {
        s.canonical_url or normalize_url(s.source_url)
        for s in db_index["sources_by_job"].get(db_job.record_id, [])
    }
    app_canon = normalize_url(norm_job.get("application_url"))
    if app_canon and app_canon not in existing_sources:
        reasons.append("Add newly verified direct application URL to job_sources")

    new_desc = (norm_job.get("description") or "").strip()
    if not (db_job.description or "").strip() and len(new_desc) >= 200:
        reasons.append("Backfill missing job description")

    return bool(reasons), reasons


async def run_job_review_pipeline(validate_links: bool = True) -> dict[str, Any]:
    """Run full read-only job review, link validation, DB deduplication, and dry-run import preview."""
    raw_jobs = _load_json(AUDIT_JOBS_FILE, [])
    audit_report = _load_json(AUDIT_REPORT_FILE, {})
    company_meta_by_id = {
        c["company_id"]: c for c in audit_report.get("companies", []) if c.get("company_id") is not None
    }

    prepared = [prepare_record(item, origin="MASTER") for item in raw_jobs]
    normalized, in_audit_dup_report = deduplicate_records(prepared, len(prepared), 0)

    db_index = load_existing_db_index()

    if validate_links:
        link_validations = await validate_application_urls(normalized)
    else:
        link_validations = {
            (j.get("application_url") or j.get("source_url") or ""): {
                "status": "VALID_ACTIVE",
                "active": True,
                "http_status": 200,
                "final_url": j.get("application_url") or j.get("source_url"),
                "used_playwright": False,
                "reason": "Validation skipped",
            }
            for j in normalized
        }

    category_counts: Counter = Counter()
    reviewed_jobs: list[dict[str, Any]] = []
    fresher_opportunities: list[dict[str, Any]] = []

    new_jobs_eligible: list[dict[str, Any]] = []
    existing_jobs_updatable: list[dict[str, Any]] = []
    duplicates_list: list[dict[str, Any]] = []
    expired_list: list[dict[str, Any]] = []
    manual_review_list: list[dict[str, Any]] = []
    invalid_urls_list: list[dict[str, Any]] = []

    for norm in normalized:
        desc = norm.get("description") or ""
        if norm.get("experience_min_years") is None and norm.get("experience_max_years") is None:
            exp_range = extract_experience_range(desc)
            norm["experience_min_years"] = exp_range["min_years"]
            norm["experience_max_years"] = exp_range["max_years"]
        if not norm.get("graduation_years"):
            norm["graduation_years"] = extract_graduation_years(desc)
        if not norm.get("required_qualifications"):
            norm["required_qualifications"] = extract_qualifications(desc)

        elig = classify_job(norm)
        app_url = (norm.get("application_url") or norm.get("source_url") or "").strip()
        link_val = link_validations.get(app_url, {
            "status": "INVALID",
            "active": False,
            "http_status": None,
            "final_url": None,
            "used_playwright": False,
            "reason": "Missing application URL",
        })

        db_match, db_match_reason = match_against_db(norm, db_index)
        comp_obj = db_index["comp_by_id"].get(norm.get("company_id")) or db_index["comp_by_norm_name"].get(
            normalize_text(norm.get("company"))
        )
        comp_audit = company_meta_by_id.get(comp_obj.id if comp_obj else norm.get("company_id"), {})
        city = (comp_obj.city if comp_obj else None) or comp_audit.get("city")
        address = comp_obj.address if comp_obj else None
        location = norm.get("location") or city

        category, cat_reasons = classify_review_category(norm, elig, link_val, db_match)
        category_counts[category] += 1

        exp_min = norm.get("experience_min_years")
        exp_max = norm.get("experience_max_years")
        if exp_min is not None and exp_max is not None:
            exp_label = f"{exp_min}–{exp_max} years"
        elif exp_min is not None:
            exp_label = f"{exp_min}+ years"
        else:
            exp_label = "Not specified"

        entry = {
            "record_id": norm["record_id"],
            "company_id": comp_obj.id if comp_obj else norm.get("company_id"),
            "company": norm["company"],
            "city": city,
            "location": location,
            "job_title": norm["job_title"],
            "review_category": category,
            "category_reasons": cat_reasons,
            "opportunity_type": norm["opportunity_type"],
            "eligibility": elig["eligibility"],
            "confidence": elig["confidence"],
            "experience_requirement": exp_label,
            "experience_min_years": exp_min,
            "experience_max_years": exp_max,
            "graduation_year_eligibility": norm.get("graduation_years") or [],
            "required_skills": norm.get("skills_required") or norm.get("technologies") or [],
            "required_qualifications": norm.get("required_qualifications") or [],
            "publication_status": "READY_FOR_REVIEW" if link_val.get("active") and category in ("FRESHER_ELIGIBLE", "INTERNSHIP", "GRADUATE_ENGINEERING_TRAINEE", "EXPERIENCED") else "UNVERIFIED",
            "ats_platform": norm.get("ats_platform") or "Custom",
            "original_job_url": norm["source_url"],
            "direct_application_url": app_url,
            "link_validation": link_val,
            "quality_issues": norm.get("quality_issues") or [],
            "db_match": {
                "matched": db_match is not None,
                "existing_record_id": db_match.record_id if db_match else None,
                "match_reason": db_match_reason,
                "existing_publication_status": db_match.publication_status if db_match else None,
            },
            "in_audit_duplicate": bool(norm.get("is_duplicate")),
            "in_audit_duplicate_of": norm.get("duplicate_of"),
        }
        reviewed_jobs.append(entry)

        # Fresher opportunities list: include Fresher, Intern, GET (and DB-matched Syncfusion fresher roles if active & genuine)
        is_fresher_candidate = category in (
            "FRESHER_ELIGIBLE",
            "INTERNSHIP",
            "GRADUATE_ENGINEERING_TRAINEE",
        ) or (
            db_match is not None
            and link_val.get("active")
            and not TRAINING_INSTITUTE_RE.search(norm["company"])
            and (elig["eligibility"] == "FRESHER" or GRADUATE_TRAINEE_RE.search(norm["job_title"] or ""))
        )
        # Also include entry-level 0-2 yrs non-training employment roles (like Junior NOC Engineer - Level 1) if active
        if is_fresher_candidate:
            rank_idx, matched_loc = _location_priority_rank(city, location, address)
            fresher_opportunities.append({
                "priority_rank": rank_idx,
                "priority_area": matched_loc,
                "company": entry["company"],
                "company_id": entry["company_id"],
                "job_title": entry["job_title"],
                "fresher_category": (
                    "FRESHER_ELIGIBLE"
                    if db_match is not None and elig["eligibility"] == "FRESHER"
                    else category
                ),
                "city": city,
                "location": location,
                "experience_requirement": exp_label,
                "graduation_year_eligibility": entry["graduation_year_eligibility"],
                "required_skills": entry["required_skills"],
                "publication_status": db_match.publication_status if db_match else entry["publication_status"],
                "original_job_url": entry["original_job_url"],
                "direct_application_url": entry["direct_application_url"],
                "link_validation_status": link_val["status"],
                "already_in_db": db_match is not None,
                "existing_db_record_id": db_match.record_id if db_match else None,
                "ats_platform": entry["ats_platform"],
            })

        # Dry-run import bucketing
        if not link_val.get("active") and link_val.get("status") != "EXPIRED_OR_CLOSED":
            invalid_urls_list.append({
                "record_id": entry["record_id"],
                "company": entry["company"],
                "job_title": entry["job_title"],
                "direct_application_url": app_url,
                "validation_status": link_val["status"],
                "reason": link_val["reason"],
            })

        if category == "EXPIRED_OR_CLOSED":
            expired_list.append({
                "record_id": entry["record_id"],
                "company": entry["company"],
                "job_title": entry["job_title"],
                "original_job_url": entry["original_job_url"],
                "reason": cat_reasons[0],
            })
        elif category == "DUPLICATE":
            if db_match is not None:
                updatable, upd_reasons = _should_update_existing_db_job(norm, db_match, db_index, link_val)
                if updatable:
                    existing_jobs_updatable.append({
                        "existing_record_id": db_match.record_id,
                        "new_record_id": entry["record_id"],
                        "company": entry["company"],
                        "job_title": entry["job_title"],
                        "match_reason": db_match_reason,
                        "proposed_updates": upd_reasons,
                    })
                else:
                    duplicates_list.append({
                        "record_id": entry["record_id"],
                        "company": entry["company"],
                        "job_title": entry["job_title"],
                        "duplicate_scope": "database",
                        "matched_record_id": db_match.record_id,
                        "match_reason": db_match_reason,
                    })
            else:
                duplicates_list.append({
                    "record_id": entry["record_id"],
                    "company": entry["company"],
                    "job_title": entry["job_title"],
                    "duplicate_scope": "in_audit",
                    "matched_record_id": norm.get("duplicate_of"),
                    "match_reason": "identical_content",
                })
        elif category == "REVIEW_REQUIRED":
            manual_review_list.append({
                "record_id": entry["record_id"],
                "company": entry["company"],
                "job_title": entry["job_title"],
                "original_job_url": entry["original_job_url"],
                "direct_application_url": app_url,
                "reasons": cat_reasons,
            })
        elif (
            link_val.get("active")
            and not entry["quality_issues"]
            and category in ("FRESHER_ELIGIBLE", "INTERNSHIP", "GRADUATE_ENGINEERING_TRAINEE", "EXPERIENCED", "UNKNOWN_ELIGIBILITY")
        ):
            new_jobs_eligible.append({
                "record_id": entry["record_id"],
                "company_id": entry["company_id"],
                "company": entry["company"],
                "city": city,
                "job_title": entry["job_title"],
                "review_category": category,
                "opportunity_type": entry["opportunity_type"],
                "eligibility": entry["eligibility"],
                "experience_requirement": exp_label,
                "required_skills": entry["required_skills"],
                "original_job_url": entry["original_job_url"],
                "direct_application_url": app_url,
                "ats_platform": entry["ats_platform"],
            })
        else:
            manual_review_list.append({
                "record_id": entry["record_id"],
                "company": entry["company"],
                "job_title": entry["job_title"],
                "original_job_url": entry["original_job_url"],
                "direct_application_url": app_url,
                "reasons": entry["quality_issues"] or cat_reasons,
            })

    fresher_opportunities.sort(
        key=lambda x: (
            x["priority_rank"],
            0 if x["fresher_category"] == "FRESHER_ELIGIBLE" else (1 if x["fresher_category"] == "GRADUATE_ENGINEERING_TRAINEE" else 2),
            1 if x["already_in_db"] else 0,
            x["company"],
            x["job_title"],
        )
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    link_status_counts = Counter(v["status"] for v in link_validations.values())

    review_report = {
        "generated_at": now_iso,
        "database_modified": False,
        "existing_db_state": {
            "total_companies": db_index["total_db_companies"],
            "total_jobs": db_index["total_db_jobs"],
        },
        "summary": {
            "raw_extracted_jobs": len(raw_jobs),
            "in_audit_merged_url_duplicates": len(raw_jobs) - len(normalized),
            "normalized_jobs_reviewed": len(normalized),
            "classification_breakdown": {
                "FRESHER_ELIGIBLE": category_counts.get("FRESHER_ELIGIBLE", 0),
                "INTERNSHIP": category_counts.get("INTERNSHIP", 0),
                "GRADUATE_ENGINEERING_TRAINEE": category_counts.get("GRADUATE_ENGINEERING_TRAINEE", 0),
                "EXPERIENCED": category_counts.get("EXPERIENCED", 0),
                "REVIEW_REQUIRED": category_counts.get("REVIEW_REQUIRED", 0),
                "UNKNOWN_ELIGIBILITY": category_counts.get("UNKNOWN_ELIGIBILITY", 0),
                "EXPIRED_OR_CLOSED": category_counts.get("EXPIRED_OR_CLOSED", 0),
                "DUPLICATE": category_counts.get("DUPLICATE", 0),
            },
            "unique_application_urls_validated": len(link_validations),
            "application_link_validation_breakdown": dict(link_status_counts),
            "verified_fresher_and_trainee_opportunities": len(fresher_opportunities),
        },
        "in_audit_duplicate_report": in_audit_dup_report,
        "jobs": reviewed_jobs,
    }

    fresher_report = {
        "generated_at": now_iso,
        "database_modified": False,
        "total_opportunities": len(fresher_opportunities),
        "category_breakdown": dict(Counter(x["fresher_category"] for x in fresher_opportunities)),
        "priority_area_breakdown": dict(Counter(x["priority_area"] for x in fresher_opportunities)),
        "opportunities": fresher_opportunities,
    }

    import_preview = {
        "generated_at": now_iso,
        "dry_run": True,
        "database_modified": False,
        "existing_db_jobs_preserved": db_index["total_db_jobs"],
        "summary": {
            "total_normalized_records": len(normalized),
            "new_jobs_eligible_for_insertion": len(new_jobs_eligible),
            "existing_jobs_eligible_for_updating": len(existing_jobs_updatable),
            "duplicates": len(duplicates_list) + (len(raw_jobs) - len(normalized)),
            "duplicates_in_normalized_set": len(duplicates_list),
            "duplicates_merged_during_normalization": len(raw_jobs) - len(normalized),
            "expired_jobs": len(expired_list),
            "jobs_requiring_manual_review": len(manual_review_list),
            "invalid_application_urls": len(invalid_urls_list),
        },
        "new_jobs_eligible_for_insertion": new_jobs_eligible,
        "existing_jobs_eligible_for_updating": existing_jobs_updatable,
        "duplicates": duplicates_list,
        "expired_jobs": expired_list,
        "jobs_requiring_manual_review": manual_review_list,
        "invalid_application_urls": invalid_urls_list,
    }

    _save_json(JOB_REVIEW_REPORT_FILE, review_report)
    _save_json(FRESHER_OPPORTUNITIES_FILE, fresher_report)
    _save_json(IMPORT_PREVIEW_FILE, import_preview)

    return {
        "review_summary": review_report["summary"],
        "fresher_count": len(fresher_opportunities),
        "import_preview_summary": import_preview["summary"],
    }


if __name__ == "__main__":
    summary = asyncio.run(run_job_review_pipeline(validate_links=True))
    print(json.dumps(summary, indent=2))
