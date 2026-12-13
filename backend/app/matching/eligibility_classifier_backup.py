import json
import re

from pathlib import Path


INPUT_FILE = Path("data/extracted_job_content.json")
OUTPUT_FILE = Path("data/job_eligibility_results.json")


FRESHER_TITLE = re.compile(
    r"\bfreshers?\b|\bentry[- ]level\b",
    re.I
)

FRESHER_REQUIREMENT = re.compile(
    r"\bfreshers?\b|"
    r"\b0\s*[-–to]+\s*1\s*years?\b|"
    r"\bno experience required\b|"
    r"\bwithout prior experience\b",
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

    result = {
        "company": job["company"],
        "job_title": title,
        "source_url": job["source_url"],
        "eligibility": "UNKNOWN",
        "confidence": "LOW",
        "evidence": [],
        "review_required": True
    }

    if not description.strip():

        result["evidence"].append(
            "Job description unavailable"
        )

        return result

    # 1. Explicit fresher title
    if FRESHER_TITLE.search(title):

        result["eligibility"] = "FRESHER"
        result["confidence"] = "HIGH"

        result["evidence"].append(
            "Fresher eligibility explicitly mentioned in title"
        )

    # 2. Internship title
    elif INTERNSHIP_TITLE.search(title):

        result["eligibility"] = "INTERNSHIP"
        result["confidence"] = "HIGH"

        result["evidence"].append(
            "Internship explicitly mentioned in title"
        )

    # 3. Training title
    elif TRAINING_TITLE.search(title):

        result["eligibility"] = "TRAINING"
        result["confidence"] = "MEDIUM"

        result["evidence"].append(
            "Training-related title detected"
        )

    else:

        fresher_evidence = get_evidence(
            FRESHER_REQUIREMENT,
            description
        )

        experience_evidence = get_evidence(
            EXPLICIT_EXPERIENCE,
            description
        )

        # 4. Conflicting requirements
        if fresher_evidence and experience_evidence:

            result["eligibility"] = "REVIEW_REQUIRED"

            result["evidence"] = (
                fresher_evidence + experience_evidence
            )

        # 5. Explicit fresher requirement
        elif fresher_evidence:

            result["eligibility"] = "FRESHER"
            result["confidence"] = "MEDIUM"

            result["evidence"] = fresher_evidence

        # 6. Explicit professional experience requirement
        elif experience_evidence:

            result["eligibility"] = "EXPERIENCED"
            result["confidence"] = "MEDIUM"

            result["evidence"] = experience_evidence

        # 7. Senior titles need manual verification
        elif SENIOR_TITLE.search(title):

            result["eligibility"] = "REVIEW_REQUIRED"

            result["evidence"].append(
                "Senior or leadership title; "
                "experience requirement needs verification"
            )

        else:

            result["eligibility"] = "UNKNOWN"

            result["evidence"].append(
                "No reliable eligibility requirement found"
            )

    result["review_required"] = (
        result["eligibility"] in [
            "UNKNOWN",
            "REVIEW_REQUIRED"
        ]
        or result["confidence"] == "LOW"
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