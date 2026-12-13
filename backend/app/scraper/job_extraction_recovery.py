import asyncio
import json
import re
from pathlib import Path
from urllib.parse import urlparse
from io import BytesIO

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader


BASE_DIR = Path(__file__).resolve().parents[3]

VERIFIED_FILE = BASE_DIR / "data" / "verified_job_pages.json"
EXISTING_FILE = BASE_DIR / "data" / "extracted_job_content.json"

RECOVERY_FILE = BASE_DIR / "data" / "recovered_job_content.json"

MERGED_FILE = BASE_DIR / "data" / "master_job_content.json"


EXCLUDED_URLS = {
    "https://www.infosys.com/careers/documents/talent-pulse-report-2023.pdf",
    "https://www.linkedin.com/company/reckonsys/jobs/",
    "https://www.reckonsys.com/careers/None",
}


VALID_PAGE_TYPES = {
    "POSSIBLE_JOB_DETAIL",
    "PDF_JOB_DOCUMENT",
    "INTERNSHIP_PAGE",
}


def load_json(path):

    if not path.exists():
        return []

    with open(path, encoding="utf-8") as file:
        return json.load(file)


def save_json(path, data):

    path.parent.mkdir(parents=True, exist_ok=True)

    with open(path, "w", encoding="utf-8") as file:
        json.dump(
            data,
            file,
            indent=4,
            ensure_ascii=False
        )


def extract_pdf(content):

    reader = PdfReader(BytesIO(content))

    return "\n".join(
        page.extract_text() or ""
        for page in reader.pages
    )


def extract_html(content):

    soup = BeautifulSoup(content, "lxml")

    for element in soup([
        "script",
        "style",
        "nav",
        "footer",
        "header",
        "noscript"
    ]):
        element.decompose()

    title = None

    for selector in [
        "h1",
        ".job-title",
        "[class*='job-title']",
        "[class*='position-title']"
    ]:

        element = soup.select_one(selector)

        if element:
            title = element.get_text(" ", strip=True)
            break

    description = []

    for selector in [
        "[class*='job-description']",
        "[class*='career-description']",
        "[class*='position-description']",
        "main",
        "article"
    ]:

        elements = soup.select(selector)

        if elements:

            description = [
                element.get_text(" ", strip=True)
                for element in elements
            ]

            break

    if not description:
        description = [
            soup.get_text(" ", strip=True)
        ]

    text = max(description, key=len, default="")

    return title, text


def extract_experience(text):

    pattern = re.compile(
        r"\b(?:"
        r"freshers?|"
        r"entry.level|"
        r"\d+\s*(?:to|-)\s*\d+\s*years?|"
        r"\d+\+?\s*years?"
        r")\b",
        re.IGNORECASE
    )

    return list(dict.fromkeys(pattern.findall(text)))


def extract_technologies(text):

    technologies = [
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

    found = []

    for technology in technologies:

        if re.search(
            re.escape(technology),
            text,
            re.IGNORECASE
        ):
            found.append(technology)

    return found


def is_valid_job_content(title, description):

    if not description or len(description.strip()) < 100:
        return False

    invalid_titles = {
        "home",
        "careers",
        "career",
        "contact us",
        "about us",
        "candidate resources",
        "apply",
        "pdf document",
    }

    if title and title.strip().lower() in invalid_titles:
        return False

    return True


async def inspect_job(client, job):

    url = job.get("candidate_url")

    result = {
        "company": job.get("company"),
        "source_url": url,
        "job_title": job.get("job_title"),
        "page_type": job.get("page_type"),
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
            timeout=35
        )

        response.raise_for_status()

        content_type = response.headers.get(
            "content-type", ""
        ).lower()

        is_pdf = (
            "pdf" in content_type
            or urlparse(url).path.lower().endswith(".pdf")
        )

        if is_pdf:

            result["source_type"] = "PDF"

            text = await asyncio.to_thread(
                extract_pdf,
                response.content
            )

        else:

            result["source_type"] = "HTML"

            title, text = extract_html(response.content)

            # Keep the verified job title when available.
            if not result["job_title"]:
                result["job_title"] = title

        text = re.sub(r"\s+", " ", text).strip()

        if not is_valid_job_content(
            result["job_title"],
            text
        ):

            result["extraction_status"] = "review_required"
            return result

        result["description"] = text[:15000]

        result["technologies"] = extract_technologies(text)

        result["experience_mentions"] = extract_experience(text)

        result["extraction_status"] = "success"

    except Exception as error:

        result["extraction_status"] = "failed"

        result["error"] = (
            f"{type(error).__name__}: {error}"
        )

    return result


async def main():

    verified = load_json(VERIFIED_FILE)

    existing = load_json(EXISTING_FILE)

    existing_urls = {
        item.get("source_url")
        for item in existing
    }

    targets = []

    seen_urls = set()

    for job in verified:

        url = job.get("candidate_url")

        if not url:
            continue

        if url in existing_urls or url in seen_urls:
            continue

        if url in EXCLUDED_URLS:
            continue

        if job.get("status_code") != 200:
            continue

        if job.get("page_type") not in VALID_PAGE_TYPES:
            continue

        seen_urls.add(url)

        targets.append(job)

    print("Existing extracted records:", len(existing))
    print("Recovery candidates:", len(targets))

    semaphore = asyncio.Semaphore(3)

    async with httpx.AsyncClient(
        headers={
            "User-Agent": "CareerRadar/1.0"
        },
        timeout=35
    ) as client:

        async def limited_inspection(job):

            async with semaphore:

                return await inspect_job(
                    client,
                    job
                )

        results = await asyncio.gather(
            *[
                limited_inspection(job)
                for job in targets
            ]
        )

    recovered = [
        item for item in results
        if item["extraction_status"] == "success"
    ]

    save_json(RECOVERY_FILE, results)

    # Preserve original extracted records.
    merged = list(existing)

    known_keys = {
        (
            item.get("company"),
            item.get("source_url")
        )
        for item in merged
    }

    for item in recovered:

        key = (
            item.get("company"),
            item.get("source_url")
        )

        if key not in known_keys:

            merged.append(item)
            known_keys.add(key)

    save_json(MERGED_FILE, merged)

    print("\n========== RECOVERY REPORT ==========")

    print("Original records:", len(existing))
    print("Recovery candidates:", len(targets))
    print("Recovered successfully:", len(recovered))

    print(
        "Needs review:",
        sum(
            item["extraction_status"] == "review_required"
            for item in results
        )
    )

    print(
        "Failed:",
        sum(
            item["extraction_status"] == "failed"
            for item in results
        )
    )

    print("Master dataset:", len(merged))

    print("\nRecovery file:", RECOVERY_FILE)
    print("Master file:", MERGED_FILE)


if __name__ == "__main__":
    asyncio.run(main())