"""Phase 2 — Structured extraction, URL cleaning, and quality scoring for job posts and emails."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse

from backend.app.discovery.job_review_pipeline import ATS_OR_FORM_HOSTS
from backend.app.matching.job_classifier import (
    extract_all_skills,
    extract_experience_details,
)
from backend.app.matching.job_normalizer import normalize_text
from backend.app.scraper.ats_detector import detect_ats_platform
from backend.app.scraper.job_content_extractor import TECHNOLOGIES, extract_graduation_years

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
URL_RE = re.compile(r"https?://[^\s<>()\"'\]]+", re.I)

LINKEDIN_TRACKING_PARAMS = {
    "trk",
    "trkemail",
    "lipi",
    "licu",
    "refid",
    "trackingid",
    "midtoken",
    "midsig",
    "otptoken",
    "eid",
    "ssid",
    "fmid",
    "lg",
    "lgtemp",
    "original_referer",
    "originalsubdomain",
    "ref",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "gh_src",
    "lever-source",
    "source",
    "_hsenc",
    "_hsmi",
    "token",
    "si",
    "s",
}

CAREER_PATH_HINTS = (
    "/career",
    "/careers",
    "/job",
    "/jobs",
    "/opening",
    "/openings",
    "/hiring",
    "/apply",
    "/internship",
    "/internships",
    "/graduate",
    "/vacancy",
    "/vacancies",
    "/position",
    "/positions",
)

GENERIC_NON_JOB_LABELS = {
    "view job",
    "view jobs",
    "view all jobs",
    "see more jobs",
    "see all jobs",
    "apply",
    "apply now",
    "easy apply",
    "learn more",
    "read more",
    "click here",
    "unsubscribe",
    "manage alerts",
    "keep job alert on",
    "jobs similar to",
    "unspecified software role",
    "role not specified",
}

ALERT_REMINDER_SUBJECT_RE = re.compile(
    r"(?:want\s+to\s+continue\s+receiving\s+job\s+alerts|"
    r"manage\s+your\s+job\s+alerts|"
    r"verify\s+your\s+email|"
    r"your\s+job\s+alert\s+will\s+expire)",
    re.I,
)

DIGEST_TAIL_RE = re.compile(
    r"\s+(?:and\s+\d+\s+other\s+jobs?.*|"
    r"\-\s*\d+\s+company\s+alumni.*|"
    r"\-\s*Application\s+Link)\s*$",
    re.I,
)

_COMPANY_HINT_SUFFIX_RE = re.compile(
    r"^([A-Z][A-Za-z0-9&.,'\-]*(?:\s+[A-Z][A-Za-z0-9&.,'\-]*){0,4}?\s+"
    r"(?:Technologies|Technology|Labs|Solutions|Systems|Services|"
    r"Consulting|Consultancy|Analytics|Networks|Enterprises|Industries|"
    r"Pvt\.?\s*Ltd\.?|Private\s+Limited|Limited|Ltd\.?|Inc\.?|Corp\.?|LLP))\s+(.+)$"
)

STIPEND_RE = re.compile(
    r"(?:\b(?:stipend(?:\s+of)?)\s*[:\-]?\s*"
    r"((?:₹|INR|Rs\.?|USD|\$)\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:-|to|–|—)\s*(?:₹|INR|Rs\.?|USD|\$)?\s*\d[\d,]*(?:\.\d+)?)?"
    r"(?:\s*(?:k|K|per\s*month|/\s*(?:month|mo)|p\.?m\.?))?))|"
    r"(\bunpaid\s+internship\b)",
    re.I,
)

SALARY_RE = re.compile(
    r"(?:₹|INR|Rs\.?|USD|\$)\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:-|to|–|—)\s*(?:₹|INR|Rs\.?|USD|\$)?\s*\d[\d,]*(?:\.\d+)?)?"
    r"\s*(?:LPA|lac|lakhs?|k|K|per\s+(?:month|annum|year)|/\s*(?:month|mo|year|yr)|p\.?[am]\.?)?|"
    r"\b\d+(?:\.\d+)?\s*(?:-|to|–|—)\s*\d+(?:\.\d+)?\s*(?:LPA|lakhs?\s+per\s+annum|L)\b|"
    r"\b\d+(?:\.\d+)?\s*LPA\b|"
    r"\b(competitive\s+salary|unpaid\s+internship)\b|"
    r"\b(?:stipend|salary|ctc|package|compensation)\s*[:\-]\s*([^\n;]{3,55})",
    re.I,
)

POSTED_DATE_RE = re.compile(
    r"\b(?:posted(?:[ \t]+on)?|published(?:[ \t]+on)?|date)[ \t]*[:\-][ \t]*([A-Za-z0-9,/\- \t]{4,30})|"
    r"\b(\d+[ \t]+(?:hours?|days?|weeks?|months?)[ \t]+ago)\b",
    re.I,
)

DEADLINE_RE = re.compile(
    r"\b(?:last[ \t]+date(?:[ \t]+to[ \t]+apply)?|apply[ \t]+(?:by|before)|deadline|closing[ \t]+date|closes[ \t]+on)[ \t]*[:\-]?[ \t]*([A-Za-z0-9,/\- \t]{4,35})",
    re.I,
)

ROLE_LABEL_RE = re.compile(
    r"^\s*(?:role|job\s*title|position|hiring\s*for|opening\s*for|profile)\s*[:\-–]\s*(.+)$",
    re.I | re.M,
)

COMPANY_LABEL_RE = re.compile(
    r"^\s*(?:company(?:\s+name)?|organization|employer|hiring\s+company)\s*[:\-–]\s*(.+)$",
    re.I | re.M,
)

LOCATION_LABEL_RE = re.compile(
    r"^\s*(?:location|job\s*location|work\s*location|city|locations)\s*[:\-–]\s*(.+)$",
    re.I | re.M,
)

EXP_LABEL_RE = re.compile(
    r"^\s*(?:experience|exp(?:erience)?\s+required|min(?:imum)?\s+experience)\s*[:\-–]\s*(.+)$",
    re.I | re.M,
)

BATCH_RE = re.compile(
    r"\b(?:(202[0-9](?:\s*(?:,|/|&|and|or|-|–|—|to)\s*202[0-9])*)\s*"
    r"(?:batch|batches|passout|pass-outs?|graduates?|graduating)?|"
    r"(?:batch|batches)\s+(?:of\s+)?(202[0-9](?:\s*(?:,|/|&|and|or|-|–|—|to)\s*202[0-9])*))\b",
    re.I,
)

ANY_GRADUATE_RE = re.compile(
    r"\b(?:any\s+graduate|graduates?\s+from\s+any\s+stream|all\s+graduates?)\b",
    re.I,
)

KNOWN_CITIES: tuple[str, ...] = (
    "Chennai",
    "Bengaluru",
    "Bangalore",
    "Coimbatore",
    "Madurai",
    "Hyderabad",
    "Pune",
    "Mumbai",
    "Delhi",
    "Noida",
    "Gurugram",
    "Gurgaon",
    "Kolkata",
    "Ahmedabad",
    "Kochi",
    "Trichy",
    "Tiruchirappalli",
    "Salem",
    "Vellore",
    "Nagpur",
    "Nashik",
    "Mysuru",
    "Mangalore",
    "Secunderabad",
    "Pan India",
    "Remote",
    "Hybrid",
    "On-site",
)

EXTRA_SKILLS = [
    *TECHNOLOGIES,
    "Spring",
    "Django",
    "Flask",
    "Next.js",
    "REST API",
    "Microservices",
    "Kubernetes",
    "Linux",
    "Express",
    "Tailwind",
    "DSA",
    "SEO",
    "SEM",
    "Google Ads",
    "Digital Marketing",
    "Tally",
    "SAP",
    "Excel",
    "Power BI",
    "Tableau",
    "Figma",
    "AutoCAD",
    "SolidWorks",
    "Embedded C",
    "Recruitment",
    "Sales",
]

_PROSE_ROLE_RE = re.compile(
    r"\b((?:Junior|Senior|Associate|Graduate|Entry[- ]Level|Fresher|Trainee|Lead|Staff)?\s*"
    r"(?:Software|Java|Python|Full[- ]?Stack|Frontend|Front[- ]?End|Backend|Back[- ]?End|"
    r"\.NET|Web|Cloud|QA|Data|Digital\s+Marketing|Performance\s+Marketing|Content|Social\s+Media|"
    r"Business\s+Development|Sales|Inside\s+Sales|Field\s+Sales|HR|Talent\s+Acquisition|"
    r"Human\s+Resources|Finance|Accounts?|Audit|Operations|Supply\s+Chain|Logistics|"
    r"UI/UX|Graphic|Product|Embedded|Mechanical|Electrical|Civil|Technical\s+Support|Customer\s+Support)?\s*"
    r"(?:Developer|Engineer|Trainee|Intern(?:ship)?|Apprentice|Analyst|Programmer|Executive|"
    r"Specialist|Coordinator|Manager|Recruiter|Designer|Accountant|Consultant|Architect|"
    r"Administrator|Officer|Representative|Associate|Supervisor|Tester))\b",
    re.I,
)


def is_generic_job_label(label: str | None) -> bool:
    """Return True when a label is a generic button, URL, or noise rather than a job title."""
    if not label:
        return True
    cleaned = " ".join(label.strip().split())
    if len(cleaned) < 3:
        return True
    lower = cleaned.lower()
    if lower.startswith(("http://", "https://", "www.")):
        return True
    if ALERT_REMINDER_SUBJECT_RE.search(cleaned):
        return True
    if lower.startswith("jobs similar to "):
        return True
    if lower in GENERIC_NON_JOB_LABELS:
        return True
    if re.fullmatch(r"(?:view|apply|see\s+more|click\s+here|read\s+more|save|share)(?:\s+now|\s+job)?", lower):
        return True
    return False


def _unwrap_tracking_redirect(url: str) -> str:
    """Unwrap awstrack.me click-tracking wrappers if they embed a real destination URL."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.endswith("awstrack.me") and "/L0/" in parsed.path:
        tail = parsed.path.split("/L0/", 1)[1]
        # Path typically looks like https:%2F%2Fwww.linkedin.com%2F.../1/0109...
        encoded_dest = tail.split("/1/", 1)[0]
        decoded = unquote(encoded_dest)
        if decoded.startswith(("http://", "https://")):
            return decoded
    return url


