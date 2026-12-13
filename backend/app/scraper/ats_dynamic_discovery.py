import asyncio
import html
import json
import re

from pathlib import Path
from urllib.parse import urlparse, urljoin, urlunparse

from playwright.async_api import async_playwright


BASE_DIR = Path(__file__).resolve().parents[3]

COMPANIES_FILE = BASE_DIR / "data" / "verified_companies.json"
ANALYSIS_FILE = BASE_DIR / "data" / "career_page_analysis.json"
STATIC_BOARDS_FILE = BASE_DIR / "data" / "verified_ats_boards.json"

OUTPUT_FILE = BASE_DIR / "data" / "dynamic_ats_candidates.json"

PAGE_TIMEOUT = 25000
WAIT_AFTER_LOAD = 3000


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


def load_json(path):

    if not path.exists():
        return []

    with open(path, encoding="utf-8") as file:
        return json.load(file)


def save_json(path, data):

    path.parent.mkdir(parents=True, exist_ok=True)

    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=4, ensure_ascii=False)


def normalize_url(url):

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


def detect_platform(url):

    for platform, pattern in ATS_PATTERNS.items():

        if re.search(pattern, url, re.IGNORECASE):
            return platform

    return None


def extract_identifier(platform, url):

    parsed = urlparse(url)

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

    return hostname.split(".")[0]


async def inspect_page(browser, company):

    name = company["name"]
    career_url = company["career_url"]

    page = await browser.new_page()
    discovered = set()

    try:

        response = await page.goto(
            career_url,
            wait_until="commit",
            timeout=PAGE_TIMEOUT
        )

        await page.wait_for_timeout(WAIT_AFTER_LOAD)

        if response and response.status >= 400:
            return {
                "company": name,
                "career_url": career_url,
                "status": "HTTP_ERROR",
                "http_status": response.status,
                "candidates": []
            }


        if response and response.status >= 400:

            return {
                "company": name,
                "career_url": career_url,
                "status": "HTTP_ERROR",
                "http_status": response.status,
                "candidates": []
            }

        # Allow JavaScript-rendered content to appear.
        await page.wait_for_timeout(WAIT_AFTER_LOAD)

        # Extract dynamically generated links and frames.
        elements = await page.locator(
            "a[href], iframe[src], frame[src], script[src]"
        ).evaluate_all("""
            elements => elements.map(element => ({
                tag: element.tagName,
                url: element.href || element.src
            }))
        """)

        for element in elements:

            url = element.get("url")

            if url:
                discovered.add(url)

        # Inspect rendered HTML for embedded ATS URLs.
        page_html = html.unescape(
            await page.content()
        )

        matches = re.findall(
            r'https?://[^\s"\'<>]+',
            page_html,
            re.IGNORECASE
        )

        for url in matches:

            discovered.add(
                url.rstrip("),;]}")
            )

        # Inspect dynamically rendered DOM attributes.
        dom_urls = await page.locator(
            "[data-url], [data-href], [data-src]"
        ).evaluate_all("""
            elements => elements.flatMap(element => [
                element.getAttribute('data-url'),
                element.getAttribute('data-href'),
                element.getAttribute('data-src')
            ]).filter(Boolean)
        """)

        for url in dom_urls:

            discovered.add(
                urljoin(career_url, url)
            )

        results = {}

        for url in discovered:

            normalized = normalize_url(url)

            if not normalized:
                continue

            platform = detect_platform(normalized)

            if not platform:
                continue

            identifier = extract_identifier(
                platform,
                normalized
            )

            if not identifier:
                continue

            key = (platform, identifier)

            results[key] = {
                "platform": platform,
                "url": normalized,
                "board_identifier": identifier,
                "evidence_type": "DYNAMIC_PAGE_REFERENCE"
            }

        return {
            "company": name,
            "career_url": career_url,
            "status": "SUCCESS",
            "candidates": list(results.values())
        }

    except Exception as error:

        return {
            "company": name,
            "career_url": career_url,
            "status": "FAILED",
            "error": str(error),
            "candidates": []
        }

    finally:

        await page.close()


async def main():

    companies = load_json(COMPANIES_FILE)

    previous_analysis = load_json(ANALYSIS_FILE)

    static_boards = load_json(STATIC_BOARDS_FILE)

    analysis_map = {
        item.get("company"): item
        for item in previous_analysis
    }

    # Skip companies whose ATS boards have already
    # been identified by static discovery.
    known_companies = {
        board.get("company")
        for board in static_boards
    }

    targets = []

    for company in companies:

        name = company.get("name")

        analysis = analysis_map.get(name, {})

        career_url = (
            company.get("career_url")
            or analysis.get("career_url")
        )

        if not career_url:
            continue

        if name in known_companies:
            continue

        targets.append({
            "name": name,
            "career_url": career_url
        })

    results = []

    async with async_playwright() as playwright:

        browser = await playwright.chromium.launch(
            headless=True
        )

        for company in targets:

            result = await inspect_page(
                browser,
                company
            )

            results.append(result)

            print(
                f"{result['company']}: "
                f"{result['status']} | "
                f"ATS candidates: "
                f"{len(result['candidates'])}"
            )

            # Be polite to career-page servers.
            await asyncio.sleep(2)

        await browser.close()

    # Build company-to-board mapping.
    boards = []

    for result in results:

        for candidate in result["candidates"]:

            boards.append({
                "company": result["company"],
                "ats_platform": candidate["platform"],
                "board_url": candidate["url"],
                "board_identifier": candidate["board_identifier"],
                "evidence_type": candidate["evidence_type"],
                "verification_status": "DETECTED_NOT_YET_API_VERIFIED"
            })

    # Deduplicate.
    unique = {}

    for board in boards:

        key = (
            board["company"],
            board["ats_platform"],
            board["board_identifier"]
        )

        unique[key] = board

    boards = list(unique.values())

    save_json(OUTPUT_FILE, boards)

    platform_counts = {}

    for board in boards:

        platform = board["ats_platform"]

        platform_counts[platform] = (
            platform_counts.get(platform, 0) + 1
        )

    print("\n========== DYNAMIC ATS DISCOVERY ==========")

    print("Career pages inspected:", len(results))

    print("Unique ATS boards:", len(boards))

    print("\nDetected platforms:")

    for platform, count in sorted(platform_counts.items()):
        print(f"{platform}: {count}")

    print("\nSaved:", OUTPUT_FILE)

    print("===========================================")


if __name__ == "__main__":
    asyncio.run(main())