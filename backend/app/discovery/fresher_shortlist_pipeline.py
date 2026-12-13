import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import func, select

from backend.app.core.database import SessionLocal
from backend.app.models.models import Company, Job


BASE_DIR = Path(__file__).resolve().parents[3]
FRESHER_OPPORTUNITIES_FILE = BASE_DIR / "data" / "fresher_opportunities.json"
AUDIT_JOBS_FILE = BASE_DIR / "data" / "full_registry_audit_jobs.json"
CANDIDATE_PROFILE_FILE = BASE_DIR / "data" / "candidate_profile.json"

FRESHER_IMPORT_PREVIEW_FILE = BASE_DIR / "data" / "fresher_import_preview.json"
FRESHER_SHORTLIST_FILE = BASE_DIR / "data" / "fresher_application_shortlist.json"
EXCLUDED_OPPORTUNITIES_FILE = BASE_DIR / "data" / "excluded_opportunities.json"

AUTHORIZED_RECRUITMENT_DOMAINS = (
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
)

PRIORITY_ROLE_PATTERNS: list[tuple[int, re.Pattern[str]]] = [
    (1, re.compile(r"(?<!\w)(?:software\s+developer|java\s+developer|python\s+developer|full\s*stack\s+developer|frontend\s+developer|backend\s+developer|web\s+developer|\.net\s+developer)\b", re.I)),
    (2, re.compile(r"\b(?:graduate\s+engineer(?:ing)?\s+trainee|software\s+engineer\s+trainee|trainee\s*[-–—]?\s*software\s+engineer|get\b)\b", re.I)),
    (3, re.compile(r"\b(?:testing\s+engineer|qa\s+engineer|software\s+engineer|php\s+developer)\b", re.I)),
    (4, re.compile(r"\b(?:intern|internship|graduate\s+programs?)\b", re.I)),
]

UNRELATED_DESIGN_RE = re.compile(
    r"\b(?:motion\s+graphics?\s+designer|graphic\s+designer|illustrator|ui\s+designer|ux\s+designer)\b",
    re.I,
)

TRAINING_AD_PATTERNS = (
    "it training",
    "combo courses",
    "inplant training",
    "campuses",
    "final year students",
    "internship with placement",
    "book my free consultation",
    "book slot",
    "course fees",
    "100% placement",
)

TRAINING_REVIEW_PATTERNS = (
    "pro learning centre",
    "training workshops",
    "personality development",
)

MASTERS_ONLY_RE = re.compile(
    r"\b(?:must\s+have\s+a\s+master['’]?s\s+degree|with\s+a\s+master['’]?s\s+degree|"
    r"recently\s+graduated\s+with\s+a\s+master['’]?s)\b",
    re.I,
)

GENDER_RESTRICTION_RE = re.compile(r"\((?:male|female|men\s+only|women\s+only)\)", re.I)

STALE_POST_YEAR_RE = re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},\s+(202[0-4])\b", re.I)

CATEGORY_BUCKETS = (
    "READY_TO_APPLY",
    "INTERNSHIP",
    "ELIGIBILITY_REVIEW",
    "NOT_RELEVANT",
    "EXISTING_DATABASE_RECORD",
)


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")


def _root_domain(url: str | None) -> str:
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


def verify_employer_application_url(
    job_url: str | None,
    application_url: str | None,
    company_website: str | None = None,
) -> tuple[bool, str]:
    """Verify that the application URL belongs to the employer domain or an authorized ATS."""
    if not application_url:
        return False, "Missing application URL"

    lower_app = application_url.lower().strip()
    if lower_app.startswith("mailto:"):
        email_domain = lower_app.split("@")[-1].split("?")[0].strip()
        ref_root = _root_domain(company_website or job_url)
        if ref_root and (email_domain == ref_root or email_domain.endswith("." + ref_root)):
            return True, f"Official employer email ({email_domain})"
        return False, f"Email domain ({email_domain}) does not match employer ({ref_root})"

    app_host = (urlparse(application_url).hostname or "").lower()
    if any(app_host == d or app_host.endswith("." + d) for d in AUTHORIZED_RECRUITMENT_DOMAINS):
        return True, f"Authorized recruitment platform ({app_host})"

    app_root = _root_domain(application_url)
    job_root = _root_domain(job_url)
    web_root = _root_domain(company_website)
    if app_root and app_root in {r for r in (job_root, web_root) if r}:
        return True, f"Official employer domain ({app_root})"

    return False, f"Application domain ({app_root}) does not match employer domain"


