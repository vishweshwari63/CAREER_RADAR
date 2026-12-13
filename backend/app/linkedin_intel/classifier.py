"""Phase 3 — Opportunity classification against the configured candidate profile."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

CANDIDATE_PROFILE_PATH = Path(__file__).resolve().parents[3] / "data" / "candidate_profile.json"

SUSPICIOUS_PATTERNS = (
    (re.compile(r"\b(?:registration|enrollment|training|processing|security)\s+fee\b", re.I), "Requests payment or registration fee"),
    (re.compile(r"\bpay\s+(?:₹|rs\.?|inr|\$)?\s*\d+\b|\bfees?\s+applicable\b", re.I), "Mentions candidate payment requirement"),
    (re.compile(r"\b(?:dm|ping|whatsapp|telegram)\s+(?:for\s+more|me\s+on|at\s+\+?\d|to\s+apply\s+directly)\b", re.I), "Solicits DM/WhatsApp/Telegram instead of official application flow"),
    (re.compile(r"\b100%\s*job\s*guarantee\b|\bguaranteed\s+placement\b|\bpay\s+after\s+placement\b", re.I), "Training/placement advertisement claim"),
)

INTERN_TITLE_RE = re.compile(r"\b(?:intern|internship|internships|summer\s+intern)\b", re.I)
INTERN_CONTEXT_RE = re.compile(
    r"\b(?:internship\s+(?:program|opening|opportunity|position|role)|hiring\s+interns?|"
    r"looking\s+for\s+(?:a\s+)?interns?|summer\s+intern(?:ship)?)\b",
    re.I,
)

# Never treat case-insensitive "get" as a trainee signal.
TRAINEE_RE = re.compile(
    r"\b(?:graduate\s+engineer(?:ing)?\s+trainee|graduate\s+trainee|"
    r"software\s+(?:engineer\s+)?trainee|management\s+trainee)\b",
    re.I,
)
TRAINEE_GET_ACRONYM_RE = re.compile(r"\bGET\b")

FRESHER_RE = re.compile(
    r"\b(?:fresher|freshers|entry[- ]level|campus\s+hiring|new\s+grad(?:uate)?|"
    r"0\s*(?:-|to|–|—)\s*[01]\s*(?:years?|yrs?)|no\s+(?:prior\s+)?experience(?:\s+required)?)\b",
    re.I,
)

EXPERIENCED_TITLE_RE = re.compile(
    r"\b(?:senior|sr\.?|lead|principal|staff|architect|manager|director|head\s+of|vp)\b",
    re.I,
)

EXPERIENCED_TEXT_RE = re.compile(
    r"\b(?:experienced\s+candidates?|minimum\s+[2-9]\+?\s*years?|[2-9]\+\s*years?\s+(?:of\s+)?experience)\b",
    re.I,
)

SOFTWARE_ROLE_RE = re.compile(
    r"\b(?:software|developer|engineer|programmer|sde|full[- ]?stack|frontend|front[- ]?end|"
    r"backend|back[- ]?end|\.net|java|python|react|angular|node|devops|cloud|qa|test(?:ing)?|"
    r"automation|data\s+(?:engineer|analyst|scientist)|web\s+developer|mobile|android|ios|ml|ai)\b",
    re.I,
)

# Explicit software/computing terms used when disambiguating titles that also match non-tech patterns
# (e.g. "Biomedical Engineer" contains "engineer" but is not a software/IT role).
STRICT_SOFTWARE_ROLE_RE = re.compile(
    r"\b(?:software|developer|programmer|sde|full[- ]?stack|frontend|front[- ]?end|"
    r"backend|back[- ]?end|\.net|java|python|react|angular|node|devops|cloud|qa|"
    r"data\s+(?:engineer|analyst|scientist)|web\s+developer|mobile|android|ios|"
    r"machine\s+learning|artificial\s+intelligence|embedded)\b",
    re.I,
)

NON_TECH_ROLE_RE = re.compile(
    r"\b(?:telecaller|bpo|voice\s+process|hr\b|hr\s+recruiter|human\s+resources|talent\s+acquisition|"
    r"field\s+sales|inside\s+sales|sales\s+(?:executive|manager|representative|officer)|sales\s+and\s+marketing|"
    r"business\s+development|bde\b|bdm\b|digital\s+marketing|performance\s+marketing|"
    r"seo\b|social\s+media|content\s+writer|graphic\s+designer|ui/ux\s+designer|"
    r"civil\s+engineer(?:ing)?|mechanical\s+engineer(?:ing)?|biomedical\s+engineer(?:ing)?|"
    r"biotechnology\s+engineer(?:ing)?|chemical\s+engineer(?:ing)?|electrical\s+engineer(?:ing)?|"
    r"accountant|accounts?\s+executive|auditor|chartered\s+accountant|"
    r"executive\s+assistant|customer\s+relationship\s+(?:officer|executive|manager)|"
    r"academic\s+consultant|medical\s+coding|optometry|genetic\s+engineering|"
    r"nurse|pharmacist|lifescience|paramedical|doctor|physician|"
    r"teacher|lecturer|hospitality|chef|logistics|supply\s+chain)\b",
    re.I,
)


def load_candidate_profile() -> dict[str, Any]:
    if CANDIDATE_PROFILE_PATH.exists():
        return json.loads(CANDIDATE_PROFILE_PATH.read_text(encoding="utf-8"))
    return {
        "graduation_year": 2026,
        "degree": "B.E.",
        "branch": "Computer Science and Engineering",
        "experience_years": 0,
        "skills": ["Java", "Python", "React", "JavaScript", "SQL"],
    }


def detect_suspicious_signals(extracted: dict[str, Any], raw_text: str | None = None) -> list[str]:
    text = f"{extracted.get('job_title') or ''}\n{raw_text or ''}"
    flags: list[str] = []
    for pattern, reason in SUSPICIOUS_PATTERNS:
        if pattern.search(text):
            flags.append(reason)

    email = (extracted.get("recruiter_email") or "").lower()
    company = (extracted.get("company_name") or "").lower()
    if email and any(free in email for free in ("@gmail.com", "@yahoo.com", "@outlook.com", "@hotmail.com")):
        if company and not extracted.get("application_url"):
            flags.append(f"Uses personal email ({email}) without official career/ATS application link")

    return flags


def classify_linkedin_opportunity(
    extracted: dict[str, Any],
    *,
    raw_text: str | None = None,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Classify into FRESHER, INTERNSHIP, GRADUATE_TRAINEE, EXPERIENCED, RELEVANT_UNSPECIFIED, NOT_RELEVANT, or SUSPICIOUS_OR_UNVERIFIED."""
    profile = profile or load_candidate_profile()
    target_year = int(profile.get("graduation_year") or 2026)
    profile_skills = {s.lower() for s in (profile.get("skills") or [])}

    title = (extracted.get("job_title") or "").strip()
    text = (raw_text or "").strip()
    combined = f"{title}\n{text}".strip()

    if extracted.get("is_alert_reminder"):
        return {
            "classification": "NOT_RELEVANT",
            "eligibility_match_score": 0,
            "eligibility_reason": (
                "Job-alert reminder, search-results link, or non-job utility link (not an individual job posting)"
            ),
            "suspicious_flags": [],
        }

    suspicious_flags = detect_suspicious_signals(extracted, raw_text=text)
    if suspicious_flags:
        return {
            "classification": "SUSPICIOUS_OR_UNVERIFIED",
            "eligibility_match_score": 0,
            "eligibility_reason": "; ".join(suspicious_flags),
            "suspicious_flags": suspicious_flags,
        }

    # Check non-software roles strictly from job title (never infer IT just from company name or generic 'engineer').
    if title and NON_TECH_ROLE_RE.search(title) and not STRICT_SOFTWARE_ROLE_RE.search(title):
        return {
            "classification": "NOT_RELEVANT",
            "eligibility_match_score": 10,
            "eligibility_reason": (
                f"Non-software role ({title}) outside B.E. CSE fresher profile; preserved in database"
            ),
            "suspicious_flags": [],
        }

    # Graduation year mismatch check
    grad_years = extracted.get("extracted_graduation_years") or []
    if grad_years and target_year not in grad_years:
        return {
            "classification": "NOT_RELEVANT",
            "eligibility_match_score": 15,
            "eligibility_reason": f"Requires batch {grad_years}; excludes {target_year} graduate",
            "suspicious_flags": [],
        }

    # Explicit experience check (never classify missing experience as EXPERIENCED!)
    min_years = extracted.get("experience_min_years")
    min_months = extracted.get("experience_min_months")
    has_explicit_senior_exp = (
        (min_months is not None and min_months >= 24)
        or (min_years is not None and min_years >= 2)
        or bool(EXPERIENCED_TITLE_RE.search(title))
        or bool(EXPERIENCED_TEXT_RE.search(combined))
    )
    if has_explicit_senior_exp:
        return {
            "classification": "EXPERIENCED",
            "eligibility_match_score": 20,
            "eligibility_reason": (
                f"Requires {extracted.get('experience_requirement') or 'senior/2+ yrs experience'}; "
                "ineligible for 0-yr fresher profile"
            ),
            "suspicious_flags": [],
        }

    req_skills = {s.lower() for s in (extracted.get("required_skills") or [])}
    overlap = len(req_skills & profile_skills)
    skill_bonus = min(30, overlap * 8)

    # Internship detection using job-title and explicit internship job-context evidence
    if INTERN_TITLE_RE.search(title) or (INTERN_CONTEXT_RE.search(text) and not EXPERIENCED_TITLE_RE.search(title)):
        score = min(100, 65 + skill_bonus + (10 if target_year in grad_years else 0))
        return {
            "classification": "INTERNSHIP",
            "eligibility_match_score": score,
            "eligibility_reason": (
                f"Internship opportunity compatible with {target_year} student/graduate profile "
                f"({overlap} matching skills)"
            ),
            "suspicious_flags": [],
        }

    # Graduate trainee detection without broad lowercase "get" matching
    is_get_acronym = bool(
        TRAINEE_GET_ACRONYM_RE.search(title)
        and re.search(r"\b(?:trainee|engineer|graduate|fresher)\b", combined, re.I)
    )
    if TRAINEE_RE.search(combined) or is_get_acronym:
        score = min(100, 68 + skill_bonus + (10 if target_year in grad_years else 0))
        return {
            "classification": "GRADUATE_TRAINEE",
            "eligibility_match_score": score,
            "eligibility_reason": f"Graduate/Software Trainee track compatible with {target_year} B.E. CSE profile",
            "suspicious_flags": [],
        }

    has_explicit_fresher = (
        bool(FRESHER_RE.search(combined))
        or (min_months is not None and min_months == 0)
        or (min_years == 0)
        or (target_year in grad_years)
    )
    is_software = bool(SOFTWARE_ROLE_RE.search(title or combined))

    if is_software and has_explicit_fresher:
        score = min(100, 68 + skill_bonus + (10 if target_year in grad_years else 0))
        return {
            "classification": "FRESHER",
            "eligibility_match_score": score,
            "eligibility_reason": (
                f"Fresher/entry-level software role aligned with {target_year} B.E. CSE profile "
                f"({overlap} matching skills)"
            ),
            "suspicious_flags": [],
        }

    if is_software and ((min_months is not None and min_months <= 12) or min_years == 1):
        score = min(90, 55 + skill_bonus)
        return {
            "classification": "FRESHER",
            "eligibility_match_score": score,
            "eligibility_reason": "0-1 / 1 year junior software opening potentially accessible to 2026 fresher",
            "suspicious_flags": [],
        }

    if not title and not is_software:
        return {
            "classification": "NOT_RELEVANT",
            "eligibility_match_score": 10,
            "eligibility_reason": "Missing job title and no software/experience signals",
            "suspicious_flags": [],
        }

    if not is_software:
        return {
            "classification": "NOT_RELEVANT",
            "eligibility_match_score": 10,
            "eligibility_reason": "Non-software role or insufficient technical role signals (kept in database)",
            "suspicious_flags": [],
        }

    # Software role with unspecified experience: keep relevant, never assume FRESHER or EXPERIENCED,
    # and never mark NOT_RELEVANT simply because experience requirements are missing.
    score = min(65, 45 + min(20, overlap * 5))
    return {
        "classification": "RELEVANT_UNSPECIFIED",
        "eligibility_match_score": score,
        "eligibility_reason": (
            "Relevant software/IT role with unspecified experience; candidate eligibility requires verification "
            "(not assumed fresher or experienced)"
        ),
        "suspicious_flags": [],
    }
