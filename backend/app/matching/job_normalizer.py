import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from backend.app.matching.job_classifier import classify_job_universal
from backend.app.scraper.ats_detector import detect_ats_platform
from backend.app.scraper.job_content_extractor import (
    extract_experience,
    extract_technologies,
)


BASE_DIR = Path(__file__).resolve().parents[3]

INPUT_FILE = BASE_DIR / "data" / "master_job_content.json"
ATS_INPUT_FILE = BASE_DIR / "data" / "ats_collected_jobs.json"
OUTPUT_FILE = BASE_DIR / "data" / "normalized_jobs.json"
DUPLICATE_FILE = BASE_DIR / "data" / "job_duplicate_report.json"

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "trk",
    "ref",
    "gh_src",
    "lever-source",
    "source",
}

INTERNSHIP_TERMS = [
    "internship",
    "intern",
]

TRAINING_TITLE_TERMS = [
    "training programme",
    "training program",
    "internship training",
    "training with live projects",
    "training course",
]

EMPLOYMENT_TERMS = [
    "developer",
    "engineer",
    "technical support",
    "designer",
    "tester",
    "analyst",
    "consultant",
    "architect",
    "administrator",
    "manager",
    "executive",
    "specialist",
    "writer",
    "trainer",
    "technician",
    "lead",
    "support",
    "accountant",
    "accounts",
    "auditor",
    "finance",
    "banker",
    "underwriter",
    "hr",
    "recruiter",
    "coordinator",
    "sales",
    "marketing",
    "presales",
    "director",
    "associate",
    "officer",
    "representative",
    "advisor",
    "nurse",
    "doctor",
    "physician",
    "pharmacist",
    "therapist",
    "teacher",
    "lecturer",
    "professor",
    "instructor",
    "lawyer",
    "advocate",
    "counsel",
    "paralegal",
    "supervisor",
    "operator",
    "machinist",
    "chef",
    "buyer",
    "planner",
    "controller",
    "clerk",
    "inspector",
    "illustrator",
    "trainee",
    "apprentice",
]


def load_json(path):
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=4, ensure_ascii=False),
        encoding="utf-8",
    )


def normalize_text(value):
    value = (value or "").lower().strip()
    value = re.sub(r"\s+", " ", value)
    value = re.sub(r"[–—]", "-", value)
    return value


def normalize_url(url):
    if not url:
        return None

    parsed = urlparse(url.strip())
    if not parsed.scheme or not parsed.netloc:
        return None

    path = parsed.path.rstrip("/")

    # Normalize .html variants for comparison.
    if path.lower().endswith(".html"):
        path = path[:-5]

    meaningful_query = sorted(
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    )

    return urlunparse((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        path,
        "",
        urlencode(meaningful_query),
        "",
    ))


def generate_record_id(job):
    company = normalize_text(job.get("company") or "")

    canonical_url = (
        job.get("canonical_url")
        or normalize_url(job.get("source_url"))
        or job.get("canonical_application_url")
        or normalize_url(job.get("application_url"))
    )

    if canonical_url:
        identity = f"{company}|{canonical_url}"
    elif job.get("ats_platform") and job.get("external_id"):
        ats = normalize_text(job.get("ats_platform"))
        ext_id = str(job.get("external_id")).strip()
        identity = f"{company}|ats:{ats}|{ext_id}"
    else:
        # Deterministic fallback when URL and ATS ID are missing.
        title = normalize_text(job.get("job_title") or "")
        description = normalize_text(job.get("description") or "")
        identity = f"{company}|{title}|{description}"

    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return f"CR-{digest}"


def infer_pdf_title(job):
    description = job.get("description") or ""
    filename = Path(urlparse(job.get("source_url", "")).path).stem

    # Prefer an explicit role in the PDF content.
    match = re.search(r"(?im)^\s*Role\s*:\s*(.+?)\s*$", description)
    if match:
        return match.group(1).strip()

    # Otherwise use the first meaningful document heading.
    lines = [line.strip() for line in description.splitlines() if line.strip()]
    if lines:
        first = lines[0]

        # Join a title split across two PDF lines.
        if (
            first.startswith("Appian Low-Code Senior Developer")
            and len(lines) > 1
            and lines[1].strip().startswith("Domain)")
        ):
            return first + " " + lines[1].strip()

        if len(first) < 120 and first.lower() not in {
            "job description",
            "job details",
        }:
            return first

    # Last fallback: derive title from PDF filename.
    filename = re.sub(r"[_-]+", " ", filename)
    return filename.title()