def check_graduation_eligibility_2026(
    grad_years: list[str] | None,
    target_year: int = 2026,
) -> tuple[str, str]:
    """Check whether extracted graduation-year requirements permit a 2026 graduate."""
    if not grad_years:
        return "OPEN_OR_UNSPECIFIED", f"No graduation-year restriction blocking {target_year} batch"

    parsed_years: set[int] = set()
    for item in grad_years:
        for yr in re.findall(r"\b20\d{2}\b", str(item)):
            parsed_years.add(int(yr))

    if not parsed_years:
        return "OPEN_OR_UNSPECIFIED", f"No graduation-year restriction blocking {target_year} batch"

    if target_year in parsed_years:
        return "ELIGIBLE_2026", f"Explicitly accepts {target_year} graduates ({sorted(parsed_years)})"

    return (
        "INELIGIBLE_GRAD_YEAR",
        f"Restricted to {sorted(parsed_years)} graduates; candidate is {target_year} batch",
    )


def _role_priority_rank(role: str) -> int:
    for rank, pat in PRIORITY_ROLE_PATTERNS:
        if pat.search(role or ""):
            return rank
    return 99


def _clean_location(opp: dict[str, Any]) -> str:
    loc = (opp.get("location") or "").strip()
    city = (opp.get("city") or "").strip()
    if not loc or len(loc) > 45 or "job summary" in loc.lower() or "i’m interested" in loc.lower() or "stipend" in loc.lower():
        if city:
            return f"{city}, {opp['priority_area'].title()}" if opp.get("priority_area") and opp["priority_area"].lower() not in city.lower() else city
    return loc or city or "Unspecified"


