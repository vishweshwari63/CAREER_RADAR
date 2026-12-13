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

def canonical_degree(value):

    degree = normalize(value)

    # Equivalent undergraduate engineering qualifications.
    equivalences = {
        "be": "engineering_bachelors",
        "btech": "engineering_bachelors"
    }

    return equivalences.get(degree, degree)


def degree_matches(candidate_degree, required_qualifications):

    candidate = canonical_degree(candidate_degree)

    required = {
        canonical_degree(item)
        for item in required_qualifications
    }

    # No extracted restriction means qualification is unknown,
    # not automatically unrestricted.
    if not required:
        return None

    return candidate in required
def branch_match_status(job_title, candidate_branch):

    branch_codes = {
        "CSE": r"\bCSE\b",
        "IT": r"\bIT\b",
        "ECE": r"\bECE\b",
        "EEE": r"\bEEE\b",
        "MECH": r"\bMECH\b|\bMECHANICAL\b",
        "CIVIL": r"\bCIVIL\b"
    }

    required = {
        code
        for code, pattern in branch_codes.items()
        if re.search(pattern, job_title, re.IGNORECASE)
    }

    if not required:
        return None

    candidate = candidate_branch.lower()

    candidate_codes = set()

    aliases = {
        "CSE": ["computer science", "cse"],
        "IT": ["information technology"],
        "ECE": ["electronics and communication", "ece"],
        "EEE": ["electrical and electronics", "eee"],
        "MECH": ["mechanical"],
        "CIVIL": ["civil engineering"]
    }

    for code, terms in aliases.items():
        if any(term in candidate for term in terms):
            candidate_codes.add(code)

    return bool(required.intersection(candidate_codes))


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

        # 3. Check academic qualification.

    required_qualifications = (
        job.get("required_qualifications") or []
    )

    candidate_degree = profile.get("degree", "")

    qualification_match = degree_matches(
        candidate_degree,
        required_qualifications
    )

    if qualification_match is False:

        result["candidate_match"] = "NOT_MATCHING"

        result["reasons"].append(
            "Candidate degree does not match extracted qualifications"
        )

        return result

    if qualification_match is None:

        result["candidate_match"] = "REVIEW_REQUIRED"

        result["reasons"].append(
            "Required qualifications could not be established"
        )

        return result
        
        
    branch_match = branch_match_status(
        job.get("job_title", ""),
        profile.get("branch", "")
    )

    result["branch_match"] = branch_match

    if branch_match is False:

        result["candidate_match"] = "NOT_MATCHING"

        result["reasons"].append(
            "Candidate branch does not match the specified branches"
        )

        return result
    # 4. Check eligibility and experience.

        # Check explicit experience requirements first.

    if (
        min_years is not None
        and min_years > candidate_experience
    ):

        result["candidate_match"] = "NOT_MATCHING"

        result["reasons"].append(
            f"Requires at least {min_years} years of experience"
        )

        return result

    # Internship-specific matching.

    if opportunity_type == "internship":

        if eligibility == "REVIEW_REQUIRED":

            result["candidate_match"] = "REVIEW_REQUIRED"

            result["reasons"].append(
                "Internship eligibility contains conflicting requirements"
            )

            return result

        if eligibility == "UNKNOWN":

            if qualification_match is True and branch_match is not False:

                result["candidate_match"] = "POTENTIAL_MATCH"

                result["reasons"].append(
                    "Degree and branch requirements match, "
                    "but internship eligibility needs verification"
                )

            else:

                result["candidate_match"] = "REVIEW_REQUIRED"

                result["reasons"].append(
                    "Internship qualification requirements need verification"
                )

            return result

    # Training programmes are separate from employment.

    if opportunity_type == "training_program":

        result["candidate_match"] = "POTENTIAL_MATCH"

        result["reasons"].append(
            "Training programme requires separate evaluation"
        )

        return result

    # Employment eligibility verification.

    if eligibility in ["UNKNOWN", "REVIEW_REQUIRED"]:

        result["candidate_match"] = "REVIEW_REQUIRED"

        result["reasons"].append(
            "Employment eligibility needs verification"
        )

        return result

    # Unknown academic qualifications cannot be assumed to match.

    if qualification_match is None:

        result["candidate_match"] = "REVIEW_REQUIRED"

        result["reasons"].append(
            "Required qualifications could not be established"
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