def classify_opportunity(job):
    title = normalize_text(job.get("job_title"))

    # Training titles take priority over internship keywords.
    if any(term in title for term in TRAINING_TITLE_TERMS):
        return "TRAINING_PROGRAM"

    if any(term in title for term in INTERNSHIP_TERMS):
        return "INTERNSHIP"

    if title in {
        "internships",
        "career",
        "careers",
        "talent identification",
        "candidate resources",
    }:
        return "UNKNOWN"

    if any(term in title for term in EMPLOYMENT_TERMS):
        return "EMPLOYMENT"

    return "UNKNOWN"


def assess_quality(job):
    issues = []

    title = job.get("job_title")
    description = job.get("description") or ""

    if not title:
        issues.append("MISSING_TITLE")

    if not description.strip():
        issues.append("MISSING_DESCRIPTION")
    elif len(description.strip()) < 300:
        issues.append("SHORT_DESCRIPTION")

    if title and normalize_text(title) in {
        "pdf document",
        "careers",
        "career",
        "apply",
    }:
        issues.append("GENERIC_TITLE")

    if not job.get("source_url"):
        issues.append("MISSING_SOURCE_URL")

    return issues


def _as_list(value):
    if isinstance(value, list):
        return [item for item in value if item not in (None, "")]
    if value in (None, ""):
        return []
    return [value]


def _detect_ats_from_urls(*urls):
    for url in urls:
        if not url:
            continue
        detected = detect_ats_platform(url=url)
        if detected and detected != "Custom":
            return detected
    return None


def prepare_record(original, origin="MASTER"):
    job = dict(original)

    source_url = (
        job.get("source_url")
        or job.get("job_url")
        or job.get("apply_url")
        or job.get("application_url")
    )
    application_url = (
        job.get("application_url")
        or job.get("apply_url")
        or job.get("job_url")
        or source_url
    )

    ats_platform = (
        job.get("ats_platform")
        or job.get("source_platform")
        or _detect_ats_from_urls(source_url, application_url)
    )

    if origin == "ATS" or ats_platform:
        source_type = job.get("source_type") or "ATS"
    else:
        source_type = job.get("source_type")

    job["origin"] = origin
    job["source_url"] = source_url
    job["application_url"] = application_url
    job["ats_platform"] = ats_platform
    job["source_type"] = source_type

    if job.get("external_id") not in (None, ""):
        job["external_id"] = str(job["external_id"]).strip()
    else:
        job["external_id"] = None

    # Recover PDF titles.
    if (
        job.get("source_type") == "PDF"
        and normalize_text(job.get("job_title")) == "pdf document"
    ):
        job["job_title"] = infer_pdf_title(job)
    elif isinstance(job.get("job_title"), str):
        job["job_title"] = job["job_title"].strip()

    description = job.get("description") or ""
    combined_text = f"{job.get('job_title') or ''}\n{description}".strip()

    existing_tech = _as_list(job.get("technologies"))
    if not existing_tech and combined_text:
        existing_tech = extract_technologies(combined_text)
    job["technologies"] = list(dict.fromkeys(existing_tech))

    existing_exp = _as_list(job.get("experience_mentions"))
    if not existing_exp and combined_text:
        existing_exp = extract_experience(combined_text)
    job["experience_mentions"] = list(dict.fromkeys(existing_exp))

    job["normalized_title"] = normalize_text(job.get("job_title", ""))
    job["canonical_url"] = normalize_url(source_url)
    job["canonical_application_url"] = normalize_url(application_url)
    job["record_id"] = generate_record_id(job)
    job["opportunity_type"] = classify_opportunity(job)
    job["quality_issues"] = assess_quality(job)

    universal = classify_job_universal(job)
    job["experience_min_months"] = universal["experience_min_months"]
    job["experience_max_months"] = universal["experience_max_months"]
    job["experience_level"] = universal["experience_level"]
    job["original_experience_text"] = universal["original_experience_text"]
    job["employment_type"] = universal["employment_type"]
    job["industry"] = universal["industry"]
    job["industries"] = universal["industries"]
    job["job_function"] = universal["job_function"]
    job["salary_text"] = universal["salary_text"]
    job["candidate_eligibility"] = universal["candidate_eligibility"]
    job["eligibility_reason"] = universal["eligibility_reason"]
    if not job.get("skills"):
        job["skills"] = universal["skills"]

    if not job.get("extraction_status"):
        job["extraction_status"] = (
            job.get("collection_status")
            or ("COLLECTED" if origin == "ATS" else "UNKNOWN")
        )

    job["review_status"] = (
        "MANUAL_REVIEW"
        if (
            job["quality_issues"]
            or job["opportunity_type"] in {"UNKNOWN", "TRAINING_PROGRAM"}
        )
        else "PENDING_VERIFICATION"
    )
    job["is_duplicate"] = False
    job["duplicate_of"] = None
    job["alternate_source_urls"] = _as_list(job.get("alternate_source_urls"))
    return job


