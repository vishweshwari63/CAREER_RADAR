import asyncio
import html
import json
import re

from pathlib import Path
from urllib.parse import urlparse, urljoin, urlunparse

import httpx
from bs4 import BeautifulSoup


BASE_DIR = Path(__file__).resolve().parents[3]

COMPANIES_FILE = BASE_DIR / "data" / "verified_companies.json"
ANALYSIS_FILE = BASE_DIR / "data" / "career_page_analysis.json"
OUTPUT_FILE = BASE_DIR / "data" / "verified_ats_boards.json"


ATS_PATTERNS = {
    "Greenhouse": r"(?:boards(?:\.eu)?|job-boards)\.greenhouse\.io",
    "Lever": r"jobs\.(?:eu\.)?lever\.co",
    "Ashby": r"jobs\.ashbyhq\.com",
    "Workday": r"[\w-]+\.wd\d+\.(?:myworkdayjobs|myworkdaysite)\.com",
    "Darwinbox": r"[\w-]+\.darwinbox\.(?:in|com)",
    "Zoho Recruit": r"[\w-]+\.zohorecruit\.(?:com|in)",
    "Keka": r"[\w-]+\.keka\.com",
    "Freshteam": r"[\w-]+\.freshteam\.com",
    "Jobvite": r"jobs\.jobvite\.com",
    "SmartRecruiters": r"jobs\.smartrecruiters\.com",
    "Recruitee": r"[\w-]+\.recruitee\.com",
    "Workable": r"(?:apply|jobs)\.workable\.com",
    "BambooHR": r"[\w-]+\.bamboohr\.com",
    "iCIMS": r"[\w-]+\.icims\.com",
    "Oracle Recruiting": r"[\w-]+\.fa\.oraclecloud\.com",
    "SAP SuccessFactors": r"[\w-]+\.successfactors\.(?:com|eu)",
}


# --------------------------------------------------
# ATS PLATFORM DETECTION
# --------------------------------------------------

def detect_platform(url):

    for platform, pattern in ATS_PATTERNS.items():

        if re.search(pattern, url, re.IGNORECASE):
            return platform

    return None


# --------------------------------------------------
# BOARD IDENTIFIER EXTRACTION
# --------------------------------------------------

def extract_board_identifier(platform, url):

    parsed = urlparse(html.unescape(url.strip()))

    parts = [
        part for part in parsed.path.split("/")
        if part
    ]

    hostname = parsed.hostname or ""

    if platform in ["Greenhouse", "Lever", "Ashby"]:
        return parts[0] if parts else None

    if platform == "Workday":
        return parts[-1] if parts else None

    if platform == "SmartRecruiters":
        return parts[0] if parts else None

    if platform == "Workable":
        return parts[0] if parts else None

    if platform in [
        "Recruitee",
        "BambooHR",
        "iCIMS",
        "Oracle Recruiting",
        "SAP SuccessFactors"
    ]:
        return hostname.split(".")[0]

    return hostname


# --------------------------------------------------
# URL NORMALIZATION
# --------------------------------------------------

def normalize_ats_url(url):

    url = html.unescape(url.strip())

    parsed = urlparse(url)

    if parsed.scheme.lower() not in ["http", "https"]:
        return None

    if not parsed.netloc:
        return None

    return urlunparse((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        parsed.path.rstrip("/"),
        "",
        "",
        ""
    ))


# --------------------------------------------------
# JSON HELPERS
# --------------------------------------------------

def load_json(path):

    if not path.exists():
        return []

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def save_json(path, data):

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with open(path, "w", encoding="utf-8") as file:

        json.dump(
            data,
            file,
            indent=4,
            ensure_ascii=False
        )


# --------------------------------------------------
# PREVIOUS ATS LINKS
# --------------------------------------------------

def get_existing_ats_links(company):

    links = []

    for item in company.get("ats_links", []):

        if isinstance(item, dict):

            url = item.get("url")

        elif isinstance(item, str):

            url = item

        else:

            url = None

        if url:
            links.append(url)

    return links


# --------------------------------------------------
# EXTRACT URL REFERENCES
# --------------------------------------------------

def extract_urls_from_page(page_html, soup, career_url):

    candidates = set()

    # Links
    for tag in soup.find_all("a", href=True):

        url = urljoin(
            career_url,
            html.unescape(tag["href"])
        )

        candidates.add(url)

    # Frames
    for tag in soup.find_all(
        ["iframe", "frame"],
        src=True
    ):

        url = urljoin(
            career_url,
            html.unescape(tag["src"])
        )

        candidates.add(url)

    # Scripts
    for tag in soup.find_all("script", src=True):

        url = urljoin(
            career_url,
            html.unescape(tag["src"])
        )

        candidates.add(url)

    # Absolute URLs embedded in HTML
    matches = re.findall(
        r'https?://[^\s"\'<>]+',
        page_html,
        re.IGNORECASE
    )

    for url in matches:

        url = url.rstrip("),;]}")

        candidates.add(url)

    # Data attributes
    for tag in soup.find_all(True):

        for attribute, value in tag.attrs.items():

            if not attribute.startswith("data-"):
                continue

            values = (
                value if isinstance(value, list)
                else [value]
            )

            for item in values:

                if not isinstance(item, str):
                    continue

                if item.startswith("http"):
                    candidates.add(
                        html.unescape(item)
                    )

                elif item.startswith("/"):
                    candidates.add(
                        urljoin(career_url, item)
                    )

    # Meta references
    for tag in soup.find_all("meta"):

        content = tag.get("content", "")

        if content.startswith("http"):
            candidates.add(
                html.unescape(content)
            )

    return candidates