def clean_extracted_url(url: str | None) -> str | None:
    if not url:
        return None
    raw = url.strip().rstrip(".,;)>]}")
    if not raw.lower().startswith(("http://", "https://")):
        return None
    raw = _unwrap_tracking_redirect(raw)
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None

    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path

    # Canonicalize LinkedIn job alert URLs while preserving meaningful job IDs.
    is_li = netloc == "linkedin.com" or netloc.endswith(".linkedin.com")
    if is_li:
        path = re.sub(r"^/comm/jobs/view/", "/jobs/view/", path, flags=re.I)
        if netloc == "linkedin.com":
            netloc = "www.linkedin.com"
        # For /jobs/view/<id>, keep only meaningful non-tracking params (none needed)
        if re.match(r"^/jobs/view/\d+", path, re.I):
            path = path.rstrip("/") + "/"
            return urlunparse((scheme, netloc, path, "", "", ""))

    kept_query = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=True):
        kl = k.lower()
        if kl in LINKEDIN_TRACKING_PARAMS or kl.startswith("utm_"):
            continue
        # Strip opaque LinkedIn alert tokens even if mixed-case
        if is_li and ("token" in kl and kl != "currentjobid"):
            continue
        kept_query.append((k, v))

    cleaned = parsed._replace(
        scheme=scheme,
        netloc=netloc,
        path=path,
        query=urlencode(kept_query),
        fragment="",
    )
    return urlunparse(cleaned)


