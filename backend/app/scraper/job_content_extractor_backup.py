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
    "Java", "Spring Boot", "Python", "React", "Angular",
    "JavaScript", "TypeScript", "Node.js", "FastAPI",
    "SQL", "MySQL", "PostgreSQL", "MongoDB", "HTML",
    "CSS", "Docker", "AWS", "Azure", "Selenium",
    "C#", ".NET", "C++", "Machine Learning",
    "Artificial Intelligence", "Git", "Vue"
]

QUALIFICATIONS = [
    "BE", "B.E.", "B.Tech", "B.E/B.Tech",
    "ME", "M.E.", "M.Tech", "MCA", "M.Sc",
    "B.Sc", "MBA", "PhD", "Diploma"
]

EXPERIENCE_PATTERN = re.compile(
    r"\b(?:fresher|freshers|entry.level|"
    r"\d+\s*(?:to|-)\s*\d+\s*years?|"
    r"\d+\+?\s*years?)\b",
    re.IGNORECASE
)


def extract_pdf_content(content):
    reader = PdfReader(BytesIO(content))
    return "\n".join(
        page.extract_text() or "" for page in reader.pages
    )

def extract_pdf_title(text):
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip()
    ]

    # Look for explicit role/title labels.
    for line in lines[:20]:
        match = re.match(
            r"^(?:Role|Job Title|Position)\s*:\s*(.+)$",
            line,
            re.IGNORECASE
        )
        if match:
            return match.group(1).strip()

    # Otherwise, use the first meaningful line.
    ignored = [
        "job description",
        "company profile",
        "about us",
        "career opportunities"
    ]

    for line in lines[:10]:
        if (
            len(line) >= 5
            and line.lower() not in ignored
            and not line.endswith(":")
        ):
            return line

    return None


def extract_html_content(html):
    soup = BeautifulSoup(html, "html.parser")

    for element in soup([
        "script", "style", "nav", "footer", "header"
    ]):
        element.decompose()

    title_tag = soup.find("h1") or soup.find("title")

    title = (
        title_tag.get_text(" ", strip=True)
        if title_tag else None
    )

    text = soup.get_text(" ", strip=True)

    application_links = []

    for anchor in soup.find_all("a", href=True):
        label = anchor.get_text(" ", strip=True)
        href = anchor["href"]

        if re.search(
            r"apply|application form|interested",
            label,
            re.IGNORECASE
        ):
            application_links.append({
                "text": label,
                "url": href
            })

    return title, text, application_links


def extract_section(text, heading, stop_headings):
    pattern = (
        rf"{re.escape(heading)}\s*:?\s*"
        rf"(.*?)"
        rf"(?={ '|'.join(map(re.escape, stop_headings)) }|$)"
    )

    match = re.search(
        pattern,
        text,
        re.IGNORECASE
    )

    return match.group(1).strip() if match else ""


def extract_technologies(text):
    return [
        technology
        for technology in TECHNOLOGIES
        if re.search(
            re.escape(technology),
            text,
            re.IGNORECASE
        )
    ]


def extract_experience(text):
    return list(dict.fromkeys(
        EXPERIENCE_PATTERN.findall(text)
    ))


def extract_location(text):
    pattern = (
        r"\b(?:Job\s+Location|Work\s+Location|Location)"
        r"\s*(?:[:\-\u2013\u2014?]\s*)?"
        r"(?:\(([^)]{2,120})\)|"
        r"([^.\n]{2,120}?))"
        r"(?=\s*(?:Responsibilities|Role\s*:|"
        r"This role|Based on|Work Mode|"
        r"Experience|Employment Type|Skills|"
        r"Job Description|$|[.!?]))"
    )

    match = re.search(pattern, text, re.IGNORECASE)

    if not match:
        return None

    location = (
        match.group(1) or match.group(2) or ""
    ).strip()

    location = location.strip(" :-\u2013\u2014?()[],;")
    location = re.sub(r"\s+", " ", location)

    invalid_terms = [
        "responsibilities",
        "job description",
        "this role",
        "position:",
        "monday",
        "saturday",
        "mathura towers"
    ]

    if not location or any(
        term in location.lower()
        for term in invalid_terms
    ):
        return None

    return location

