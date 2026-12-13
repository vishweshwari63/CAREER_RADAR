import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from backend.app.core.database import SessionLocal
from backend.app.models.models import ScanHistory


CAREER_PATHS = [
    "/careers",
    "/career",
    "/jobs",
    "/join-us",
    "/work-with-us",
    "/company/careers",
]

ATS_DOMAINS = {
    "greenhouse.io": "Greenhouse",
    "lever.co": "Lever",
    "myworkdayjobs.com": "Workday",
    "smartrecruiters.com": "SmartRecruiters",
    "jobs.ashbyhq.com": "Ashby",
    "recruitee.com": "Recruitee",
}


def detect_ats(url):
    hostname = urlparse(url).hostname or ""

    for domain, platform in ATS_DOMAINS.items():
        if hostname.endswith(domain):
            return platform

    return None


async def check_website(client, website):

    try:
        response = await client.get(
            website,
            follow_redirects=True,
            timeout=15
        )

        return {
            "accessible": response.status_code < 400,
            "status_code": response.status_code,
            "final_url": str(response.url),
            "error": None,
        }

    except httpx.HTTPError as error:
        return {
            "accessible": False,
            "status_code": None,
            "final_url": None,
            "error": f"{type(error).__name__}: {str(error)}",
        }

async def find_career_page(client, website):

    for path in CAREER_PATHS:

        candidate_url = urljoin(website.rstrip("/") + "/", path.lstrip("/"))

        try:
            response = await client.get(
                candidate_url,
                follow_redirects=True,
                timeout=15
            )

            if response.status_code < 400:

                final_url = str(response.url)

                return {
                    "career_page_found": True,
                    "career_url": final_url,
                    "ats_platform": detect_ats(final_url),
                }

        except httpx.HTTPError:
            continue

    return {
        "career_page_found": False,
        "career_url": None,
        "ats_platform": None,
    }


async def process_company(client, semaphore, company):

    async with semaphore:

        website = company.get("website")

        result = {
            **company,
            "website_accessible": False,
            "website_status_code": None,
            "career_page_found": False,
            "career_url": None,
            "ats_platform": None,
            "website_error": None,
            "verification_status": "needs_research",
        }

        if not website:
            return result

        if not website.startswith(("http://", "https://")):
            website = "https://" + website

        website_result = await check_website(client, website)

        result["website_accessible"] = website_result["accessible"]
        result["website_status_code"] = website_result["status_code"]
        result["website_error"] = website_result.get("error")
        final_url = website_result["final_url"]

        if not website_result["accessible"] or not final_url:
            result["verification_status"] = "website_unavailable"
            return result

        result["website"] = final_url
        result["verification_status"] = "website_accessible"

        career_result = await find_career_page(client, final_url)

        result.update(career_result)

        return result


async def main():

    input_file = Path("data/discovered_companies.json")
    output_file = Path("data/verified_companies.json")

    with open(input_file, "r", encoding="utf-8") as file:
        companies = json.load(file)

    session = SessionLocal()

    scan = ScanHistory(
        scan_type="CAREER_PAGE_DISCOVERY",
        status="RUNNING",
        records_discovered=len(companies),
        records_saved=0,
        records_failed=0,
        started_at=datetime.now(timezone.utc),
    )

    session.add(scan)
    session.commit()

    scan_id = scan.id

    try:
        semaphore = asyncio.Semaphore(3)

        async with httpx.AsyncClient(
            headers={"User-Agent": "CareerRadar/1.0 (career-page discovery)"},
            timeout=15
        ) as client:

            tasks = [
                process_company(client, semaphore, company)
                for company in companies
            ]

            results = await asyncio.gather(*tasks)

        output_file.parent.mkdir(exist_ok=True)

        with open(output_file, "w", encoding="utf-8") as file:
            json.dump(results, file, indent=4, ensure_ascii=False)

        accessible = sum(
            company["website_accessible"] for company in results
        )

        career_pages = sum(
            company["career_page_found"] for company in results
        )

        no_website = sum(
            not company.get("website") for company in results
        )

        failed = sum(
            company["verification_status"] == "website_unavailable"
            for company in results
        )

        scan = session.get(ScanHistory, scan_id)
        scan.records_saved = career_pages
        scan.records_failed = failed
        scan.status = "COMPLETED_WITH_ERRORS" if failed else "SUCCESS"
        scan.completed_at = datetime.now(timezone.utc)

        session.commit()

        print("\n========== CAREERRADAR VERIFICATION ==========")
        print("Total companies:", len(results))
        print("Accessible websites:", accessible)
        print("Career pages found:", career_pages)
        print("Companies without websites:", no_website)
        print("Saved to:", output_file)

    except Exception:
        session.rollback()

        scan = session.get(ScanHistory, scan_id)

        if scan:
            scan.status = "FAILED"
            scan.records_saved = 0
            scan.records_failed = len(companies)
            scan.completed_at = datetime.now(timezone.utc)
            session.commit()

        raise

    finally:
        session.close()


if __name__ == "__main__":
    asyncio.run(main())