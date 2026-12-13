import re
from urllib.parse import urlparse


ATS_PATTERNS = {
    "Greenhouse": [
        r"boards\.greenhouse\.io",
        r"boards\.eu\.greenhouse\.io",
        r"job-boards\.greenhouse\.io",
        r"greenhouse\.io/embed/job_board"
    ],
    "Lever": [
        r"jobs\.lever\.co",
        r"jobs\.eu\.lever\.co",
        r"api\.lever\.co"
    ],
    "Ashby": [
        r"jobs\.ashbyhq\.com",
        r"ashbyhq\.com"
    ],
    "Workday": [
        r"myworkdayjobs\.com",
        r"myworkdaysite\.com",
        r"wd\d+\.myworkdayjobs\.com",
        r"workday\.com"
    ],
    "Darwinbox": [
        r"darwinbox\.in",
        r"darwinbox\.com"
    ],
    "Zoho Recruit": [
        r"zohorecruit\.com",
        r"zohorecruit\.in"
    ],
    "Keka": [
        r"\.keka\.com"
    ],
    "Freshteam": [
        r"\.freshteam\.com"
    ],
    "Jobvite": [
        r"jobs\.jobvite\.com",
        r"jobvite\.com"
    ],
    "SmartRecruiters": [
        r"jobs\.smartrecruiters\.com",
        r"api\.smartrecruiters\.com"
    ],
    "Recruitee": [
        r"\.recruitee\.com",
        r"careers\.recruitee\.com"
    ],
    "Workable": [
        r"apply\.workable\.com",
        r"jobs\.workable\.com"
    ],
    "BambooHR": [
        r"\.bamboohr\.com",
        r"bamboohr\.com/careers"
    ],
    "iCIMS": [
        r"\.icims\.com",
        r"careers-.*\.icims\.com",
        r"jibe",
    ],
    "RippleHire": [
        r"\.ripplehire\.com",
    ],
    "Oracle Recruiting": [
        r"oraclecloud\.com/hcmUI",
        r"oracle\.com/talent"
    ],
    "SAP SuccessFactors": [
        r"successfactors\.com",
        r"successfactors\.eu",
        r"career\d+\.successfactors\.eu"
    ]
}


def detect_ats_platform(url="", text=""):
    """
    Identify ATS platform using URL and associated text.
    Returns platform name or Custom.
    """

    content = f"{url} {text}".lower()

    for platform, patterns in ATS_PATTERNS.items():
        for pattern in patterns:
            if re.search(pattern, content, re.IGNORECASE):
                return platform

    return "Custom"


def analyze_ats_links(ats_links):
    """
    Analyze a list of discovered career links.
    """

    results = []

    for link in ats_links:

        url = link.get("url", "")

        platform = detect_ats_platform(
            url=url,
            text=link.get("link_text", "")
        )

        results.append({
            "platform": platform,
            "url": url,
            "link_text": link.get("link_text", "")
        })

    return results


def get_ats_domain(url):
    """
    Extract domain from a URL.
    """

    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return ""


if __name__ == "__main__":

    import json
    from pathlib import Path
    from collections import Counter

    input_file = Path("data/career_page_analysis.json")

    with open(input_file, "r", encoding="utf-8") as file:
        companies = json.load(file)

    platform_counts = Counter()
    detected_companies = []

    for company in companies:

        links = company.get("ats_links", [])

        results = analyze_ats_links(links)

        platforms = sorted({
            item["platform"]
            for item in results
            if item["platform"] != "Custom"
        })

        if platforms:
            detected_companies.append({
                "company": company.get("company"),
                "platforms": platforms,
                "ats_links": results
            })

            platform_counts.update(platforms)

    print("\n========== ATS DETECTION REPORT ==========")

    print("Companies inspected:", len(companies))
    print("Companies with recognized ATS links:", len(detected_companies))

    print("\nATS PLATFORM COUNTS:")

    for platform, count in platform_counts.most_common():
        print(f"{platform}: {count}")

    print("\nDETECTED COMPANIES:")

    for company in detected_companies:
        print(
            company["company"],
            "->",
            ", ".join(company["platforms"])
        )

    output_file = Path("data/ats_detection_results.json")

    with open(output_file, "w", encoding="utf-8") as file:
        json.dump(detected_companies, file, indent=4, ensure_ascii=False)

    print("\nSaved to:", output_file)
# ==========================================
# JOB BOARD SOURCE DETECTION
# ==========================================

JOB_BOARD_PATTERNS = {
    "Naukri": [
        r"naukri\.com"
    ],
    "LinkedIn": [
        r"linkedin\.com/jobs",
        r"linkedin\.com/job"
    ],
    "Indeed": [
        r"indeed\.com",
        r"indeed\.co\.in"
    ]
}


def detect_job_source(url):
    """
    Identify the source of a job posting.
    This is separate from ATS detection.
    """

    if not url:
        return "Unknown"

    for platform, patterns in JOB_BOARD_PATTERNS.items():

        for pattern in patterns:

            if re.search(pattern, url, re.IGNORECASE):
                return platform

    return "Company Career Page"


def classify_job_origin(url):
    """
    Return the source category and platform.
    """

    ats_platform = detect_ats_platform(url)

    if ats_platform != "Custom":
        return {
            "source_type": "ATS",
            "source_platform": ats_platform
        }

    job_board = detect_job_source(url)

    if job_board != "Company Career Page":
        return {
            "source_type": "JOB_BOARD",
            "source_platform": job_board
        }

    return {
        "source_type": "CAREER_PAGE",
        "source_platform": "Company Career Page"
    }