import json
import re

from pathlib import Path

from backend.app.scraper.job_content_extractor import extract_experience_range


INPUT_FILE = Path("data/extracted_job_content.json")
OUTPUT_FILE = Path("data/job_eligibility_results.json")


FRESHER_TITLE = re.compile(
    r"\bfreshers?\b|\bentry[- ]level\b",
    re.I
)

FRESHER_REQUIREMENT = re.compile(
    r"\bfreshers?\b|"
    r"\bentry[- ]level\b|"
    r"\b0\s*(?:-|–|—|to)\s*1\s*(?:years?|yrs?)\b|"
    r"\bno experience required\b|"
    r"\bwithout prior experience\b|"
    r"\bno prior experience\b",
    re.I
)

INTERNSHIP_TITLE = re.compile(
    r"\binternship\b|\bintern\b",
    re.I
)

TRAINING_TITLE = re.compile(
    r"\btraining\b|\bplacement programme\b",
    re.I
)

EXPLICIT_EXPERIENCE = re.compile(
    r"\b(?:minimum|at least|required|requires|must have)"
    r"\s+(?:of\s+)?\d+\+?\s*years?"
    r"\s+(?:of\s+)?(?:relevant\s+|professional\s+|work\s+)?experience\b|"
    r"\b\d+\+?\s*years?\s+of\s+"
    r"(?:relevant\s+|professional\s+|work\s+)?experience"
    r"\s+(?:required|needed|in)\b",
    re.I
)

SENIOR_TITLE = re.compile(
    r"\bsenior\b|\blead\b|\barchitect\b|"
    r"\bmanager\b|\bhead\b",
    re.I
)


def get_evidence(pattern, text):

    matches = []

    for match in pattern.finditer(text):

        start = max(0, match.start() - 100)
        end = min(len(text), match.end() + 120)

        matches.append(
            text[start:end].strip()
        )

    return matches[:5]

def classify_job(job):

    title = job.get("job_title") or ""
    description = job.get("description") or ""

    min_years = job.get("experience_min_years")
    max_years = job.get("experience_max_years")

    if min_years is None and max_years is None:
        experience = extract_experience_range(description)
        min_years = experience["min_years"]
        max_years = experience["max_years"]

    opportunity_type = (
        job.get("opportunity_type") or "unknown"
    ).lower()

    graduation_years = job.get("graduation_years") or []
    qualifications = job.get("required_qualifications") or []

    fresher_evidence = get_evidence(
        FRESHER_REQUIREMENT, description
    )

    experience_evidence = get_evidence(
        EXPLICIT_EXPERIENCE, description
    )

    result = {
        "company": job.get("company"),
        "job_title": title,
        "source_url": job.get("source_url"),
        "opportunity_type": opportunity_type,
        "experience_min_years": min_years,
        "experience_max_years": max_years,
        "graduation_years": graduation_years,
        "required_qualifications": qualifications,
        "eligibility": "UNKNOWN",
        "confidence": "LOW",
        "evidence": [],
        "review_required": True
    }

    # 1. Reject generic career-information pages
    # as confirmed job opportunities.
    if opportunity_type == "unknown":

        result["eligibility"] = "UNKNOWN"

        result["evidence"].append(
            "Not identified as a specific employment, "
            "internship, or training opportunity"
        )

    # 2. Evaluate experience requirements.
    elif min_years is not None:

        # Conflicting fresher and experience requirements.
        if min_years >= 1 and fresher_evidence:

            result["eligibility"] = "REVIEW_REQUIRED"

            result["evidence"] = (
                experience_evidence + fresher_evidence
            )

        elif min_years == 0 and (
            max_years is None or max_years <= 1
        ):

            result["eligibility"] = "FRESHER"
            result["confidence"] = "HIGH"

            result["evidence"].append(
                "Experience requirement is 0–1 years"
            )

        elif min_years >= 1:

            result["eligibility"] = "EXPERIENCED"
            result["confidence"] = "HIGH"

            result["evidence"].append(
                f"Required experience: {min_years}–"
                f"{max_years if max_years is not None else 'more'} years"
            )

        else:

            result["eligibility"] = "REVIEW_REQUIRED"

            result["evidence"].append(
                "Experience requirement needs manual verification"
            )

    # 3. Explicit fresher title or description.
    elif (
        FRESHER_TITLE.search(title)
        or fresher_evidence
    ):

        result["eligibility"] = "FRESHER"
        result["confidence"] = "MEDIUM"

        result["evidence"] = fresher_evidence or [
            "Fresher eligibility explicitly mentioned in title"
        ]

    # 4. Explicit experience requirement that could
    # not be converted into a numeric range.
    elif experience_evidence:

        result["eligibility"] = "REVIEW_REQUIRED"
        result["evidence"] = experience_evidence

    # 5. Senior positions.
    elif SENIOR_TITLE.search(title):

        result["eligibility"] = "REVIEW_REQUIRED"

        result["evidence"].append(
            "Senior or leadership position requires verification"
        )

    else:

        result["eligibility"] = "UNKNOWN"

        result["evidence"].append(
            "No reliable eligibility requirement found"
        )

    # 6. Graduation-year restrictions require a
    # separate candidate eligibility review.
    if graduation_years:

        result["evidence"].append(
            "Specific graduation-year restriction detected: "
            + ", ".join(graduation_years)
        )

    result["review_required"] = (
        result["eligibility"] in [
            "UNKNOWN",
            "REVIEW_REQUIRED"
        ]
        or result["confidence"] == "LOW"
        or bool(graduation_years)
    )

    return result


def main():

    with open(INPUT_FILE, encoding="utf-8") as file:
        jobs = json.load(file)

    results = [
        classify_job(job)
        for job in jobs
    ]

    OUTPUT_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with open(
        OUTPUT_FILE,
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            results,
            file,
            indent=4,
            ensure_ascii=False
        )

    print("\n========== IMPROVED ELIGIBILITY INTELLIGENCE ==========")

    categories = [
        "FRESHER",
        "EXPERIENCED",
        "INTERNSHIP",
        "TRAINING",
        "UNKNOWN",
        "REVIEW_REQUIRED"
    ]

    for category in categories:

        count = sum(
            item["eligibility"] == category
            for item in results
        )

        print(f"{category}: {count}")

    print(
        "\nManual review required:",
        sum(item["review_required"] for item in results)
    )

    print("\nFRESHER OPPORTUNITIES:")

    for item in results:

        if item["eligibility"] == "FRESHER":

            print(
                item["company"],
                "|",
                item["job_title"]
            )

    print("\nSaved to:", OUTPUT_FILE)


if __name__ == "__main__":
    main()