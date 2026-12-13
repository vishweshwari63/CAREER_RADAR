import json
import re
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from collections import Counter, defaultdict


BASE_DIR = Path(__file__).resolve().parents[3]

INPUT_FILE = BASE_DIR / "data" / "master_job_content.json"

OUTPUT_FILE = BASE_DIR / "data" / "normalized_jobs.json"

DUPLICATE_FILE = BASE_DIR / "data" / "job_duplicate_report.json"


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
]


def load_json(path):

    return json.loads(
        path.read_text(encoding="utf-8")
    )


def save_json(path, data):

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    path.write_text(
        json.dumps(
            data,
            indent=4,
            ensure_ascii=False
        ),
        encoding="utf-8"
    )


def normalize_text(value):

    value = (value or "").lower().strip()

    value = re.sub(r"\s+", " ", value)

    value = re.sub(r"[–—]", "-", value)

    return value


def normalize_url(url):

    if not url:
        return None

    parsed = urlparse(url)

    path = parsed.path.rstrip("/")

    # Normalize .html variants for comparison.
    if path.lower().endswith(".html"):
        path = path[:-5]

    return urlunparse((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        path,
        "",
        "",
        ""
    ))


def infer_pdf_title(job):

    description = job.get("description") or ""

    filename = Path(
        urlparse(job.get("source_url", "")).path
    ).stem

    # Prefer an explicit role in the PDF content.
    match = re.search(
        r"(?im)^\s*Role\s*:\s*(.+?)\s*$",
        description
    )

    if match:
        return match.group(1).strip()

    # Otherwise use the first meaningful document heading.
    lines = [
        line.strip()
        for line in description.splitlines()
        if line.strip()
    ]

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


def main():

    jobs = load_json(INPUT_FILE)

    normalized = []

    url_groups = defaultdict(list)

    content_groups = defaultdict(list)

    for index, original in enumerate(jobs, start=1):

        job = dict(original)

        # Recover PDF titles.
        if (
            job.get("source_type") == "PDF"
            and normalize_text(job.get("job_title")) == "pdf document"
        ):
            job["job_title"] = infer_pdf_title(job)

        job["record_id"] = f"CR-{index:05d}"

        job["normalized_title"] = normalize_text(
            job.get("job_title")
        )

        job["canonical_url"] = normalize_url(
            job.get("source_url")
        )

        job["opportunity_type"] = classify_opportunity(job)

        job["quality_issues"] = assess_quality(job)

        job["review_status"] = (
            "MANUAL_REVIEW"
            if (
                job["quality_issues"]
                or job["opportunity_type"] == "UNKNOWN"
                or job["opportunity_type"] == "TRAINING_PROGRAM"
            )
            else "PENDING_VERIFICATION"
        )

        job["is_duplicate"] = False

        job["duplicate_of"] = None

        normalized.append(job)

        if job["canonical_url"]:
            url_groups[job["canonical_url"]].append(job)

        # Content-based comparison within the same company.
        content = normalize_text(job.get("description"))

        if content:
            content_key = (
                normalize_text(job.get("company")),
                content
            )

            content_groups[content_key].append(job)

    # Mark duplicate records without deleting them.
    duplicate_groups = []

    for canonical_url, records in url_groups.items():

        if len(records) > 1:

            primary = records[0]

            duplicate_ids = []

            for duplicate in records[1:]:

                duplicate["is_duplicate"] = True

                duplicate["duplicate_of"] = primary["record_id"]

                duplicate_ids.append(duplicate["record_id"])

            duplicate_groups.append({
                "type": "CANONICAL_URL",
                "canonical_url": canonical_url,
                "primary_record": primary["record_id"],
                "duplicate_records": duplicate_ids
            })

    for (company, content), records in content_groups.items():

        if len(records) > 1:

            primary = records[0]

            duplicate_ids = []

            for duplicate in records[1:]:

                duplicate["is_duplicate"] = True

                duplicate["duplicate_of"] = primary["record_id"]

                duplicate_ids.append(duplicate["record_id"])

            duplicate_groups.append({
                "type": "IDENTICAL_CONTENT",
                "company": company,
                "primary_record": primary["record_id"],
                "duplicate_records": duplicate_ids
            })

    duplicate_report = {
        "total_duplicate_groups": len(duplicate_groups),
        "groups": duplicate_groups
    }

    save_json(OUTPUT_FILE, normalized)

    save_json(DUPLICATE_FILE, duplicate_report)

    print("\n========== NORMALIZATION REPORT ==========")

    print("Original records:", len(jobs))

    print("Normalized records:", len(normalized))

    print("\nOPPORTUNITY TYPES:")

    for category, count in Counter(
        job["opportunity_type"]
        for job in normalized
    ).items():

        print(f"{category}: {count}")

    print("\nREVIEW STATUS:")

    for status, count in Counter(
        job["review_status"]
        for job in normalized
    ).items():

        print(f"{status}: {count}")

    print(
        "\nDuplicate groups:",
        len(duplicate_groups)
    )

    print(
        "Duplicate records:",
        sum(job["is_duplicate"] for job in normalized)
    )

    print("\nNORMALIZED PDF TITLES:")

    for job in normalized:

        if job.get("source_type") == "PDF":
            print(
                job["record_id"],
                "|",
                job["job_title"]
            )

    print("\nSaved:", OUTPUT_FILE)

    print("Duplicate report:", DUPLICATE_FILE)

    print("===========================================")


if __name__ == "__main__":
    main()