def evaluate_fresher_opportunity(
    opp: dict[str, Any],
    raw_job: dict[str, Any] | None,
    profile: dict[str, Any],
    company_website: str | None = None,
) -> dict[str, Any]:
    """Classify one fresher/intern/trainee opportunity for a 2026 B.E. CSE graduate."""
    company = opp["company"]
    role = opp["job_title"]
    job_url = opp["original_job_url"]
    app_url = opp["direct_application_url"]
    desc = (raw_job or {}).get("description") or ""
    desc_lower = desc.lower()
    target_year = int(profile.get("graduation_year", 2026))
    candidate_degree = (profile.get("degree") or "B.E.").strip()

    employer_ok, employer_reason = verify_employer_application_url(job_url, app_url, company_website)
    grad_status, grad_reason = check_graduation_eligibility_2026(
        opp.get("graduation_year_eligibility"),
        target_year=target_year,
    )

    exp_min = (raw_job or {}).get("experience_min_years")
    exp_max = (raw_job or {}).get("experience_max_years")
    reasons: list[str] = []

    if opp.get("already_in_db"):
        reasons.append(f"Already registered in PostgreSQL as {opp.get('existing_db_record_id')}")
        if grad_status == "INELIGIBLE_GRAD_YEAR":
            reasons.append(grad_reason)
        if UNRELATED_DESIGN_RE.search(role):
            reasons.append("Unrelated design role (not software engineering)")
        bucket = "EXISTING_DATABASE_RECORD"
        verif_status = "ALREADY_IN_DATABASE"

    elif UNRELATED_DESIGN_RE.search(role):
        reasons.append("Unrelated design role excluded from software engineering shortlist")
        bucket = "NOT_RELEVANT"
        verif_status = "EXCLUDED_UNRELATED_ROLE"

    elif (
        any(tok in desc_lower for tok in TRAINING_AD_PATTERNS)
        or "final-year-internship" in (job_url or "").lower()
        or desc_lower.count("internship on ") >= 3
        or "inplant training" in role.lower()
        or "internship projects" in role.lower()
    ):
        matched_toks = [tok for tok in TRAINING_AD_PATTERNS if tok in desc_lower]
        reasons.append(
            "Training institute / paid course / student inquiry advertisement rather than employer role"
            + (f" ({', '.join(matched_toks[:3])})" if matched_toks else "")
        )
        bucket = "NOT_RELEVANT"
        verif_status = "EXCLUDED_TRAINING_AD"

    elif exp_min is not None and exp_min >= 2:
        reasons.append(f"Experienced-only requirement ({opp.get('experience_requirement')})")
        bucket = "NOT_RELEVANT"
        verif_status = "EXCLUDED_EXPERIENCED_ONLY"

    elif not employer_ok:
        reasons.append(employer_reason)
        bucket = "ELIGIBILITY_REVIEW"
        verif_status = "MANUAL_REVIEW_URL"

    elif grad_status == "INELIGIBLE_GRAD_YEAR":
        reasons.append(grad_reason)
        bucket = "ELIGIBILITY_REVIEW"
        verif_status = "INELIGIBLE_GRADUATION_YEAR"

    else:
        review_flags: list[str] = []
        if MASTERS_ONLY_RE.search(desc):
            review_flags.append(f"Requires Master's degree in Computer Science (candidate holds {candidate_degree})")
        if GENDER_RESTRICTION_RE.search(desc) or GENDER_RESTRICTION_RE.search(role):
            review_flags.append("Posting contains explicit gender restriction requiring manual verification")
        stale_match = STALE_POST_YEAR_RE.search(desc)
        if stale_match:
            review_flags.append(f"Posting dated {stale_match.group(0)}; verify if still actively hiring for {target_year}")
        if any(tok in desc_lower for tok in TRAINING_REVIEW_PATTERNS):
            review_flags.append("Description mentions training workshops / learning centre; confirm unpaid vs paid employment")
        if "unpaid internship" in desc_lower:
            review_flags.append("Listed as unpaid internship")
        if (
            app_url.startswith("http")
            and job_url.startswith("http")
            and app_url != job_url
            and "/apply" not in app_url.lower()
            and urlparse(app_url).path != urlparse(job_url).path
        ):
            review_flags.append(f"Extracted application URL ({app_url}) differs from job URL ({job_url})")

        if review_flags:
            reasons.extend(review_flags)
            bucket = "ELIGIBILITY_REVIEW"
            verif_status = "MANUAL_REVIEW_ELIGIBILITY"
        elif opp.get("fresher_category") == "INTERNSHIP":
            reasons.append("Verified active software/AI employer internship")
            reasons.append(employer_reason)
            bucket = "INTERNSHIP"
            verif_status = "VERIFIED_INTERNSHIP"
        else:
            reasons.append("Verified fresher software engineering role compatible with 2026 graduate")
            reasons.append(employer_reason)
            bucket = "READY_TO_APPLY"
            verif_status = "VERIFIED_READY_TO_APPLY"

    return {
        "company": company,
        "company_id": opp.get("company_id"),
        "role": role,
        "classification": bucket,
        "location": _clean_location(opp),
        "city": opp.get("city"),
        "priority_rank": opp.get("priority_rank", 99),
        "role_priority": _role_priority_rank(role),
        "experience": opp.get("experience_requirement") or "Not specified",
        "graduation_eligibility": {
            "status": grad_status,
            "target_year": target_year,
            "extracted_years": opp.get("graduation_year_eligibility") or [],
            "reason": grad_reason,
        },
        "skills": opp.get("required_skills") or [],
        "job_url": job_url,
        "application_url": app_url,
        "employer_url_verified": employer_ok,
        "employer_url_check": employer_reason,
        "verification_status": verif_status,
        "already_in_db": bool(opp.get("already_in_db")),
        "existing_db_record_id": opp.get("existing_db_record_id"),
        "ats_platform": opp.get("ats_platform") or "Custom",
        "reasons": reasons,
    }


