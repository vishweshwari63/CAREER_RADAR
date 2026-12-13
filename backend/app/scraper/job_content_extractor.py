import asyncio
import json
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader

from backend.app.matching.job_classifier import (
    classify_job_universal,
    extract_all_skills,
    extract_employment_type,
    extract_experience_details,
    extract_salary,
)
from backend.app.scraper.spa_renderer import (
    SpaBrowserSession,
    needs_spa_fallback,
    render_spa_page,
)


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

QUALIFICATION_PATTERNS = {
    "BE": r"(?<![A-Za-z])B\.?\s*E\.?(?![A-Za-z])",
    "B.Tech": r"(?<![A-Za-z])B\.?\s*Tech\.?(?![A-Za-z])",
    "ME": r"(?<![A-Za-z])M\.?\s*E\.?(?![A-Za-z])",
    "M.Tech": r"(?<![A-Za-z])M\.?\s*Tech\.?(?![A-Za-z])",
    "BCA": r"(?<![A-Za-z])B\.?\s*C\.?\s*A\.?(?![A-Za-z])",
    "MCA": r"(?<![A-Za-z])M\.?\s*C\.?\s*A\.?(?![A-Za-z])",
    "B.Sc": r"(?<![A-Za-z])B\.?\s*Sc\.?(?![A-Za-z])",
    "M.Sc": r"(?<![A-Za-z])M\.?\s*Sc\.?(?![A-Za-z])",
    "B.Com": r"(?<![A-Za-z])B\.?\s*Com\.?(?![A-Za-z])",
    "M.Com": r"(?<![A-Za-z])M\.?\s*Com\.?(?![A-Za-z])",
    "BBA": r"(?<![A-Za-z])B\.?\s*B\.?\s*A\.?(?![A-Za-z])",
    "MBA": r"(?<![A-Za-z])M\.?\s*B\.?\s*A\.?(?![A-Za-z])",
    "CA": r"\b(?:Chartered Accountant|C\.?A\.?)\b",
    "CFA": r"\bC\.?F\.?A\.?\b",
    "LLB": r"(?<![A-Za-z])L\.?\s*L\.?\s*B\.?(?![A-Za-z])",
    "LLM": r"(?<![A-Za-z])L\.?\s*L\.?\s*M\.?(?![A-Za-z])",
    "MBBS": r"\bM\.?B\.?B\.?S\.?\b",
    "B.Pharm": r"\bB\.?\s*Pharm\.?\b",
    "M.Pharm": r"\bM\.?\s*Pharm\.?\b",
    "B.Ed": r"(?<![A-Za-z])B\.?\s*Ed\.?(?![A-Za-z])",
    "PhD": r"(?<![A-Za-z])Ph\.?\s*D\.?(?![A-Za-z])",
    "Diploma": r"\bDiploma\b",
    "Any Graduate": r"\b(?:Any\s+Graduate|Bachelor(?:'s)?\s+Degree|Graduate\s+in\s+any\s+discipline)\b",
}

EXPERIENCE_PATTERN = re.compile(
    r"\b(?:fresher|freshers|entry[- ]?level|"
    r"\d+\s*(?:to|-)\s*\d+\s*(?:years?|yrs?|months?|mos?)|"
    r"\d+\+?\s*(?:years?|yrs?|months?|mos?))\b",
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
        re.IGNORECASE | re.DOTALL
    )

    return match.group(1).strip() if match else ""


def extract_technologies(text):
    return extract_all_skills(text)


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

def extract_experience_range(text, title=None):
    details = extract_experience_details(text, title=title)
    return {
        "min_years": details["experience_min_years"],
        "max_years": details["experience_max_years"],
        "min_months": details["experience_min_months"],
        "max_months": details["experience_max_months"],
        "experience_level": details["experience_level"],
        "original_experience_text": details["original_experience_text"],
    }


