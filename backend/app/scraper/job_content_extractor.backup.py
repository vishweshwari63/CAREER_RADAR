import asyncio
import json
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader


INPUT_FILE = Path("data/verified_job_pages.json")
OUTPUT_FILE = Path("data/extracted_job_content.json")

TECHNOLOGIES = [
    "Java",
    "Spring Boot",
    "Python",
    "React",
    "Angular",
    "JavaScript",
    "TypeScript",
    "Node.js",
    "FastAPI",
    "SQL",
    "MySQL",
    "PostgreSQL",
    "MongoDB",
    "HTML",
    "CSS",
    "Docker",
    "AWS",
    "Azure",
    "Selenium",
    "C#",
    ".NET",
    "C++",
    "Machine Learning",
    "Artificial Intelligence",
]

EXPERIENCE_PATTERN = re.compile(
    r"""
    (?<![A-Za-z0-9])
    (?:
        fresher(?:s)?
        | entry[.\s-]+level
        | no\s+(?:prior\s+)?experience
        | without\s+(?:any\s+)?experience
        | \d{1,2}\s*(?:-|–|—|to)\s*\d{1,2}\s*(?:years?|yrs?)
        | \d{1,2}\s*\+\s*(?:years?|yrs?)
        | \d{1,2}\s*(?:years?|yrs?)
    )
    (?![A-Za-z0-9])
    """,
    re.IGNORECASE | re.VERBOSE
)


def extract_pdf_content(content):

    reader = PdfReader(BytesIO(content))

    pages = []

    for page in reader.pages:
        pages.append(page.extract_text() or "")

    return "\n".join(pages)


def extract_html_content(html):

    soup = BeautifulSoup(html, "html.parser")

    for element in soup([
        "script",
        "style",
        "nav",
        "footer",
        "header"
    ]):
        element.decompose()

    title_tag = soup.find("h1") or soup.find("title")

    title = (
        title_tag.get_text(" ", strip=True)
        if title_tag else None
    )

    text = soup.get_text(" ", strip=True)

    return title, text


def extract_technologies(text):

    found = []

    for technology in TECHNOLOGIES:

        pattern = re.escape(technology)

        if re.search(pattern, text, re.IGNORECASE):
            found.append(technology)

    return found


def extract_experience_range(text):

    empty_result = {
        "min_years": None,
        "max_years": None
    }

    if not text:
        return empty_result

    # Normalize Unicode and incorrectly decoded dash characters.
    normalized = (
        text.replace("â€“", "-")
            .replace("â€”", "-")
    )

    normalized = re.sub(
        r"[\u2010-\u2015\u2212]",
        "-",
        normalized
    )

    # Match experience ranges such as:
    # 1-5 years
    # 1–5 yrs
    # 2 to 5 years
    range_pattern = re.compile(
        r"(?<!\d)"
        r"(\d{1,2})\s*(?:-|to)\s*"
        r"(\d{1,2})\s*"
        r"(?:years?|yrs?)\b",
        re.IGNORECASE
    )

    # Match individual requirements such as:
    # 3 years
    # 5+ years
    # 2 yrs
    single_pattern = re.compile(
        r"(?<!\d)"
        r"(\d{1,2})\s*(\+)?\s*"
        r"(?:years?|yrs?)\b",
        re.IGNORECASE
    )

    def has_experience_context(match):

        start, end = match.span()

        context = normalized[
            max(0, start - 100):
            min(len(normalized), end + 120)
        ].lower()

        # Avoid confusing company history with job requirements.
        company_history = re.search(
            r"\b(company|founded|anniversary|"
            r"journey|history|growing|growth)\b",
            context
        )

        job_context = re.search(
            r"\b(role|position|job|candidate|applicant|"
            r"hands-on|professional|relevant)\b",
            context
        )

        if company_history and not job_context:
            return False

        return bool(
            re.search(
                r"\b(experience|exp\.?|hands-on|"
                r"professional|relevant)\b",
                context
            )
        )

    # Check ranges first to avoid extracting only the upper value.
    for match in range_pattern.finditer(normalized):

        if not has_experience_context(match):
            continue

        minimum = int(match.group(1))
        maximum = int(match.group(2))

        if minimum <= maximum:
            return {
                "min_years": minimum,
                "max_years": maximum
            }

    # Check individual and minimum requirements.
    for match in single_pattern.finditer(normalized):

        if not has_experience_context(match):
            continue

        years = int(match.group(1))

        if match.group(2) == "+":
            return {
                "min_years": years,
                "max_years": None
            }

        return {
            "min_years": years,
            "max_years": years
        }

    if re.search(
        r"\b(freshers?|entry[ -]?level|no experience)\b",
        normalized,
        re.IGNORECASE
    ):
        return {
            "min_years": 0,
            "max_years": 0
        }

    return empty_result