def build_fresher_import_reports() -> dict[str, Any]:
    """Review all 28 fresher opportunities for a 2026 graduate without writing to PostgreSQL."""
    fo = _load_json(FRESHER_OPPORTUNITIES_FILE, {"opportunities": []})
    raw_jobs = _load_json(AUDIT_JOBS_FILE, [])
    profile = _load_json(CANDIDATE_PROFILE_FILE, {"graduation_year": 2026, "degree": "B.E."})
    raw_by_url = {j.get("source_url"): j for j in raw_jobs if j.get("source_url")}

    db = SessionLocal()
    try:
        companies = db.scalars(select(Company)).all()
        comp_websites = {c.id: c.website for c in companies}
        db_company_count = db.scalar(select(func.count(Company.id))) or 0
        db_job_count = db.scalar(select(func.count(Job.record_id))) or 0
    finally:
        db.close()

    evaluated = [
        evaluate_fresher_opportunity(
            opp,
            raw_by_url.get(opp.get("original_job_url")),
            profile,
            company_website=comp_websites.get(opp.get("company_id")),
        )
        for opp in fo.get("opportunities", [])
    ]

    evaluated.sort(
        key=lambda x: (
            CATEGORY_BUCKETS.index(x["classification"]),
            x["priority_rank"],
            x["role_priority"],
            x["company"],
            x["role"],
        )
    )

    by_bucket: dict[str, list[dict[str, Any]]] = {b: [] for b in CATEGORY_BUCKETS}
    for item in evaluated:
        by_bucket[item["classification"]].append(item)

    now_iso = datetime.now(timezone.utc).isoformat()
    bucket_counts = {b: len(by_bucket[b]) for b in CATEGORY_BUCKETS}

    # Shortlist: READY_TO_APPLY + INTERNSHIP (+ high-signal software dev items in ELIGIBILITY_REVIEW clearly separated)
    shortlist_items = by_bucket["READY_TO_APPLY"] + by_bucket["INTERNSHIP"]
    shortlist_report = {
        "generated_at": now_iso,
        "candidate_profile": {
            "graduation_year": profile.get("graduation_year", 2026),
            "degree": profile.get("degree"),
            "branch": profile.get("branch"),
            "experience_years": profile.get("experience_years", 0),
        },
        "database_modified": False,
        "total_reviewed": len(evaluated),
        "shortlist_count": len(shortlist_items),
        "ready_to_apply_count": len(by_bucket["READY_TO_APPLY"]),
        "internship_count": len(by_bucket["INTERNSHIP"]),
        "eligibility_review_count": len(by_bucket["ELIGIBILITY_REVIEW"]),
        "ready_to_apply": by_bucket["READY_TO_APPLY"],
        "internships": by_bucket["INTERNSHIP"],
        "eligibility_review": by_bucket["ELIGIBILITY_REVIEW"],
    }

    excluded_items = by_bucket["NOT_RELEVANT"] + by_bucket["EXISTING_DATABASE_RECORD"]
    excluded_report = {
        "generated_at": now_iso,
        "database_modified": False,
        "total_excluded_from_new_import": len(excluded_items) + len(by_bucket["ELIGIBILITY_REVIEW"]),
        "not_relevant_count": len(by_bucket["NOT_RELEVANT"]),
        "existing_database_record_count": len(by_bucket["EXISTING_DATABASE_RECORD"]),
        "eligibility_review_held_count": len(by_bucket["ELIGIBILITY_REVIEW"]),
        "not_relevant": by_bucket["NOT_RELEVANT"],
        "existing_database_records": by_bucket["EXISTING_DATABASE_RECORD"],
        "held_for_manual_review": by_bucket["ELIGIBILITY_REVIEW"],
    }

    eligible_for_insert = by_bucket["READY_TO_APPLY"] + by_bucket["INTERNSHIP"]
    fresher_import_preview = {
        "generated_at": now_iso,
        "dry_run": True,
        "database_modified": False,
        "candidate_graduation_year": profile.get("graduation_year", 2026),
        "existing_db_state_preserved": {
            "companies_in_db": db_company_count,
            "jobs_in_db": db_job_count,
        },
        "summary": {
            "total_fresher_opportunities_reviewed": len(evaluated),
            "eligible_for_new_db_insert": len(eligible_for_insert),
            "ready_to_apply": bucket_counts["READY_TO_APPLY"],
            "internship": bucket_counts["INTERNSHIP"],
            "eligibility_review": bucket_counts["ELIGIBILITY_REVIEW"],
            "not_relevant": bucket_counts["NOT_RELEVANT"],
            "existing_database_record": bucket_counts["EXISTING_DATABASE_RECORD"],
        },
        "buckets": by_bucket,
        "proposed_new_inserts": eligible_for_insert,
    }

    _save_json(FRESHER_SHORTLIST_FILE, shortlist_report)
    _save_json(EXCLUDED_OPPORTUNITIES_FILE, excluded_report)
    _save_json(FRESHER_IMPORT_PREVIEW_FILE, fresher_import_preview)

    return fresher_import_preview["summary"]


if __name__ == "__main__":
    summary = build_fresher_import_reports()
    print(json.dumps(summary, indent=2))