def extract_qualifications(text):

    if not text:
        return []

    found = []

    for qualification, pattern in QUALIFICATION_PATTERNS.items():
        if re.search(pattern, text, re.IGNORECASE):
            found.append(qualification)

    return found


def extract_graduation_years(text):

    if not text:
        return []

    normalized = re.sub(
        r"[\u2010-\u2015\u2212]",
        "-",
        text
    )

    year_list = (
        r"20\d{2}"
        r"(?:\s*(?:,|and|&|/|to|-)\s*20\d{2})*"
    )

    patterns = [
        # 2023 graduates / 2022 and 2023 pass-outs
        rf"\b({year_list})\s*"
        r"(?:graduates?|pass-outs?|passouts?)\b",

        # Batch 2022/2023
        rf"\bbatch(?:\s+of)?\s*[:\-]?\s*"
        rf"({year_list})\b",

        # Graduated in 2023 / Passed out in 2022
        rf"\b(?:graduated|passed\s+out)\s+"
        rf"(?:in|during)\s+({year_list})\b",

        # 2022 and 2023 with a minimum of 60%
        rf"\b({year_list})"
        r"(?=\s+with\s+(?:a\s+)?minimum\b)",
    ]

    results = []
    seen = set()

    for pattern in patterns:

        for match in re.finditer(
            pattern,
            normalized,
            re.IGNORECASE
        ):

            value = match.group(1)

            years = re.findall(
                r"\b20\d{2}\b",
                value
            )

            # Expand ranges such as 2018 to 2020.
            if (
                len(years) == 2
                and re.search(r"\bto\b|-", value)
            ):
                first = int(years[0])
                last = int(years[1])

                if first <= last and last - first <= 10:
                    years = [
                        str(year)
                        for year in range(first, last + 1)
                    ]

            for year in years:

                label = f"{year} graduates"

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
    text_lower = (text or "").lower()

    # 1. Explicit training titles.
    training_title_terms = [
        "internship training",
        "training programme",
        "training program",
        "training course",
        "live project training",
        "placement training"
    ]

    if any(term in title_lower for term in training_title_terms):
        return "training_program"

    # 2. Strong indicators of a student training offering.
    training_signals = [
        "college internship credit",
        "internship training",
        "training curriculum",
        "internship modules",
        "training modules",
        "view syllabus",
        "view curriculum",
        "registration is free",
        "request consultation",
        "select your requirement",
        "training center",
        "training centre",
        "short-term",
        "15-day fast track",
        "batch timing",
        "college internship",
        "student registration"
    ]

    training_count = sum(
        signal in text_lower
        for signal in training_signals
    )

    # 3. Explicit recruitment indicators.
    recruitment_signals = [
        "job description",
        "employment type",
        "full-time employment",
        "full time employment",
        "salary range",
        "stipend amount",
        "we are hiring",
        "apply for this role",
        "position responsibilities"
    ]

    recruitment_found = any(
        signal in text_lower
        for signal in recruitment_signals
    )

    # Require multiple training indicators to avoid
    # misclassifying ordinary employer internships.
    if training_count >= 3 and not recruitment_found:
        return "training_program"

    # 4. Exclude generic information pages.
    if title_lower.strip() in [
        "internships",
        "internship",
        "careers",
        "career opportunities",
        "internship opportunities"
    ]:
        return "unknown"

    # 5. Specific internship / apprenticeship opportunities.
    if re.search(r"\b(?:intern(ship)?s?|apprentice(ship)?s?)\b", title_lower):
        return "internship"

    # 6. Graduate / management trainee roles.
    if re.search(r"\b(?:graduate\s+engineer(?:ing)?\s+trainee|graduate\s+trainee|management\s+trainee)\b", title_lower):
        return "graduate_trainee"

    # 7. Employment roles across IT and non-IT industries.
    job_roles = [
        "developer", "engineer", "coordinator",
        "trainer", "designer", "executive",
        "assistant", "writer", "architect",
        "manager", "analyst", "accountant",
        "consultant", "administrator", "technician",
        "specialist", "lead", "scientist", "support",
        "recruiter", "hr", "director", "officer",
        "associate", "representative", "advisor", "auditor",
        "nurse", "doctor", "physician", "pharmacist",
        "therapist", "teacher", "lecturer", "professor",
        "instructor", "lawyer", "advocate", "counsel",
        "paralegal", "supervisor", "operator", "machinist",
        "chef", "buyer", "planner", "controller",
        "clerk", "inspector", "trainee", "illustrator",
        "seo", "marketing", "sales", "presales",
    ]

    if any(role in title_lower for role in job_roles):
        return "employment"

    # 7. Generic career information.
    if any(term in title_lower for term in [
        "career", "careers", "opportunities",
        "talent identification"
    ]):
        return "unknown"

    # 8. Explicit employment indicators.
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

    qualification_source = " ".join(
        part for part in [
            title or "",
            eligibility_text or ""
        ]
        if part
    )

    qualifications = extract_qualifications(
        qualification_source
    )

    graduation_years = extract_graduation_years(
        eligibility_text
    )

    percentages = extract_percentages(
        eligibility_text
    )

    skills_source = " ".join(part for part in [skills_text, text or ""] if part)
    skills = extract_all_skills(skills_source)

    experience = extract_experience_range(text, title=title)
    salary = extract_salary(f"{title or ''}\n{text or ''}")
    opp_type = extract_opportunity_type(text, title)
    emp_type = extract_employment_type(text, title)
    universal = classify_job_universal(
        {
            "job_title": title,
            "description": text,
            "opportunity_type": opp_type,
            "employment_type": emp_type,
            "required_qualifications": qualifications,
            "graduation_years": graduation_years,
            "skills": skills,
        }
    )

    return {
        "location": extract_location(text),
        "experience_min_years": experience["min_years"],
        "experience_max_years": experience["max_years"],
        "experience_min_months": experience["min_months"],
        "experience_max_months": experience["max_months"],
        "experience_level": experience["experience_level"],
        "original_experience_text": experience["original_experience_text"],
        "employment_type": emp_type,
        "industry": universal["industry"],
        "industries": universal["industries"],
        "job_function": universal["job_function"],
        "salary_text": salary["salary_text"],
        "required_qualifications": qualifications,
        "graduation_years": graduation_years,
        "minimum_percentage": percentages,
        "skills_required": skills,
        "application_url": extract_application_url(
            links, source_url
        ),
        "opportunity_type": opp_type,
        "eligibility_status": extract_eligibility(
            eligibility_text,
            graduation_years,
            percentages
        ),
        "candidate_eligibility": universal["candidate_eligibility"],
        "eligibility_reason": universal["eligibility_reason"],
    }


async def inspect_job(
    client,
    job,
    browser_session: SpaBrowserSession | None = None,
):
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
        "location": job.get("location"),
        "experience_min_years": None,
        "experience_max_years": None,
        "required_qualifications": [],
        "graduation_years": [],
        "minimum_percentage": {},
        "skills_required": [],
        "application_url": None,
        "opportunity_type": "unknown",
        "eligibility_status": "UNKNOWN",
        "used_playwright": False,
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
            html_text = response.text or ""
            final_url = str(response.url)

            if needs_spa_fallback(html_text):
                spa_res = await render_spa_page(final_url, browser_session=browser_session)
                if spa_res["ok"] and spa_res["html"]:
                    html_text = spa_res["html"]
                    result["used_playwright"] = True

            title, text, links = extract_html_content(
                html_text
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

        if not structured.get("location") and job.get("location"):
            structured["location"] = job["location"]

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

    return False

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
    ) as client, SpaBrowserSession() as browser_session:

        async def limited_inspection(job):
            async with semaphore:
                return await inspect_job(client, job, browser_session=browser_session)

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