async def inspect_job(client, job):

    url = job["candidate_url"]

    result = {
        "company": job["company"],
        "source_url": url,
        "job_title": job.get("job_title"),
        "source_type": None,
        "extraction_status": "pending",
        "description": None,
        "technologies": [],
        "experience_mentions": [],
        "error": None,
    }

    try:

        response = await client.get(
            url,
            follow_redirects=True,
            timeout=40
        )

        response.raise_for_status()

        content_type = response.headers.get(
            "content-type", ""
        ).lower()

        if (
            "pdf" in content_type
            or urlparse(url).path.lower().endswith(".pdf")
        ):

            result["source_type"] = "PDF"

            text = await asyncio.to_thread(
                extract_pdf_content,
                response.content
            )

            result["job_title"] = (
                result["job_title"]
                or "PDF Document"
            )

        else:

            result["source_type"] = "HTML"

            title, text = extract_html_content(
                response.text
            )

            result["job_title"] = (
                result["job_title"] or title
            )

        if not text.strip():

            result["extraction_status"] = "empty_content"
            return result

        result["description"] = text[:15000]

        result["technologies"] = extract_technologies(
            text
        )

        result["experience_mentions"] = extract_experience(
            text
        )

        result["extraction_status"] = "success"

        return result

    except Exception as error:

        result["extraction_status"] = "failed"

        result["error"] = (
            f"{type(error).__name__}: {str(error)}"
        )

        return result


async def main():

    with open(INPUT_FILE, encoding="utf-8") as file:
        jobs = json.load(file)

    # Exclude known non-vacancy documents and failed pages.
    excluded_urls = {
        "https://www.infosys.com/careers/documents/talent-pulse-report-2023.pdf",
        "https://www.linkedin.com/company/reckonsys/jobs/",
        "https://www.reckonsys.com/careers/None",
    }

    targets = [
        job for job in jobs
        if job.get("page_type") in [
            "POSSIBLE_JOB_DETAIL",
            "PDF_JOB_DOCUMENT"
        ]
        and job.get("candidate_url") not in excluded_urls
        and job.get("status_code") == 200
    ]

    semaphore = asyncio.Semaphore(4)

    async with httpx.AsyncClient(
        headers={
            "User-Agent": "CareerRadar/1.0"
        },
        timeout=40
    ) as client:

        async def limited_inspection(job):

            async with semaphore:
                return await inspect_job(client, job)

        results = await asyncio.gather(
            *[
                limited_inspection(job)
                for job in targets
            ]
        )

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

    successful = [
        item for item in results
        if item["extraction_status"] == "success"
    ]

    failed = [
        item for item in results
        if item["extraction_status"] == "failed"
    ]

    print("\n========== JOB CONTENT EXTRACTION ==========")

    print("Total pages processed:", len(results))
    print("Successfully extracted:", len(successful))
    print("Failed extractions:", len(failed))

    print(
        "HTML pages:",
        sum(item["source_type"] == "HTML" for item in successful)
    )

    print(
        "PDF documents:",
        sum(item["source_type"] == "PDF" for item in successful)
    )

    print("\nEXTRACTED JOB CONTENT:")

    for item in successful:

        print("\nCompany:", item["company"])
        print("Title:", item["job_title"])
        print("Technologies:", item["technologies"])
        print("Experience:", item["experience_mentions"])

    if failed:

        print("\nFAILED EXTRACTIONS:")

        for item in failed:
            print(item["company"], item["source_url"], item["error"])

    print("\nSaved to:", OUTPUT_FILE)


if __name__ == "__main__":
    asyncio.run(main())