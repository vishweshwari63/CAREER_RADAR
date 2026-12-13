import json
from pathlib import Path
from urllib.parse import urlparse, urldefrag


INPUT_FILE = Path("data/job_link_discovery.json")
OUTPUT_FILE = Path("data/job_candidates.json")

IGNORE_TEXT = {
    "industry",
    "products",
    "solutions",
    "integrations",
    "company",
    "careers",
    "career",
    "skip to content",
    "menu",
    "read more",
    "view more",
    "back to top",
    "to the top",
}

JOB_KEYWORDS = [
    "developer",
    "engineer",
    "designer",
    "analyst",
    "consultant",
    "intern",
    "internship",
    "apprentice",
    "trainee",
    "testing",
    "qa",
    "software",
    "full stack",
    "frontend",
    "backend",
    "react",
    "java",
    "python",
    "fresher",
    "accountant",
    "accounts",
    "finance",
    "banking",
    "audit",
    "hr",
    "recruiter",
    "talent",
    "sales",
    "marketing",
    "business development",
    "operations",
    "logistics",
    "supply chain",
    "procurement",
    "manufacturing",
    "production",
    "embedded",
    "nurse",
    "doctor",
    "pharmacist",
    "clinical",
    "healthcare",
    "legal",
    "compliance",
    "teacher",
    "lecturer",
    "hospitality",
    "support",
    "manager",
    "executive",
    "associate",
    "officer",
    "coordinator",
    "director",
    "lead",
    "specialist",
    "technician",
    "supervisor",
    "job description",
    "apply",
    "opening",
    "vacancy",
]

JOB_PATHS = [
    "/job/",
    "/jobs/",
    "/career/",
    "/careers/",
    "/internship",
    "/internships",
    "/apprenticeship",
    "/position/",
    "/positions/",
    "/opening/",
    "/openings/",
    "/vacancy/",
    "/vacancies/",
    "/hiring/",
]


def is_job_candidate(link, career_url):

    text = link.get("text", "").strip().lower()
    url = link.get("url", "").strip()

    if not url:
        return False

    if url.startswith("mailto:"):
        return False

    if text in IGNORE_TEXT:
        return False

    if any(word in text for word in IGNORE_TEXT):
        if len(text) < 20:
            return False

    clean_url = urldefrag(url)[0]

    if clean_url == urldefrag(career_url)[0]:
        return False

    parsed = urlparse(clean_url)
    path = parsed.path.lower()
    if path.endswith((".xml", ".rss", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".css", ".js")):
        return False

    keyword_match = any(
        keyword in text for keyword in JOB_KEYWORDS
    )

    path_match = any(
        job_path in path for job_path in JOB_PATHS
    )

    return keyword_match or path_match


def main():

    with open(INPUT_FILE, encoding="utf-8") as file:
        companies = json.load(file)

    candidates = []
    seen_urls = set()

    for company in companies:

        for link in company.get("job_links", []):

            if not is_job_candidate(
                link,
                company.get("career_url", "")
            ):
                continue

            clean_url = urldefrag(link["url"])[0]

            if clean_url in seen_urls:
                continue

            seen_urls.add(clean_url)

            candidates.append({
                "company": company["company"],
                "career_url": company["career_url"],
                "job_title_or_link_text": link.get("text"),
                "job_url": clean_url,
                "location": link.get("location"),
                "verification_status": "pending",
                "experience_level": link.get("experience") or "unknown",
            })

    OUTPUT_FILE.parent.mkdir(exist_ok=True)

    with open(OUTPUT_FILE, "w", encoding="utf-8") as file:
        json.dump(
            candidates,
            file,
            indent=4,
            ensure_ascii=False
        )

    print("\n========== JOB CANDIDATE EXTRACTION ==========")
    print("Unique candidate links:", len(candidates))
    print("Saved to:", OUTPUT_FILE)

    print("\nDISCOVERED CANDIDATES:")

    for candidate in candidates:
        print(
            candidate["company"],
            "|",
            candidate["job_title_or_link_text"],
            "|",
            candidate["job_url"]
        )


if __name__ == "__main__":
    main()