def _record_richness_key(job):
    desc_len = len((job.get("description") or "").strip())
    is_master = 1 if job.get("origin") == "MASTER" else 0
    has_ext_id = 1 if job.get("external_id") else 0
    tech_count = len(job.get("technologies") or [])
    return (desc_len > 0, is_master, desc_len, tech_count, has_ext_id)


def _merge_metadata(primary, secondary):
    for field in (
        "ats_platform",
        "external_id",
        "location",
        "posted_date",
        "application_url",
        "canonical_application_url",
        "department",
        "team",
        "offices",
        "employment_type",
        "workplace_type",
    ):
        if not primary.get(field) and secondary.get(field):
            primary[field] = secondary[field]

    for url in [secondary.get("source_url"), *secondary.get("alternate_source_urls", [])]:
        if (
            url
            and url != primary.get("source_url")
            and url not in primary["alternate_source_urls"]
        ):
            primary["alternate_source_urls"].append(url)

    primary["technologies"] = list(
        dict.fromkeys(primary.get("technologies", []) + secondary.get("technologies", []))
    )
    primary["experience_mentions"] = list(
        dict.fromkeys(
            primary.get("experience_mentions", [])
            + secondary.get("experience_mentions", [])
        )
    )


def deduplicate_records(records, total_master_records, total_ats_records):
    identity_buckets = defaultdict(list)

    for idx, job in enumerate(records):
        company_key = normalize_text(job.get("company") or "")
        canon_url = job.get("canonical_url")
        canon_app = job.get("canonical_application_url")
        ats_platform = normalize_text(job.get("ats_platform") or "")
        ext_id = job.get("external_id")

        if canon_url:
            identity_key = ("CANONICAL_URL", company_key, canon_url)
        elif canon_app:
            identity_key = ("CANONICAL_URL", company_key, canon_app)
        elif ats_platform and ext_id:
            identity_key = ("ATS_EXTERNAL_ID", company_key, ats_platform, ext_id)
        else:
            identity_key = ("INDEX", idx)

        identity_buckets[identity_key].append(job)

    # Second pass: link records that share (company, ats_platform, external_id)
    # or (company, canonical_application_url) even if source_url differed.
    merged_records = []
    duplicate_groups = []
    merged_duplicate_count = 0

    for key, group in identity_buckets.items():
        if len(group) == 1:
            merged_records.append(group[0])
            continue

        ranked = sorted(group, key=_record_richness_key, reverse=True)
        primary = ranked[0]
        dup_urls = []
        for dup in ranked[1:]:
            _merge_metadata(primary, dup)
            dup_urls.append(dup.get("source_url") or dup["record_id"])
            merged_duplicate_count += 1

        merged_records.append(primary)
        duplicate_groups.append({
            "type": key[0],
            "company": normalize_text(primary.get("company") or ""),
            "canonical_url": primary.get("canonical_url"),
            "ats_platform": primary.get("ats_platform"),
            "external_id": primary.get("external_id"),
            "primary_record": primary["record_id"],
            "duplicate_records": dup_urls,
        })

    # Secondary cross-index check for same (company, ats_platform, external_id)
    # with different URLs, and same (company, canonical_application_url).
    by_ats_id = {}
    by_app_url = {}
    unique_records = []

    for job in merged_records:
        company_key = normalize_text(job.get("company") or "")
        ats_key = (
            (company_key, normalize_text(job.get("ats_platform") or ""), job.get("external_id"))
            if job.get("ats_platform") and job.get("external_id")
            else None
        )
        app_key = (
            (company_key, job.get("canonical_application_url"))
            if job.get("canonical_application_url")
            else None
        )

        match = None
        match_type = None
        if ats_key and ats_key in by_ats_id:
            match = by_ats_id[ats_key]
            match_type = "ATS_EXTERNAL_ID"
        elif app_key and app_key in by_app_url:
            match = by_app_url[app_key]
            match_type = "APPLICATION_URL"

        if match is not None:
            _merge_metadata(match, job)
            merged_duplicate_count += 1
            duplicate_groups.append({
                "type": match_type,
                "company": company_key,
                "canonical_url": match.get("canonical_url"),
                "ats_platform": match.get("ats_platform"),
                "external_id": match.get("external_id"),
                "primary_record": match["record_id"],
                "duplicate_records": [job.get("source_url") or job["record_id"]],
            })
            continue

        unique_records.append(job)
        if ats_key:
            by_ats_id[ats_key] = job
        if app_key:
            by_app_url[app_key] = job

    # Content-based comparison across genuinely distinct URLs within the same company.
    content_groups = defaultdict(list)
    for job in unique_records:
        content = normalize_text(job.get("description"))
        if content:
            content_key = (normalize_text(job.get("company")), content)
            content_groups[content_key].append(job)

    content_duplicate_count = 0
    for (company, _), group in content_groups.items():
        if len(group) <= 1:
            continue
        primary = group[0]
        duplicate_ids = []
        for duplicate in group[1:]:
            if not duplicate["is_duplicate"]:
                duplicate["is_duplicate"] = True
                duplicate["duplicate_of"] = primary["record_id"]
                content_duplicate_count += 1
            duplicate_ids.append(duplicate["record_id"])

        duplicate_groups.append({
            "type": "IDENTICAL_CONTENT",
            "company": company,
            "primary_record": primary["record_id"],
            "duplicate_records": duplicate_ids,
        })

    manual_review_count = sum(
        1 for job in unique_records if job.get("review_status") == "MANUAL_REVIEW"
    )
    total_duplicates = merged_duplicate_count + content_duplicate_count

    duplicate_report = {
        "total_master_records": total_master_records,
        "total_ats_records": total_ats_records,
        "total_input_records": total_master_records + total_ats_records,
        "unique_records": len(unique_records) - content_duplicate_count,
        "normalized_output_records": len(unique_records),
        "duplicate_records": total_duplicates,
        "manual_review_records": manual_review_count,
        "total_duplicate_groups": len(duplicate_groups),
        "groups": duplicate_groups,
    }
    return unique_records, duplicate_report


