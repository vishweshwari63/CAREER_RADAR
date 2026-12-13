import asyncio
import json
import re

from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from backend.app.scraper.spa_renderer import (
    SpaBrowserSession,
    needs_spa_fallback,
    render_spa_page,
)


INPUT_FILE = Path("data/job_candidates.json")
OUTPUT_FILE = Path("data/verified_job_pages.json")

KEYWORDS = [
    "developer",
    "engineer",
    "software",
    "java",
    "python",
    "react",
    "angular",
    "frontend",
    "backend",
    "full stack",
    "testing",
    "qa",
    "intern",
    "analyst",
    "consultant",
]

EXPERIENCE_PATTERN = re.compile(
    r"(\d+\s*[-to]+\s*\d+\s*years?|\d+\+?\s*years?|"
    r"fresher|freshers|entry.level|no experience)",
    re.IGNORECASE
)


def classify_page(url, title, text):

    url_lower = url.lower()
    title_lower = title.lower()
    text_lower = text.lower()

    if url_lower.endswith(".pdf"):
        return "PDF_JOB_DOCUMENT"

    if "linkedin.com" in url_lower:
        return "EXTERNAL_SOCIAL_JOB_PAGE"

    if "/apply/" in url_lower:
        return "APPLICATION_FORM"

    if "joblist" in url_lower or "jobs." in url_lower:
        return "JOB_LISTING_PORTAL"

    if any(word in url_lower for word in [
        "/internship",
        "/internships"
    ]):
        return "INTERNSHIP_PAGE"

    path_norm = (urlparse(url).path or "").rstrip("/").lower()
    if path_norm in {"/careers", "/career", "/jobs", "/join-us", "/work-with-us", "/careers/hiring"}:
        return "CAREER_OR_JOB_LISTING_PAGE"

    job_score = sum(
        1 for keyword in KEYWORDS
        if keyword in title_lower or keyword in text_lower[:3000]
    )

    if job_score >= 2:
        return "POSSIBLE_JOB_DETAIL"

    if job_score >= 1 and (
        EXPERIENCE_PATTERN.search(text)
        or any(tok in text_lower for tok in ("responsibilities", "qualifications", "apply job", "apply now"))
    ):
        return "POSSIBLE_JOB_DETAIL"

    if any(word in url_lower for word in [
        "/careers",
        "/career",
        "/jobs"
    ]):
        return "CAREER_OR_JOB_LISTING_PAGE"

    return "UNKNOWN"


