import asyncio
import json
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup


ATS_DOMAINS = {
    "greenhouse.io": "Greenhouse",
    "lever.co": "Lever",
    "myworkdayjobs.com": "Workday",
    "smartrecruiters.com": "SmartRecruiters",
    "jobs.ashbyhq.com": "Ashby",
    "recruitee.com": "Recruitee",
    "jobvite.com": "Jobvite",
    "icims.com": "iCIMS",
    "workable.com": "Workable",
}


def detect_ats(url):

    hostname = (urlparse(url).hostname or "").lower()

    for domain, platform in ATS_DOMAINS.items():

        if hostname == domain or hostname.endswith("." + domain):
            return platform

    return None


def extract_job_postings(soup):

    jobs = []

    scripts = soup.find_all(
        "script",
        type="application/ld+json"
    )

    def inspect(data):

        if isinstance(data, list):
            for item in data:
                inspect(item)

        elif isinstance(data, dict):

            schema_type = data.get("@type", [])

            if isinstance(schema_type, str):
                schema_type = [schema_type]

            if "JobPosting" in schema_type:
                jobs.append(data)

            if "@graph" in data:
                inspect(data["@graph"])

    for script in scripts:

        try:
            data = json.loads(script.string or script.get_text())
            inspect(data)

        except (json.JSONDecodeError, TypeError):
            continue

    return jobs


def analyze_career_page(url, html):

    soup = BeautifulSoup(html, "html.parser")

    title = soup.title.get_text(" ", strip=True) if soup.title else ""

    text = soup.get_text(" ", strip=True).lower()

    ats_links = []

    for link in soup.find_all("a", href=True):

        href = urljoin(url, link["href"])

        platform = detect_ats(href)

        if platform:

            ats_links.append({
                "platform": platform,
                "url": href,
                "link_text": link.get_text(" ", strip=True)
            })

    jobs = extract_job_postings(soup)

    login_indicators = [
        "sign in",
        "log in",
        "login",
        "password",
    ]

    looks_like_login = (
        any(word in title.lower() for word in login_indicators)
        or (
            "password" in text
            and ("sign in" in text or "log in" in text)
        )
    )

    return {
        "page_title": title,
        "ats_links": ats_links,
        "ats_platforms": list({
            item["platform"] for item in ats_links
        }),
        "structured_job_count": len(jobs),
        "structured_jobs": jobs,
        "possible_login_page": looks_like_login,
    }


async def inspect_company(client, company, semaphore):

    async with semaphore:

        url = company.get("career_url")

        if not url:
            return None

        try:

            response = await client.get(
                url,
                follow_redirects=True,
                timeout=25
            )

            if response.status_code >= 400:

                return {
                    "company": company["name"],
                    "career_url": url,
                    "analysis_status": "http_error",
                    "status_code": response.status_code,
                }

            analysis = analyze_career_page(
                str(response.url),
                response.text
            )

            return {
                "company": company["name"],
                "career_url": url,
                "analysis_status": "success",
                "status_code": response.status_code,
                **analysis,
            }

        except httpx.HTTPError as error:

            return {
                "company": company["name"],
                "career_url": url,
                "analysis_status": "request_error",
                "error": str(error),
            }


async def main():

    input_file = Path("data/verified_companies.json")

    output_file = Path("data/career_page_analysis.json")

    with open(input_file, encoding="utf-8") as file:
        companies = json.load(file)

    targets = [
        company for company in companies
        if company.get("career_page_found")
    ]

    semaphore = asyncio.Semaphore(3)

    async with httpx.AsyncClient(
        headers={
            "User-Agent": "CareerRadar/1.0"
        },
        follow_redirects=True,
        timeout=25
    ) as client:

        results = await asyncio.gather(
            *[
                inspect_company(client, company, semaphore)
                for company in targets
            ]
        )

    results = [item for item in results if item]

    output_file.parent.mkdir(exist_ok=True)

    with open(output_file, "w", encoding="utf-8") as file:
        json.dump(
            results,
            file,
            indent=4,
            ensure_ascii=False
        )

    successful = [
        item for item in results
        if item.get("analysis_status") == "success"
    ]

    ats_count = sum(
        bool(item.get("ats_platforms"))
        for item in successful
    )

    job_count = sum(
        item.get("structured_job_count", 0)
        for item in successful
    )

    print("\n========== CAREER PAGE INTELLIGENCE ==========")

    print("Career pages inspected:", len(results))
    print("Successfully inspected:", len(successful))
    print("Pages with detected ATS links:", ats_count)
    print("Structured job postings found:", job_count)

    print("\nDETECTED ATS PLATFORMS:")

    for item in successful:

        if item.get("ats_platforms"):
            print(
                item["company"],
                "->",
                ", ".join(item["ats_platforms"])
            )

    print("\nSaved to:", output_file)


if __name__ == "__main__":
    asyncio.run(main())