def normalize_jobs(master_jobs=None, ats_jobs=None, save=True):
    if master_jobs is None:
        master_jobs = load_json(INPUT_FILE)
    if ats_jobs is None:
        ats_jobs = load_json(ATS_INPUT_FILE)

    prepared = [prepare_record(item, origin="MASTER") for item in master_jobs]
    prepared.extend(prepare_record(item, origin="ATS") for item in ats_jobs)

    normalized, duplicate_report = deduplicate_records(
        prepared,
        total_master_records=len(master_jobs),
        total_ats_records=len(ats_jobs),
    )

    if save:
        save_json(OUTPUT_FILE, normalized)
        save_json(DUPLICATE_FILE, duplicate_report)

    return normalized, duplicate_report


def main():
    master_jobs = load_json(INPUT_FILE)
    ats_jobs = load_json(ATS_INPUT_FILE)

    normalized, duplicate_report = normalize_jobs(
        master_jobs=master_jobs,
        ats_jobs=ats_jobs,
        save=True,
    )

    print("\n========== NORMALIZATION REPORT ==========")
    print("Master records:", duplicate_report["total_master_records"])
    print("ATS records:", duplicate_report["total_ats_records"])
    print("Total input records:", duplicate_report["total_input_records"])
    print("Normalized output records:", len(normalized))
    print("Unique records:", duplicate_report["unique_records"])
    print("Duplicate records:", duplicate_report["duplicate_records"])
    print("Manual review records:", duplicate_report["manual_review_records"])

    print("\nORIGIN BREAKDOWN:")
    for origin, count in Counter(job.get("origin") for job in normalized).items():
        print(f"{origin}: {count}")

    print("\nATS PLATFORM BREAKDOWN:")
    for platform, count in Counter(
        job.get("ats_platform") or "NONE" for job in normalized
    ).items():
        print(f"{platform}: {count}")

    print("\nOPPORTUNITY TYPES:")
    for category, count in Counter(
        job["opportunity_type"] for job in normalized
    ).items():
        print(f"{category}: {count}")

    print("\nREVIEW STATUS:")
    for status, count in Counter(
        job["review_status"] for job in normalized
    ).items():
        print(f"{status}: {count}")

    print("\nDuplicate groups:", duplicate_report["total_duplicate_groups"])

    print("\nNORMALIZED PDF TITLES:")
    for job in normalized:
        if job.get("source_type") == "PDF":
            print(job["record_id"], "|", job["job_title"])

    print("\nSaved:", OUTPUT_FILE)
    print("Duplicate report:", DUPLICATE_FILE)
    print("===========================================")


if __name__ == "__main__":
    main()