def extract_experience_range(text):
    # Range: 3-6 years, 3–6 years, 3 to 6 years
    match = re.search(
        r"\b(\d+)\s*(?:to|-|–|—)\s*(\d+)\s*years?\b",
        text,
        re.IGNORECASE
    )

    if match:
        return {
            "min_years": int(match.group(1)),
            "max_years": int(match.group(2))
        }

    # Minimum: 3+ years, 5+ years
    match = re.search(
        r"\b(\d+)\s*\+\s*years?\b",
        text,
        re.IGNORECASE
    )

    if match:
        return {
            "min_years": int(match.group(1)),
            "max_years": None
        }

    # Exact: 2 years
    match = re.search(
        r"\b(\d+)\s*years?\b",
        text,
        re.IGNORECASE
    )

    if match:
        years = int(match.group(1))
        return {
            "min_years": years,
            "max_years": years
        }

    if re.search(r"\bfresher\b", text, re.IGNORECASE):
        return {
            "min_years": 0,
            "max_years": 0
        }

    return {
        "min_years": None,
        "max_years": None
    }


def extract_qualifications(text):
    found = []

    for qualification in QUALIFICATIONS:
        if re.search(
            rf"(?<![A-Za-z]){re.escape(qualification)}(?![A-Za-z])",
            text,
            re.IGNORECASE
        ):
            found.append(qualification)

    return list(dict.fromkeys(found))

def extract_graduation_years(text):

    if not text:
        return []

    # Normalize different dash characters.
    normalized = re.sub(
        r"[\u2010-\u2015\u2212]",
        "-",
        text
    )

    year = r"20\d{2}"

    year_sequence = (
        year +
        rf"(?:\s*(?:,|and|&|/|to|-)\s*{year})*"
    )

    patterns = [
        # 2023 graduates / 2022 and 2023 pass-outs
        rf"\b({year_sequence})\s*"
        r"(?:graduates?|pass-outs?|passouts?)\b",

        # Batch 2022/2023
        rf"\b(?:batch(?:\s+of)?|passing\s+year|"
        rf"year\s+of\s+passing)\s*[:\-]?\s*"
        rf"({year_sequence})\b",

        # Graduated in 2023 / Passed out in 2022
        rf"\b(?:graduated|passed\s+out)\s+"
        rf"(?:in|during)\s+({year_sequence})\b",

        # 2022 and 2023 with minimum 60%
        rf"\b({year_sequence})"
        r"(?=\s+(?:with\s+(?:a\s+)?minimum|"
        r"minimum\s+of|and\s+minimum)\b)",
    ]

    results = []
    seen = set()

    for pattern in patterns:

        for match in re.finditer(
            pattern,
            normalized,
            re.IGNORECASE
        ):

            years = re.findall(
                r"\b20\d{2}\b",
                match.group(1)
            )

            # Expand explicit year ranges.
            if (
                len(years) == 2
                and re.search(r"\bto\b|-", match.group(1))
            ):
                start = int(years[0])
                end = int(years[1])

                if start <= end and end - start <= 10:
                    years = [
                        str(y)
                        for y in range(start, end + 1)
                    ]

            for graduation_year in years:

                label = f"{graduation_year} graduates"

                if label not in seen:
                    results.append(label)
                    seen.add(label)

    return results


def extract_percentages(text):
    results = {}

    patterns = {
        "ug_pg": r"(\d{1,3})%\s*in\s*UG\s*and\s*PG",
        "sslc_hsc": r"(\d{1,3})%\s*in\s*SSLC\s*and\s*HSC",
        "minimum": r"minimum\s*(?:of\s*)?(\d{1,3})%"
    }

    for field, pattern in patterns.items():
        match = re.search(pattern, text, re.IGNORECASE)

        if match:
            results[field] = int(match.group(1))

    return results
