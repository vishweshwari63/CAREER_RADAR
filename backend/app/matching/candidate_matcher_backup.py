import json
import re

from pathlib import Path
from collections import Counter


PROFILE_FILE = Path("data/candidate_profile.json")
JOBS_FILE = Path("data/extracted_job_content.json")
ELIGIBILITY_FILE = Path("data/job_eligibility_results.json")
OUTPUT_FILE = Path("data/candidate_match_results.json")


def normalize(value):
    return re.sub(
        r"[^a-z0-9+#]",
        "",
        str(value).lower()
    )


def normalize_url(url):
    return (url or "").strip().lower().rstrip("/")


def get_years(values):
    years = set()

    for value in values or []:
        years.update(
            int(year)
            for year in re.findall(r"\b20\d{2}\b", str(value))
        )

    return years


def get_skill_matches(required_skills, candidate_skills):

    required = {
        normalize(skill)
        for skill in required_skills
    }

    candidate = {
        normalize(skill)
        for skill in candidate_skills
    }

    matched = required.intersection(candidate)

    return {
        "matched": sorted(matched),
        "missing": sorted(required - matched),
        "score": (
            round(len(matched) / len(required) * 100)
            if required else None
        )
    }


def match_job(job, extracted, profile):

    candidate_year = int(profile["graduation_year"])
    candidate_experience = float(profile["experience_years"])

    eligibility = job["eligibility"]
    opportunity_type = job.get("opportunity_type", "unknown")

    min_years = job.get("experience_min_years")
    max_years = job.get("experience_max_years")

    graduation_years = get_years(
        job.get("graduation_years")
    )

    preferred_locations = [
        location.lower()
        for location in profile.get("preferred_locations", [])
    ]

    candidate_skills = profile.get("skills", [])

    required_skills = (
        extracted.get("skills_required")
        or extracted.get("technologies")
        or []
    )

    skill_result = get_skill_matches(
        required_skills,
        candidate_skills
    )

    location = extracted.get("location") or ""

    result = {
        "company": job["company"],
        "job_title": job["job_title"],
        "source_url": job["source_url"],
        "opportunity_type": opportunity_type,
        "eligibility": eligibility,
        "candidate_match": "REVIEW_REQUIRED",
        "candidate_graduation_year": candidate_year,
        "experience_min_years": min_years,
        "experience_max_years": max_years,
        "accepted_graduation_years": sorted(graduation_years),
        "location": location,
        "preferred_location_match": False,
        "matching_skills": skill_result["matched"],
        "missing_skills": skill_result["missing"],
        "skill_match_score": skill_result["score"],
        "reasons": []
    }

    # 1. Exclude generic career information pages.

    if opportunity_type == "unknown":

        result["candidate_match"] = "REVIEW_REQUIRED"

        result["reasons"].append(
            "Not confirmed as a specific job or opportunity"
        )

        return result

    # 2. Verify graduation-year restrictions.

    if graduation_years and candidate_year not in graduation_years:

        # Conflicting fresher requirements need manual review.
        if eligibility == "REVIEW_REQUIRED":

            result["candidate_match"] = "REVIEW_REQUIRED"

            result["reasons"].append(
                "Graduation restriction conflicts with other eligibility evidence"
            )

        else:

            result["candidate_match"] = "NOT_MATCHING"

            result["reasons"].append(
                f"Accepts graduation years "
                f"{sorted(graduation_years)}, "
                f"but candidate graduated in {candidate_year}"
            )

        return result

    # 3. Check academic qualification.

    required_qualifications = [
        normalize(item)
        for item in job.get("required_qualifications", [])
    ]

    candidate_degree = normalize(profile.get("degree", ""))

    if (
        required_qualifications
        and candidate_degree not in required_qualifications
    ):

        result["candidate_match"] = "NOT_MATCHING"

        result["reasons"].append(
            "Candidate degree does not match extracted qualifications"
        )

        return result

    # 4. Check eligibility and experience.

    if eligibility in ["UNKNOWN", "REVIEW_REQUIRED"]:

        result["candidate_match"] = "REVIEW_REQUIRED"

        result["reasons"].append(
            "Job eligibility needs verification"
        )

        return result

    if (
        min_years is not None
        and min_years > candidate_experience
    ):

        result["candidate_match"] = "NOT_MATCHING"

        result["reasons"].append(
            f"Requires at least {min_years} years of experience; "
            f"candidate has {candidate_experience}"
        )

        return result

    # 5. Check preferred location.

    location_lower = location.lower()

    location_match = (
        any(
            preferred in location_lower
            for preferred in preferred_locations
        )
        or any(
            term in location_lower
            for term in ["remote", "work from home", "hybrid"]
        )
    )

    result["preferred_location_match"] = location_match

    # 6. Training programmes are not confirmed employment.

    if opportunity_type == "training_program":

        result["candidate_match"] = "POTENTIAL_MATCH"

        result["reasons"].append(
            "Training programme rather than confirmed employment"
        )

        return result

    # 7. Evaluate skills.

    if skill_result["score"] is None:

        result["candidate_match"] = "POTENTIAL_MATCH"

        result["reasons"].append(
            "Job skills are unavailable for comparison"
        )

    elif skill_result["score"] >= 50:

        result["candidate_match"] = "MATCH"

        result["reasons"].append(
            "Candidate meets the extracted experience, "
            "graduation and qualification requirements"
        )

    else:

        result["candidate_match"] = "POTENTIAL_MATCH"

        result["reasons"].append(
            "Some required skills may need additional preparation"
        )

    # 8. Location outside preferred cities.

    if not location_match and location:

        if result["candidate_match"] == "MATCH":
            result["candidate_match"] = "POTENTIAL_MATCH"

        result["reasons"].append(
            "Job location is outside preferred locations"
        )

    return result


def main():

    with open(PROFILE_FILE, encoding="utf-8") as f:
        profile = json.load(f)

    with open(JOBS_FILE, encoding="utf-8") as f:
        extracted_jobs = json.load(f)

    with open(ELIGIBILITY_FILE, encoding="utf-8") as f:
        classified_jobs = json.load(f)

    extracted_lookup = {
        normalize_url(job.get("source_url")): job
        for job in extracted_jobs
    }

    results = []

    for job in classified_jobs:

        source = extracted_lookup.get(
            normalize_url(job.get("source_url")),
            {}
        )

        results.append(
            match_job(job, source, profile)
        )

    OUTPUT_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:

        json.dump(
            results,
            f,
            indent=4,
            ensure_ascii=False
        )

    print("\n========== CAREERRADAR CANDIDATE MATCHING ==========")

    counts = Counter(
        item["candidate_match"]
        for item in results
    )

    for category in [
        "MATCH",
        "POTENTIAL_MATCH",
        "NOT_MATCHING",
        "REVIEW_REQUIRED"
    ]:

        print(
            f"{category}: {counts.get(category, 0)}"
        )

    print("\nPOTENTIAL JOB MATCHES:")

    for item in results:

        if item["candidate_match"] in [
            "MATCH",
            "POTENTIAL_MATCH"
        ]:

            print(
                item["company"],
                "|",
                item["job_title"],
                "|",
                item["candidate_match"],
                "| Skills:",
                item["skill_match_score"]
            )

    print("\nSaved to:", OUTPUT_FILE)


if __name__ == "__main__":
    main()