async def inspect_candidate(
    client,
    candidate,
    browser_session: SpaBrowserSession | None = None,
):

    url = candidate["job_url"]

    result = {
        "company": candidate["company"],
        "candidate_url": url,
        "page_title": None,
        "job_title": None,
        "location": candidate.get("location"),
        "status_code": None,
        "page_type": "UNKNOWN",
        "experience_mentions": [],
        "technology_mentions": [],
        "application_links": [],
        "description_excerpt": None,
        "used_playwright": False,
        "error": None,
    }

    try:

        response = await client.get(
            url,
            follow_redirects=True,
            timeout=30
        )

        result["status_code"] = response.status_code

        if response.status_code >= 400:
            result["error"] = "HTTP error"
            return result

        content_type = response.headers.get(
            "content-type", ""
        ).lower()

        if "pdf" in content_type or url.lower().endswith(".pdf"):

            result["page_type"] = "PDF_JOB_DOCUMENT"
            result["page_title"] = "PDF document"

            return result

        html_text = response.text or ""
        final_url = str(response.url)

        if needs_spa_fallback(html_text):
            spa_res = await render_spa_page(final_url, browser_session=browser_session)
            if spa_res["ok"] and spa_res["html"]:
                html_text = spa_res["html"]
                final_url = spa_res["final_url"] or final_url
                result["status_code"] = spa_res["status_code"] or result["status_code"]
                result["used_playwright"] = True

        soup = BeautifulSoup(
            html_text,
            "html.parser"
        )

        title_tag = soup.find("title")
        h1_tag = soup.find("h1")

        page_title = (
            title_tag.get_text(" ", strip=True)
            if title_tag else ""
        )

        candidate_label = (candidate.get("job_title_or_link_text") or "").strip()
        h1_text = h1_tag.get_text(" ", strip=True) if h1_tag else ""
        if h1_text:
            job_title = h1_text
        elif candidate_label and candidate_label.lower() not in {"view details", "apply", "apply now", "read more"}:
            job_title = candidate_label
        else:
            job_title = page_title

        for element in soup([
            "script",
            "style",
            "nav",
            "footer",
            "header"
        ]):
            element.decompose()

        text = soup.get_text(" ", strip=True)

        result["page_title"] = page_title
        result["job_title"] = job_title

        result["page_type"] = classify_page(
            final_url,
            f"{page_title} {job_title}".strip(),
            text
        )

        experiences = EXPERIENCE_PATTERN.findall(text)

        result["experience_mentions"] = list(
            dict.fromkeys(experiences)
        )[:10]

        technologies = [
            "Java",
            "Spring Boot",
            "Python",
            "React",
            "Angular",
            "JavaScript",
            "TypeScript",
            "SQL",
            "MySQL",
            "PostgreSQL",
            "HTML",
            "CSS",
            "Node.js",
            "AWS",
            "Docker",
            "Selenium",
            ".NET",
            "C#",
        ]

        result["technology_mentions"] = [
            tech for tech in technologies
            if tech.lower() in text.lower()
        ]

        for link in soup.find_all("a", href=True):

            link_url = urljoin(
                final_url,
                link["href"]
            )

            link_text = link.get_text(
                " ",
                strip=True
            )

            if any(word in (
                link_text + " " + link_url
            ).lower() for word in [
                "apply",
                "submit",
                "application"
            ]):

                result["application_links"].append({
                    "text": link_text,
                    "url": link_url
                })

        result["description_excerpt"] = text[:4000]

        return result

    except Exception as error:

        result["error"] = (
            f"{type(error).__name__}: {str(error)}"
        )

        return result


async def main():

    with open(INPUT_FILE, encoding="utf-8") as file:
        candidates = json.load(file)

    semaphore = asyncio.Semaphore(5)

    async with httpx.AsyncClient(
        headers={
            "User-Agent": "CareerRadar/1.0"
        },
        timeout=30
    ) as client, SpaBrowserSession() as browser_session:

        async def limited_inspection(candidate):

            async with semaphore:
                return await inspect_candidate(
                    client,
                    candidate,
                    browser_session=browser_session,
                )

        results = await asyncio.gather(
            *[
                limited_inspection(candidate)
                for candidate in candidates
            ]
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

    print("\n========== JOB PAGE VERIFICATION ==========")

    print("Total candidates:", len(results))

    print(
        "Successfully inspected:",
        sum(r["status_code"] == 200 for r in results)
    )

    print(
        "Possible job details:",
        sum(r["page_type"] == "POSSIBLE_JOB_DETAIL"
            for r in results)
    )

    print(
        "Application forms:",
        sum(r["page_type"] == "APPLICATION_FORM"
            for r in results)
    )

    print(
        "PDF documents:",
        sum(r["page_type"] == "PDF_JOB_DOCUMENT"
            for r in results)
    )

    print("\nINSPECTED JOB PAGES:")

    for result in results:

        if result["page_type"] in [
            "POSSIBLE_JOB_DETAIL",
            "PDF_JOB_DOCUMENT",
            "APPLICATION_FORM"
        ]:

            print(
                result["company"],
                "|",
                result["job_title"],
                "|",
                result["page_type"]
            )

    print("\nSaved to:", OUTPUT_FILE)


if __name__ == "__main__":
    asyncio.run(main())