def extract_opportunity_type(text, title):
    title_lower = (title or "").lower()
    text_lower = text[:4000].lower()

    # 1. Training programmes
    training_terms = [
        "internship training",
        "training programme",
        "training program",
        "training course",
        "live project training",
        "internship with live projects"
    ]

    if any(term in title_lower for term in training_terms):
        return "training_program"

    # 2. Exclude generic information pages
    if title_lower.strip() in [
        "internships",
        "internship",
        "careers",
        "career opportunities",
        "internship opportunities"
    ]:
        return "unknown"

    # 3. Specific internship opportunities
    if re.search(r"\bintern(ship)?s?\b", title_lower):
        return "internship"

    # 4. Employment roles
    job_roles = [
        "developer", "engineer", "coordinator",
        "trainer", "designer", "executive",
        "assistant", "writer", "architect",
        "manager", "analyst", "accountant",
        "consultant", "administrator", "technician",
        "specialist", "lead", "scientist", "support"
    ]

    if any(role in title_lower for role in job_roles):
        return "employment"

    # 5. Training programmes mentioned in content
    if any(term in text_lower for term in [
        "training programme",
        "training program",
        "training course"
    ]):
        return "training_program"

    # 6. General career information pages
    if any(term in title_lower for term in [
        "career", "careers", "opportunities",
        "talent identification"
    ]):
        return "unknown"

    # 7. Explicit employment indicators
    if any(term in text_lower for term in [
        "job description",
        "full-time employment",
        "full time employment",
        "permanent position"
    ]):
        return "employment"

    return "unknown"


def extract_application_url(links, source_url):
    for link in links:
        url = link.get("url", "")

        if url and re.search(
            r"apply|application",
            url + " " + link.get("text", ""),
            re.IGNORECASE
        ):
            from urllib.parse import urljoin
            return urljoin(source_url, url)

    return None


def extract_eligibility(text, graduation_years, percentages):
    requirements = []

    if graduation_years:
        requirements.append("Specific graduation year mentioned")

    if percentages:
        requirements.append("Minimum academic percentage mentioned")

    if re.search(
        r"no gaps of any kind",
        text,
        re.IGNORECASE
    ):
        requirements.append("No academic gaps requirement")

    if re.search(
        r"resident of",
        text,
        re.IGNORECASE
    ):
        requirements.append("Residency requirement")

    if requirements:
        return "REVIEW_REQUIRED"

    return "UNKNOWN"

def extract_structured_fields(text, title, links, source_url):
    experience_match = re.search(
        r"\bExperience\b\s*:?\s*(.*?)"
        r"(?=\s+\b(?:Employment Type|Number of Resources|"
        r"Location|Work Mode|Job Summary|Job Description)\b|[.!?\n]|$)",
        text,
        re.IGNORECASE
    )

    experience_text = (
        experience_match.group(1).strip()
        if experience_match else ""
    )

    eligibility_text = extract_section(
        text,
        "Eligibility",
        ["Skills Required", "Share this Job Opening", "On this page"]
    )

    skills_text = extract_section(
        text,
        "Skills Required",
        ["Share this Job Opening", "On this page"]
    )

    qualifications = extract_qualifications(
        eligibility_text
    )

    graduation_years = extract_graduation_years(
        eligibility_text
    )

    percentages = extract_percentages(
        eligibility_text
    )

    skills = extract_technologies(skills_text)

    experience = extract_experience_range(
        experience_text
    )

    return {
        "location": extract_location(text),
        "experience_min_years": experience["min_years"],
        "experience_max_years": experience["max_years"],
        "required_qualifications": qualifications,
        "graduation_years": graduation_years,
        "minimum_percentage": percentages,
        "skills_required": skills,
        "application_url": extract_application_url(
            links, source_url
        ),
        "opportunity_type": extract_opportunity_type(
            text, title
        ),
        "eligibility_status": extract_eligibility(
            eligibility_text,
            graduation_years,
            percentages
        )
    }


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
        "location": None,
        "experience_min_years": None,
        "experience_max_years": None,
        "required_qualifications": [],
        "graduation_years": [],
        "minimum_percentage": {},
        "skills_required": [],
        "application_url": None,
        "opportunity_type": "unknown",
        "eligibility_status": "UNKNOWN",
        "error": None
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

        is_pdf = (
            "pdf" in content_type
            or urlparse(url).path.lower().endswith(".pdf")
        )

        if is_pdf:
            result["source_type"] = "PDF"

            text = await asyncio.to_thread(
                extract_pdf_content,
                response.content
            )

            title = result["job_title"] or extract_pdf_title(text)
            result["job_title"] = title
            links = []

        else:
            result["source_type"] = "HTML"

            title, text, links = extract_html_content(
                response.text
            )

            result["job_title"] = (
                result["job_title"] or title
            )

        if not text.strip():
            result["extraction_status"] = "empty_content"
            return result

        result["description"] = text[:15000]

        result["technologies"] = extract_technologies(text)
        result["experience_mentions"] = extract_experience(text)

        structured = extract_structured_fields(
            text,
            result["job_title"],
            links,
            url
        )

        result.update(structured)

        result["extraction_status"] = "success"

        return result

    except Exception as error:
        result["extraction_status"] = "failed"
        result["error"] = (
            f"{type(error).__name__}: {str(error)}"
        )

        return result