# --------------------------------------------------
# CAREER PAGE INSPECTION
# --------------------------------------------------

async def inspect_career_page(client, company):

    name = company.get("name")

    career_url = company.get("career_url")

    if not career_url:

        return {
            "company": name,
            "status": "NO_CAREER_PAGE",
            "ats_candidates": []
        }

    try:

        response = await client.get(career_url)

        response.raise_for_status()

        page_html = html.unescape(response.text)

        soup = BeautifulSoup(
            page_html,
            "html.parser"
        )

        candidates = extract_urls_from_page(
            page_html,
            soup,
            career_url
        )

        detected = []

        for url in candidates:

            normalized_url = normalize_ats_url(url)

            if not normalized_url:
                continue

            platform = detect_platform(
                normalized_url
            )

            if not platform:
                continue

            identifier = extract_board_identifier(
                platform,
                normalized_url
            )

            if not identifier:
                continue

            detected.append({

                "platform": platform,

                "url": normalized_url,

                "board_identifier": identifier,

                "evidence_type": "CAREER_PAGE_REFERENCE"

            })

        return {

            "company": name,

            "career_url": career_url,

            "status": "SUCCESS",

            "ats_candidates": detected

        }

    except Exception as error:

        return {

            "company": name,

            "career_url": career_url,

            "status": "FAILED",

            "error": str(error),

            "ats_candidates": []

        }


# --------------------------------------------------
# MAIN DISCOVERY ENGINE
# --------------------------------------------------

async def main():

    companies = load_json(COMPANIES_FILE)

    previous_analysis = load_json(ANALYSIS_FILE)

    analysis_map = {

        item.get("company"): item

        for item in previous_analysis

    }

    results = []

    headers = {

        "User-Agent": "CareerRadar/1.0",

        "Accept": "text/html,application/xhtml+xml"

    }

    async with httpx.AsyncClient(

        timeout=25,

        follow_redirects=True,

        headers=headers

    ) as client:

        for company in companies:

            name = company.get("name")

            analysis = analysis_map.get(name, {})

            career_url = (

                company.get("career_url")

                or analysis.get("career_url")

            )

            company_data = {

                **company,

                "career_url": career_url

            }

            result = await inspect_career_page(

                client,

                company_data

            )

            # Preserve previously discovered ATS links
            existing_links = get_existing_ats_links(
                analysis
            )

            for url in existing_links:

                url = normalize_ats_url(url)

                if not url:
                    continue

                platform = detect_platform(url)

                if not platform:
                    continue

                result["ats_candidates"].append({

                    "platform": platform,

                    "url": url,

                    "board_identifier": extract_board_identifier(
                        platform,
                        url
                    ),

                    "evidence_type": "PREVIOUS_ANALYSIS"

                })

            # Deduplicate by platform and board
            unique = {}

            for item in result["ats_candidates"]:

                key = (

                    item["platform"],

                    item["board_identifier"]

                )

                if key not in unique:

                    unique[key] = item

            result["ats_candidates"] = list(
                unique.values()
            )

            results.append(result)

            print(

                f"{name}: "

                f"{result['status']} | "

                f"ATS candidates: "

                f"{len(result['ats_candidates'])}"

            )

            await asyncio.sleep(1)

    # --------------------------------------------------
    # BUILD BOARD MAPPING
    # --------------------------------------------------

    boards = []

    for result in results:

        for candidate in result["ats_candidates"]:

            boards.append({

                "company": result["company"],

                "ats_platform": candidate["platform"],

                "board_url": candidate["url"],

                "board_identifier": candidate["board_identifier"],

                "evidence_type": candidate["evidence_type"],

                "verification_status": (
                    "DETECTED_NOT_YET_API_VERIFIED"
                )

            })

    # Final deduplication
    final_boards = {}

    for board in boards:

        key = (

            board["company"],

            board["ats_platform"],

            board["board_identifier"]

        )

        final_boards[key] = board

    boards = list(final_boards.values())

    save_json(
        OUTPUT_FILE,
        boards
    )

    # --------------------------------------------------
    # SUMMARY
    # --------------------------------------------------

    platforms = {}

    for board in boards:

        platform = board["ats_platform"]

        platforms[platform] = (
            platforms.get(platform, 0) + 1
        )

    print("\n========== ATS DISCOVERY SUMMARY ==========")

    print("Companies inspected:", len(results))

    print("ATS board candidates:", len(boards))

    print("\nDetected platforms:")

    for platform, count in sorted(platforms.items()):

        print(f"{platform}: {count}")

    print("\nSaved:", OUTPUT_FILE)

    print("===========================================")


if __name__ == "__main__":

    asyncio.run(main())