def extract_linkedin_job_id(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = clean_extracted_url(url) or url
    m = re.search(r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/?#]*-)?(\d+)", cleaned, re.I)
    if m:
        return m.group(1)
    q = dict(parse_qsl(urlparse(cleaned).query))
    if q.get("currentJobId") and q["currentJobId"].isdigit():
        return q["currentJobId"]
    return None


def extract_urls(text: str | None) -> list[str]:
    if not text:
        return []
    seen: set[str] = set()
    urls: list[str] = []
    for match in URL_RE.findall(text):
        cleaned = clean_extracted_url(match)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)
    return urls


def is_linkedin_url(url: str | None) -> bool:
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower()
    return host == "linkedin.com" or host.endswith(".linkedin.com")


NON_JOB_UTILITY_HOSTS = {
    "apps.microsoft.com",
    "itunes.apple.com",
    "apps.apple.com",
    "play.google.com",
}

REDIRECT_TRACKING_HOSTS = {
    "awstrack.me",
    "lnkd.in",
    "bit.ly",
    "tinyurl.com",
    "t.co",
}


def classify_single_url(url: str | None) -> str:
    """Categorize a single URL cleanly without treating LinkedIn posts or app links as career URLs."""
    if not url or not str(url).strip():
        return "MALFORMED_OR_MISSING_URL"
    raw = str(url).strip()
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return "MALFORMED_OR_MISSING_URL"
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()

    if any(host == r or host.endswith("." + r) for r in REDIRECT_TRACKING_HOSTS):
        return "REDIRECT_WRAPPED_URL"

    if any(host == h or host.endswith("." + h) for h in NON_JOB_UTILITY_HOSTS):
        return "NON_JOB_UTILITY_URL"
    if "/subscription/" in path or "/unsubscribe" in path or "/psettings" in path:
        return "NON_JOB_UTILITY_URL"

    if is_linkedin_url(raw):
        if "/jobs/search" in path or "/comm/jobs/search" in path or "/jobs/collections" in path:
            return "LINKEDIN_SEARCH_RESULTS_URL"
        if "/jobs/view/" in path or "/comm/jobs/view/" in path:
            return "LINKEDIN_JOB_URL"
        if "/posts/" in path or "/feed/update/" in path:
            return "LINKEDIN_POST_URL"
        return "LINKEDIN_OTHER_URL"

    ats = detect_ats_platform(raw)
    is_known_ats_host = any(host == h or host.endswith("." + h) for h in ATS_OR_FORM_HOSTS)
    if (ats and ats != "Custom") or is_known_ats_host:
        return "ATS_URL"
    if any(h in path for h in CAREER_PATH_HINTS):
        return "OFFICIAL_CAREER_URL"
    return "OTHER_EXTERNAL_URL"


def classify_urls(urls: list[str]) -> dict[str, Any]:
    linkedin_urls: list[str] = []
    linkedin_job_urls: list[str] = []
    linkedin_post_urls: list[str] = []
    search_results_urls: list[str] = []
    non_job_utility_urls: list[str] = []
    ats_urls: list[str] = []
    official_career_urls: list[str] = []
    other_urls: list[str] = []

    for u in urls:
        kind = classify_single_url(u)
        if kind in {"LINKEDIN_JOB_URL", "LINKEDIN_POST_URL", "LINKEDIN_SEARCH_RESULTS_URL", "LINKEDIN_OTHER_URL"}:
            linkedin_urls.append(u)
            if kind == "LINKEDIN_JOB_URL":
                linkedin_job_urls.append(u)
            elif kind == "LINKEDIN_POST_URL":
                linkedin_post_urls.append(u)
            elif kind == "LINKEDIN_SEARCH_RESULTS_URL":
                search_results_urls.append(u)
            continue
        if kind == "NON_JOB_UTILITY_URL":
            non_job_utility_urls.append(u)
            continue
        if kind == "ATS_URL":
            ats_urls.append(u)
            continue
        if kind == "OFFICIAL_CAREER_URL":
            official_career_urls.append(u)
            continue
        other_urls.append(u)

    career_or_ats_urls = [*ats_urls, *official_career_urls]
    return {
        "linkedin_urls": linkedin_urls,
        "linkedin_job_urls": linkedin_job_urls,
        "linkedin_post_urls": linkedin_post_urls,
        "search_results_urls": search_results_urls,
        "non_job_utility_urls": non_job_utility_urls,
        "ats_urls": ats_urls,
        "official_career_urls": official_career_urls,
        "career_or_ats_urls": career_or_ats_urls,
        "other_urls": other_urls,
    }


def extract_skills_from_text(text: str | None) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    seen_lower: set[str] = set()
    for skill in [*EXTRA_SKILLS, *extract_all_skills(text)]:
        pattern = rf"(?<![A-Za-z0-9+#]){re.escape(skill)}(?![A-Za-z0-9+#])"
        if re.search(pattern, text, re.I):
            lower = skill.lower()
            if lower not in seen_lower:
                seen_lower.add(lower)
                found.append(skill)
    return found


def parse_email_subject(subject: str | None) -> dict[str, Any]:
    """Parse structured company, job_title, and location cues from an email subject."""
    raw = " ".join((subject or "").split()).strip()
    if not raw:
        return {"company": None, "job_title": None, "location": None, "is_digest": False, "is_reminder": False}

    if ALERT_REMINDER_SUBJECT_RE.search(raw):
        return {"company": None, "job_title": None, "location": None, "is_digest": False, "is_reminder": True}

    is_digest = bool(re.search(r"\band\s+\d+\s+other\s+jobs?\b|\bnew\s+jobs?\s+similar\s+to\b", raw, re.I))

    cleaned = re.sub(r"^(?:Fwd|Re|LinkedIn\s+Job\s+Alert|Job\s+Alert)\s*:\s*", "", raw, flags=re.I).strip()
    cleaned = re.sub(r"^New\s+jobs?\s+similar\s+to\s+", "", cleaned, flags=re.I).strip()
    cleaned = DIGEST_TAIL_RE.sub("", cleaned).strip()

    # 1. "You may be a fit for <Company>'s <Role> role"
    fit_m = re.match(
        r"^You\s+may\s+be\s+a\s+fit\s+for\s+(.+?)[’']s?\s+(.+?)\s+role\b",
        cleaned,
        re.I,
    )
    if fit_m:
        return {
            "company": fit_m.group(1).strip(),
            "job_title": fit_m.group(2).strip(),
            "location": None,
            "is_digest": is_digest,
            "is_reminder": False,
        }

    # 2. "<Company> is hiring (for) (a/an) <Role> (role)"
    hiring_m = re.match(
        r"^(.+?)\s+is\s+hiring(?:\s+for)?(?:\s*[:\-]\s*|\s+(?:a|an)\s+|\s+)(.+?)(?:\s+role)?$",
        cleaned,
        re.I,
    )
    if hiring_m:
        comp = hiring_m.group(1).strip()
        role = hiring_m.group(2).strip()
        if not is_generic_job_label(role):
            return {
                "company": comp,
                "job_title": role,
                "location": None,
                "is_digest": is_digest,
                "is_reminder": False,
            }

    # 3. "<Role> – <Company> – <Location>" or "<Role> | <Company> | <Location>"
    sep_parts = [p.strip() for p in re.split(r"\s+[–—|\-]\s+", cleaned) if p.strip()]
    if len(sep_parts) == 3 and not is_generic_job_label(sep_parts[0]):
        return {
            "job_title": sep_parts[0],
            "company": sep_parts[1],
            "location": sep_parts[2],
            "is_digest": is_digest,
            "is_reminder": False,
        }

    # 4. "<Role> at <Company> (in <Location>)"
    at_loc_m = re.match(r"^(.+?)\s+at\s+(.+?)\s+in\s+(.+)$", cleaned, re.I)
    if at_loc_m and not is_generic_job_label(at_loc_m.group(1)):
        return {
            "job_title": at_loc_m.group(1).strip(),
            "company": at_loc_m.group(2).strip(),
            "location": at_loc_m.group(3).strip(),
            "is_digest": is_digest,
            "is_reminder": False,
        }

    at_m = re.match(r"^(.+?)\s+at\s+(.+)$", cleaned, re.I)
    if at_m and not is_generic_job_label(at_m.group(1)):
        return {
            "job_title": at_m.group(1).strip(),
            "company": at_m.group(2).strip(),
            "location": None,
            "is_digest": is_digest,
            "is_reminder": False,
        }

    # 5. "<CompanyWithSuffix> <Role>" e.g. "Trioangle Technologies Digital Marketing Executive"
    comp_prefix_m = _COMPANY_HINT_SUFFIX_RE.match(cleaned)
    if comp_prefix_m:
        comp = comp_prefix_m.group(1).strip()
        role = comp_prefix_m.group(2).strip()
        if not is_generic_job_label(role):
            return {
                "company": comp,
                "job_title": role,
                "location": None,
                "is_digest": is_digest,
                "is_reminder": False,
            }

    # 6. "<Company> <KnownRole>" when an explicit role phrase appears at the end
    role_tail_m = re.search(
        r"^([A-Z][A-Za-z0-9&.,'\-]{1,40})\s+"
        r"((?:Java|Python|Full[- ]?Stack|Frontend|Backend|Software|Associate|Junior|Senior|"
        r"Digital\s+Marketing|Business\s+Development|Sales|HR|Data)\s+.{3,50})$",
        cleaned,
    )
    if role_tail_m and not is_generic_job_label(role_tail_m.group(2)):
        return {
            "company": role_tail_m.group(1).strip(),
            "job_title": role_tail_m.group(2).strip(),
            "location": None,
            "is_digest": is_digest,
            "is_reminder": False,
        }

    # Never blindly assume the full email subject is a job title if it looks like a sentence/alert header.
    word_count = len(cleaned.split())
    if (
        not is_digest
        and word_count <= 7
        and not is_generic_job_label(cleaned)
        and _PROSE_ROLE_RE.search(cleaned)
    ):
        return {"company": None, "job_title": cleaned, "location": None, "is_digest": False, "is_reminder": False}

    return {"company": None, "job_title": None, "location": None, "is_digest": is_digest, "is_reminder": False}


def _infer_company_and_role_from_prose(text: str) -> tuple[str | None, str | None]:
    company: str | None = None
    role: str | None = None

    m_role = ROLE_LABEL_RE.search(text)
    if m_role:
        cand = m_role.group(1).strip().rstrip(".")
        if not is_generic_job_label(cand):
            role = cand

    m_comp = COMPANY_LABEL_RE.search(text)
    if m_comp:
        company = m_comp.group(1).strip().rstrip(".")

    # Handle LinkedIn card pattern: "Jobs similar to | <Role> | at | <Company>"
    if not company or not role:
        sim_m = re.search(
            r"Jobs\s+similar\s+to\s*\|\s*([^|\n]{3,90}?)\s*\|\s*at\s*\|\s*([^|\n]{2,70})",
            text,
            re.I,
        )
        if sim_m:
            cand_role = sim_m.group(1).strip()
            cand_comp = sim_m.group(2).strip()
            if not role and not is_generic_job_label(cand_role):
                role = cand_role
            if not company and cand_comp.lower() not in {"at", "in"}:
                company = cand_comp

    if not company or not role:
        at_match = re.search(
            r"\b(?:hiring|looking\s+for|seeking|recruiting)\s+(?:a|an)?\s*([A-Za-z0-9.+#/\s\-]{3,65}?)\s+(?:at|with|for)\s+([A-Z][A-Za-z0-9&.,\s\-]{2,55})",
            text,
        )
        if at_match:
            cand_role = at_match.group(1).strip()
            if not role and not is_generic_job_label(cand_role):
                role = cand_role
            company = company or at_match.group(2).strip().rstrip(".,;!")

    if not role:
        role_match = _PROSE_ROLE_RE.search(text)
        if role_match:
            cand = " ".join(role_match.group(1).split())
            if not is_generic_job_label(cand):
                role = cand

    return company, role


def _extract_locations(text: str, location_hint: str | None) -> str | None:
    if location_hint and location_hint.strip():
        cleaned_hint = " ".join(location_hint.split()).strip(" ·•|-")
        if cleaned_hint and cleaned_hint.lower() not in {"at", "in", "on", "view job", "easy apply"}:
            return cleaned_hint

    loc_match = LOCATION_LABEL_RE.search(text)
    if loc_match:
        cand = " ".join(loc_match.group(1).split()).strip(" ·•|-.")
        if cand:
            return cand

    found: list[str] = []
    seen: set[str] = set()
    for city in KNOWN_CITIES:
        if re.search(rf"\b{re.escape(city)}\b", text, re.I):
            canon = "Bengaluru" if city.lower() == "bangalore" else (
                "Gurugram" if city.lower() == "gurgaon" else city
            )
            if canon.lower() not in seen:
                seen.add(canon.lower())
                found.append(canon)
    return ", ".join(found) if found else None


def _extract_graduation_info(text: str) -> tuple[list[int], str | None]:
    grad_years: list[int] = []
    for item in extract_graduation_years(text) or []:
        for yr in re.findall(r"\b202[0-9]\b", str(item)):
            grad_years.append(int(yr))

    for match in BATCH_RE.finditer(text):
        segment = match.group(1) or match.group(2) or ""
        years_in_seg = [int(y) for y in re.findall(r"\b202[0-9]\b", segment)]
        if len(years_in_seg) == 2 and re.search(r"(?:-|–|—|\bto\b)", segment, re.I):
            lo, hi = years_in_seg[0], years_in_seg[1]
            if lo <= hi and hi - lo <= 8:
                grad_years.extend(range(lo, hi + 1))
                continue
        grad_years.extend(years_in_seg)

    unique_years = sorted(set(grad_years))
    if unique_years:
        return unique_years, ", ".join(str(y) for y in unique_years)

    if ANY_GRADUATE_RE.search(text):
        return [], "Any graduate"

    return [], None


def _extract_salary_and_stipend(text: str) -> tuple[str | None, str | None]:
    stipend: str | None = None
    stip_m = STIPEND_RE.search(text)
    if stip_m:
        stipend = (stip_m.group(1) or stip_m.group(2) or "").strip()

    salary: str | None = None
    sal_m = SALARY_RE.search(text)
    if sal_m:
        raw_sal = sal_m.group(0).strip()
        salary = re.sub(
            r"^(?:stipend|salary|ctc|package|compensation)\s*[:\-]\s*",
            "",
            raw_sal,
            flags=re.I,
        ).strip()

    if not salary and stipend:
        salary = stipend
    return salary, stipend


def extract_opportunity_fields(
    *,
    raw_text: str | None = None,
    post_url: str | None = None,
    title_hint: str | None = None,
    company_hint: str | None = None,
    location_hint: str | None = None,
    application_url_hint: str | None = None,
    career_page_url_hint: str | None = None,
    posted_date_hint: str | None = None,
    raw_subject: str | None = None,
) -> dict[str, Any]:
    """Extract structured Phase 2 attributes from LinkedIn post text, URLs, or emails."""
    text = (raw_text or "").strip()
    combined_for_urls = "\n".join(
        p for p in [text, post_url or "", application_url_hint or "", career_page_url_hint or ""] if p
    )
    urls = extract_urls(combined_for_urls)
    url_groups = classify_urls(urls)

    subj_parsed = parse_email_subject(raw_subject)
    non_job_only_urls = bool(urls) and not (
        url_groups["linkedin_job_urls"]
        or url_groups["linkedin_post_urls"]
        or url_groups["career_or_ats_urls"]
        or url_groups["other_urls"]
    )
    is_alert_reminder = bool(subj_parsed["is_reminder"]) or non_job_only_urls
    if is_alert_reminder:
        inferred_company, inferred_role = None, None
    else:
        inferred_company, inferred_role = _infer_company_and_role_from_prose(text)

    clean_title_hint = (title_hint or "").strip()
    if is_generic_job_label(clean_title_hint):
        clean_title_hint = ""

    clean_company_hint = (company_hint or "").strip()
    if clean_company_hint.lower() in {"at", "in", "easy apply", "view job", "apply now"}:
        clean_company_hint = ""

    if is_alert_reminder:
        company_name = None
        job_title = None
    else:
        company_name = (
            clean_company_hint
            or inferred_company
            or (subj_parsed["company"] if not subj_parsed["is_digest"] else None)
            or ""
        ).strip() or None

        job_title = (
            clean_title_hint
            or inferred_role
            or (subj_parsed["job_title"] if not subj_parsed["is_digest"] else None)
            or ""
        ).strip() or None

    # Clean trailing location clauses if accidentally glued onto title (e.g. "Role in City")
    if job_title and re.search(r"\s+in\s+(?:Chennai|Bengaluru|Bangalore|Coimbatore|Madurai|Hyderabad|Pune|Mumbai)\b", job_title, re.I):
        m_loc_title = re.match(r"^(.+?)\s+in\s+([A-Za-z,\s]+)$", job_title, re.I)
        if m_loc_title and not location_hint:
            job_title = m_loc_title.group(1).strip()
            location_hint = m_loc_title.group(2).strip()

    location = _extract_locations(text, location_hint or subj_parsed.get("location"))

    exp_label = EXP_LABEL_RE.search(text)
    exp_details = extract_experience_details(text, title=job_title)
    min_months = exp_details.get("experience_min_months")
    max_months = exp_details.get("experience_max_months")
    min_years = exp_details.get("experience_min_years")
    max_years = exp_details.get("experience_max_years")

    if exp_label:
        experience_requirement = exp_label.group(1).strip()
    elif exp_details.get("original_experience_text"):
        experience_requirement = exp_details["original_experience_text"]
    elif re.search(r"\bexperienced\s+candidates?\b", text, re.I):
        experience_requirement = "Experienced candidates"
    elif re.search(r"\bno\s+(?:prior\s+)?experience\s+required\b|\bfreshers?\b", text, re.I):
        experience_requirement = "Freshers / 0 years"
    else:
        experience_requirement = None

    grad_years, graduation_year_eligibility = _extract_graduation_info(text)
    salary, stipend = _extract_salary_and_stipend(text)

    emails = EMAIL_RE.findall(text)
    recruiter_email = emails[0] if emails else None

    posted_date = (posted_date_hint or "").strip() or None
    if not posted_date:
        m_post = POSTED_DATE_RE.search(text)
        if m_post:
            posted_date = (m_post.group(1) or m_post.group(2) or "").strip()

    m_deadline = DEADLINE_RE.search(text)
    deadline = m_deadline.group(1).strip().rstrip(".") if m_deadline else None

    clean_post_url = clean_extracted_url(post_url)
    if not clean_post_url and url_groups["linkedin_urls"]:
        clean_post_url = url_groups["linkedin_urls"][0]

    clean_career_url = clean_extracted_url(career_page_url_hint)
    if clean_career_url and classify_single_url(clean_career_url) not in {"ATS_URL", "OFFICIAL_CAREER_URL", "OTHER_EXTERNAL_URL"}:
        clean_career_url = None
    if not clean_career_url and url_groups["career_or_ats_urls"]:
        clean_career_url = url_groups["career_or_ats_urls"][0]

    # Never assume an arbitrary URL, LinkedIn post URL, search-results URL, or app-store/unsubscribe URL
    # is an official application link.
    clean_app_url = clean_extracted_url(application_url_hint)
    if clean_app_url:
        app_kind = classify_single_url(clean_app_url)
        if app_kind in {"LINKEDIN_POST_URL", "LINKEDIN_SEARCH_RESULTS_URL", "NON_JOB_UTILITY_URL"}:
            clean_app_url = None
        elif clean_app_url in url_groups["other_urls"] and not application_url_hint:
            clean_app_url = None
    if not clean_app_url and not is_alert_reminder:
        if url_groups["ats_urls"]:
            clean_app_url = url_groups["ats_urls"][0]
        elif url_groups["official_career_urls"]:
            clean_app_url = url_groups["official_career_urls"][0]
        elif clean_post_url and classify_single_url(clean_post_url) == "LINKEDIN_JOB_URL":
            clean_app_url = clean_post_url

    skills = extract_skills_from_text(f"{job_title or ''}\n{text}")

    quality_checks = {
        "company_identified": bool(company_name),
        "job_title_identified": bool(job_title),
        "location_identified": bool(location),
        "application_url_identified": bool(clean_app_url),
        "experience_identified": bool(experience_requirement),
        "graduation_eligibility_identified": bool(graduation_year_eligibility),
    }
    quality_score = sum(1 for v in quality_checks.values() if v)
    extraction_quality = {
        "score": quality_score,
        "max_score": len(quality_checks),
        "grade": "HIGH" if quality_score >= 5 else ("MEDIUM" if quality_score >= 3 else "LOW"),
        "checks": quality_checks,
        "missing_fields": [k for k, ok in quality_checks.items() if not ok],
    }

    return {
        "company_name": company_name,
        "job_title": job_title,
        "normalized_title": normalize_text(job_title or ""),
        "location": location,
        "experience_requirement": experience_requirement,
        "experience_min_years": min_years,
        "experience_max_years": max_years,
        "experience_min_months": min_months,
        "experience_max_months": max_months,
        "graduation_year_eligibility": graduation_year_eligibility,
        "extracted_graduation_years": grad_years,
        "required_skills": skills,
        "salary": salary,
        "stipend": stipend,
        "application_url": clean_app_url,
        "career_page_url": clean_career_url,
        "recruiter_email": recruiter_email,
        "original_post_url": clean_post_url,
        "posted_date": posted_date,
        "deadline": deadline,
        "is_alert_reminder": is_alert_reminder,
        "discovered_urls": urls,
        "url_classification": url_groups,
        "extraction_quality": extraction_quality,
    }