def should_process(job):
    if job.get("status_code") != 200:
        return False

    url = job.get("candidate_url", "")

    if not url:
        return False

    excluded_urls = {
        "https://www.infosys.com/careers/documents/talent-pulse-report-2023.pdf",
        "https://www.linkedin.com/company/reckonsys/jobs/",
        "https://www.reckonsys.com/careers/None"
    }

    if url in excluded_urls:
        return False

    page_type = job.get("page_type")

    # Exclude general career pages and non-job pages.
    if page_type in [
        "APPLICATION_FORM",
        "JOB_LISTING_PORTAL",
        "CAREER_OR_JOB_LISTING_PAGE"
    ]:
        return False

    if page_type in [
        "POSSIBLE_JOB_DETAIL",
        "PDF_JOB_DOCUMENT",
        "INTERNSHIP_PAGE"
    ]:
        return True

async def main():
    with open(INPUT_FILE, encoding="utf-8") as file:
        jobs = json.load(file)

    targets = [
        job for job in jobs
        if should_process(job)
    ]

    # Load previous results to avoid losing records.
    existing = {}
    excluded_page_types = {
        "APPLICATION_FORM",
        "JOB_LISTING_PORTAL",
        "CAREER_OR_JOB_LISTING_PAGE",
    }
    excluded_source_urls = {
        job.get("candidate_url")
        for job in jobs
        if (
            job.get("page_type") in excluded_page_types
            or job.get("candidate_url") in {
                "https://www.infosys.com/careers/documents/talent-pulse-report-2023.pdf",
                "https://www.linkedin.com/company/reckonsys/jobs/",
                "https://www.reckonsys.com/careers/None",
            }
        )
    }

    if OUTPUT_FILE.exists():
        with open(OUTPUT_FILE, encoding="utf-8") as file:
            previous = json.load(file)

        existing = {
            item["source_url"]: item
            for item in previous
            if (
                item.get("source_url")
                and item["source_url"] not in excluded_source_urls
            )
        }

    semaphore = asyncio.Semaphore(4)

    async with httpx.AsyncClient(
        headers={"User-Agent": "CareerRadar/1.0"},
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
    # Merge new records with previously saved records.
    # Preserve successful records if a retry fails.
    for item in results:
        url = item["source_url"]
        previous = existing.get(url)

        if (
            item["extraction_status"] == "failed"
            and previous
            and previous.get("extraction_status") == "success"
        ):
            continue

        existing[url] = item

    merged_results = list(existing.values())
  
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
            merged_results,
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
    print("Target pages:", len(targets))
    print("Successfully extracted:", len(successful))
    print("Failed extractions:", len(failed))
    print("Total records preserved:", len(merged_results))

    for item in successful:
        print("\nCompany:", item["company"])
        print("Title:", item["job_title"])
        print("Location:", item["location"])
        print("Experience:", item["experience_min_years"],
              "-", item["experience_max_years"])
        print("Skills:", item["skills_required"])
        print("Qualifications:", item["required_qualifications"])
        print("Graduation years:", item["graduation_years"])
        print("Application URL:", item["application_url"])
        print("Opportunity:", item["opportunity_type"])
        print("Eligibility:", item["eligibility_status"])

    if failed:
        print("\nFAILED EXTRACTIONS:")

        for item in failed:
            print(item["company"], item["source_url"], item["error"])

    print("\nSaved to:", OUTPUT_FILE)


if __name__ == "__main__":
    asyncio.run(main())