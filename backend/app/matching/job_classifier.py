"""Universal job classification for experience, industry, function, salary, and candidate eligibility.

Design principles:
1. Never exclude a job because it is non-IT or experienced.
2. Never assume every role at an IT company is an IT job.
3. Never classify an unknown industry as IT by default.
4. Never infer unspecified experience as fresher eligibility.
5. Candidate eligibility is evaluated independently of job validity and storage.
"""

from __future__ import annotations

import re
from typing import Any

from backend.app.matching.profile import load_candidate_profile

INDUSTRY_GROUPS: tuple[str, ...] = (
    "IT and Software",
    "Engineering",
    "Electronics and Embedded Systems",
    "Data and Analytics",
    "Finance and Accounting",
    "HR and Recruitment",
    "Sales and Marketing",
    "Business and Operations",
    "Banking and Insurance",
    "Healthcare",
    "Manufacturing",
    "Logistics and Supply Chain",
    "Customer and Technical Support",
    "Design and Creative",
    "Education",
    "Research and Development",
    "Hospitality and Tourism",
    "Legal and Compliance",
    "Government and Public Sector",
    "Internships and Apprenticeships",
)

EXPERIENCE_LEVELS: tuple[str, ...] = (
    "FRESHER",
    "ENTRY_LEVEL",
    "INTERNSHIP",
    "JUNIOR_MID",
    "MID_LEVEL",
    "SENIOR",
    "LEAD_PRINCIPAL",
    "NOT_SPECIFIED",
)

EMPLOYMENT_TYPES: tuple[str, ...] = (
    "FULL_TIME",
    "PART_TIME",
    "INTERNSHIP",
    "CONTRACT",
    "APPRENTICESHIP",
    "FREELANCE",
    "TEMPORARY",
    "TRAINEE",
    "UNKNOWN",
)

CANDIDATE_ELIGIBILITY_STATES: tuple[str, ...] = (
    "ELIGIBLE",
    "POTENTIALLY_ELIGIBLE",
    "NEEDS_REVIEW",
    "NOT_ELIGIBLE",
    "UNKNOWN",
)

# Company history / marketing boilerplate that must not be parsed as required job experience.
_COMPANY_HISTORY_RE = re.compile(
    r"\b(?:over\s+the\s+past|for\s+the\s+past|for\s+over|in\s+the\s+last|past\s+|"
    r"legacy\s+of|celebrating|established|founded|in\s+business\s+for|"
    r"years\s+in\s+business|years\s+of\s+(?:excellence|legacy|trust|innovation|success|industry\s+presence)|"
    r"aged\s+|age\s+of|years\s+or\s+older|years\s+ago)\b",
    re.I,
)

_LABELED_EXP_RE = re.compile(
    r"(?im)\b(?:experience\s*(?:required|level|range)?|min(?:imum)?\s*experience|work\s*experience|exp\.?)"
    r"\s*[:\-–—]\s*"
    r"(freshers?(?:\s*/\s*entry[- ]?level)?|entry[- ]?level|not\s+specified|"
    r"\d{1,2}\s*(?:-|–|—|to)\s*\d{1,2}\s*(?:months?|mos?|years?|yrs?)|"
    r"\d{1,2}\s*\+?\s*(?:months?|mos?|years?|yrs?)|"
    r"0\s*(?:-|to)\s*1\s*(?:years?|yrs?))",
)

_MONTH_RANGE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*(?:months?|mos?)\b",
    re.I,
)
_MONTH_SINGLE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*(\+)?\s*(?:months?|mos?)\b",
    re.I,
)
_YEAR_RANGE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*(?:years?|yrs?)\b",
    re.I,
)
_YEAR_SINGLE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*(\+)?\s*(?:years?|yrs?)\b",
    re.I,
)
_FRESHER_EXPLICIT_RE = re.compile(
    r"\b(?:freshers?|entry[- ]?level|no\s+prior\s+experience|no\s+experience\s+required|"
    r"without\s+prior\s+experience|0\s*(?:years?|yrs?)\s*(?:of\s+)?experience)\b",
    re.I,
)

_SALARY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:₹|INR|Rs\.?)\s*\d[\d,]*(?:\.\d+)?\s*(?:k|K|L|lac|lakh|lakhs|LPA|cr)?\s*"
        r"(?:(?:-|–|—|to)\s*(?:₹|INR|Rs\.?)?\s*\d[\d,]*(?:\.\d+)?\s*(?:k|K|L|lac|lakh|lakhs|LPA|cr)?)?"
        r"(?:\s*(?:per\s*(?:annum|year|month)|/\s*(?:year|yr|month|mo|annum)|p\.?a\.?|p\.?m\.?))?",
        re.I,
    ),
    re.compile(
        r"\b\d+(?:\.\d+)?\s*(?:-|–|—|to)\s*\d+(?:\.\d+)?\s*(?:LPA|lakhs?\s*(?:per\s*annum)?)\b",
        re.I,
    ),
    re.compile(
        r"(?:CTC|Salary|Compensation|Stipend|Pay)\s*[:\-–—]\s*"
        r"(?!competitive\b|best\s+in\s+industry\b|not\s+disclosed\b|negotiable\b|as\s+per\b)"
        r"([₹$€£]?\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:-|–|—|to)\s*[₹$€£]?\s*\d[\d,]*(?:\.\d+)?)?"
        r"\s*(?:k|K|LPA|INR|USD|per\s*(?:month|annum|year)|/\s*(?:mo|month|yr|year))?)",
        re.I,
    ),
    re.compile(
        r"\$\s*\d[\d,]*(?:k|K)?\s*(?:(?:-|–|—|to)\s*\$?\s*\d[\d,]*(?:k|K)?)?"
        r"(?:\s*(?:per\s*(?:year|annum|month|hour)|/\s*(?:yr|year|mo|hr)))?",
        re.I,
    ),
)

_EXTENDED_TECH_AND_SKILLS: tuple[str, ...] = (
    "Java", "Spring Boot", "Python", "React", "Angular", "JavaScript", "TypeScript",
    "Node.js", "FastAPI", "Django", "Flask", "SQL", "MySQL", "PostgreSQL", "MongoDB",
    "HTML", "CSS", "Docker", "Kubernetes", "AWS", "Azure", "GCP", "Selenium", "Playwright",
    "C#", ".NET", "C++", "C", "Go", "Ruby", "PHP", "Swift", "Kotlin",
    "Machine Learning", "Artificial Intelligence", "Deep Learning", "GenAI", "LLM", "NLP",
    "Git", "Vue", "Linux", "Terraform", "CI/CD",
    "Power BI", "Tableau", "Looker", "Excel", "Data Analysis", "ETL", "Spark", "Hadoop",
    "Embedded C", "RTOS", "Verilog", "VHDL", "FPGA", "LabVIEW", "MATLAB", "PLC", "SCADA",
    "AutoCAD", "SolidWorks", "CATIA", "ANSYS", "PCB Design", "IoT", "Microcontrollers",
    "Tally", "SAP", "QuickBooks", "GST", "Taxation", "Auditing", "Financial Modeling",
    "Accounting", "Bookkeeping", "Payroll", "Recruitment", "Talent Acquisition", "HRIS",
    "SEO", "SEM", "Google Ads", "Digital Marketing", "CRM", "Salesforce", "B2B Sales",
    "Lead Generation", "Supply Chain", "Logistics", "Procurement", "Inventory Management",
    "Six Sigma", "Lean Manufacturing", "GMP", "Clinical Research", "Pharmacovigilance",
    "Figma", "Adobe Photoshop", "Illustrator", "UI/UX", "After Effects",
    "Legal Research", "Contract Management", "Regulatory Compliance",
)

# Multi-industry classification rules: (industry_name, title_patterns, description_patterns)
# Title patterns carry strong weight; description patterns require >=2 hits or 1 strong hit if title is ambiguous.
_INDUSTRY_RULES: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = [
    (
        "IT and Software",
        (
            r"\b(?:software|developer|programmer|full[- ]?stack|frontend|front[- ]?end|backend|back[- ]?end|"
            r"devops|sre|site\s+reliability|cloud\s+engineer|qa\s+engineer|tester|testing\s+engineer|"
            r"automation\s+test|web\s+developer|mobile\s+developer|android|ios|react|angular|java|"
            r"python|node\.?js|\.net|php|ruby|rust|golang|system\s+engineer|linux\s+system|"
            r"windows\s+system|database\s+engineer|network\s+security|cyber\s*security|noc\s+engineer|"
            r"it\s+monitoring|system\s+admin(?:istrator)?|backup\s+engineer|solution\s+architect|"
            r"software\s+architect|appian|sap\s+abap|test\s+lead|netsuite\s+technical)\b",
        ),
        (
            r"\b(?:software\s+development|microservices|rest\s+api|ci/cd|kubernetes|docker|spring\s+boot|"
            r"full\s+stack|object[- ]oriented|backend\s+services|frontend\s+framework|source\s+code)\b",
        ),
    ),
    (
        "Electronics and Embedded Systems",
        (
            r"\b(?:embedded|firmware|fpga|asic|vlsi|semiconductor|rtl|verilog|vhdl|pcb|hardware\s+engineer|"
            r"hardware\s*&\s*lab|labview|iot|microcontroller|avionics|rf\s+engineer|electronics\s+engineer|"
            r"ece\b|eee\b)\b",
        ),
        (
            r"\b(?:embedded\s+c|rtos|fpga|semiconductor|oscilloscope|hardware\s+testing|board\s+bring[- ]?up|"
            r"spi|i2c|uart|can\s+bus|microcontroller|pcb\s+layout)\b",
        ),
    ),
    (
        "Data and Analytics",
        (
            r"\b(?:data\s+scientist|data\s+analyst|data\s+engineer|data\s+engineering|data\s*&\s*database|"
            r"business\s+intelligence|power\s+bi|looker|tableau|machine\s+learning|ai/ml|ai\s+engineer|"
            r"analytics|big\s+data|etl\s+developer|oracle\s+data\s+integrator|mlops)\b",
        ),
        (
            r"\b(?:data\s+pipeline|data\s+warehouse|predictive\s+modeling|statistical\s+analysis|"
            r"machine\s+learning\s+models|snowflake|bigquery|data\s+visualization)\b",
        ),
    ),
    (
        "Finance and Accounting",
        (
            r"\b(?:accountant|accounts?\s+executive|account\s+assistant|chartered\s+accountant|\bca\b|"
            r"finance\s+(?:manager|analyst|executive|associate)|financial\s+analyst|auditor|tax(?:ation)?|"
            r"bookkeeper|payroll|treasury|catalytic\s+capital|investment\s+analyst|controller)\b",
        ),
        (
            r"\b(?:accounts\s+payable|accounts\s+receivable|general\s+ledger|gst|tds|tax\s+filing|"
            r"balance\s+sheet|financial\s+statements|tally|statutory\s+audit|reconciliation)\b",
        ),
    ),
    (
        "Banking and Insurance",
        (
            r"\b(?:banking|bank\s+officer|probationary\s+officer|credit\s+(?:analyst|officer|risk)|"
            r"underwriter|actuary|claims\s+(?:analyst|officer)|wealth\s+sanctions|t24|temenos|"
            r"loan\s+officer|branch\s+manager|relationship\s+manager\s*[-–]?\s*banking|insurance)\b",
        ),
        (
            r"\b(?:core\s+banking|retail\s+banking|investment\s+banking|kyc|aml|anti[- ]money\s+laundering|"
            r"insurance\s+claims|underwriting|credit\s+appraisal|microfinance|fintech)\b",
        ),
    ),
    (
        "HR and Recruitment",
        (
            r"\b(?:hr\b|human\s+resources|recruiter|talent\s+acquisition|people\s+operations|"
            r"director\s+of\s+people|recruitment\s+coordinator|hr\s+assistant|hr\s+executive|"
            r"hrbp|employee\s+relations|early\s+careers\s+programs)\b",
        ),
        (
            r"\b(?:talent\s+acquisition|onboarding|candidate\s+sourcing|interview\s+scheduling|"
            r"employee\s+engagement|hris|payroll\s+processing|performance\s+appraisal)\b",
        ),
    ),
    (
        "Sales and Marketing",
        (
            r"\b(?:sales|marketing|business\s+development|\bbde\b|\bbdm\b|presales|pre-sales|"
            r"account\s+executive|account\s+director|growth\s+manager|seo\b|sem\b|digital\s+marketing|"
            r"brand\s+manager|content\s+marketing|social\s+media|demand\s+generation|merchandis|"
            r"sr\.?\s*bd\b|jr\.?\s*bd\b)\b",
        ),
        (
            r"\b(?:lead\s+generation|b2b\s+sales|sales\s+pipeline|cold\s+calling|revenue\s+targets|"
            r"google\s+ads|search\s+engine\s+optimization|campaign\s+management|client\s+acquisition)\b",
        ),
    ),
    (
        "Business and Operations",
        (
            r"\b(?:business\s+operations|operations\s+(?:manager|lead|executive|analyst|coordinator|"
            r"specialist|associate|head|director|officer)|business\s+analyst|business\s+consultant|"
            r"project\s+manager|program\s+manager|product\s+manager|scrum\s+master|delivery\s+lead|"
            r"front\s+office\s+coordinator|office\s+administrator|management\s+trainee|"
            r"strategy|associate\s*/\s*senior\s+associate)\b",
        ),
        (
            r"\b(?:process\s+improvement|stakeholder\s+management|project\s+delivery|"
            r"operational\s+excellence|kpi\s+tracking|sla\s+management|business\s+requirements)\b",
        ),
    ),
    (
        "Engineering",
        (
            r"\b(?:mechanical\s+engineer|civil\s+engineer|electrical\s+engineer|structural\s+engineer|"
            r"chemical\s+engineer|industrial\s+engineer|aerospace|automotive\s+engineer|"
            r"cad\s+engineer|design\s+engineer|mfd/copier\s+engineer|av\s+engineer|"
            r"field\s+engineer|site\s+engineer|project\s+engineer|graduate\s+engineer(?:ing)?\s+trainee|"
            r"engineering\s*&\s*detailing)\b",
        ),
        (
            r"\b(?:autocad|solidworks|catia|structural\s+design|hvac|mep|thermodynamics|"
            r"mechanical\s+design|civil\s+construction|electrical\s+panel)\b",
        ),
    ),
    (
        "Manufacturing",
        (
            r"\b(?:manufacturing|production\s+(?:engineer|supervisor|manager|executive)|"
            r"plant\s+(?:head|manager|engineer)|cnc|machinist|welder|fitter|quality\s+control|"
            r"quality\s+assurance\s+inspector|assembly|maintenance\s+engineer|tool\s+room|metallurg)\b",
        ),
        (
            r"\b(?:shop\s+floor|lean\s+manufacturing|six\s+sigma|iso\s+9001|preventive\s+maintenance|"
            r"production\s+line|cnc\s+machining|kaizen|5s)\b",
        ),
    ),
    (
        "Logistics and Supply Chain",
        (
            r"\b(?:logistics|supply\s+chain|procurement|purchasing|buyer|warehouse|inventory|"
            r"dispatch|fleet|freight|shipping|import\s*/?\s*export|customs|blueyonder\s+wms|"
            r"materials\s+management)\b",
        ),
        (
            r"\b(?:warehouse\s+management|inventory\s+control|vendor\s+negotiation|"
            r"freight\s+forwarding|supply\s+chain\s+planning|demand\s+planning|erp\s+procurement)\b",
        ),
    ),
    (
        "Healthcare",
        (
            r"\b(?:doctor|physician|nurse|nursing|pharmacist|pharma|medical\s+(?:officer|coder|writer)|"
            r"clinical\s+(?:research|trial|associate)|hospital|biomedical|radiologist|therapist|"
            r"lab\s+technician\s*[-–]?\s*medical|pathology|healthcare|dentist|dietitian)\b",
        ),
        (
            r"\b(?:patient\s+care|clinical\s+trials|pharmacovigilance|hipaa|medical\s+coding|"
            r"hospital\s+operations|good\s+clinical\s+practice|ehr|emr)\b",
        ),
    ),
    (
        "Customer and Technical Support",
        (
            r"\b(?:customer\s+support|technical\s+support|tech\s+support|helpdesk|help\s+desk|"
            r"service\s+desk|desktop\s+support|l1\s+support|l2\s+support|digital\s+workspace\s+support|"
            r"customer\s+success|customer\s+care|call\s+center|bpo|client\s+support)\b",
        ),
        (
            r"\b(?:ticketing\s+system|incident\s+management|troubleshooting|customer\s+queries|"
            r"remote\s+support|escalation\s+matrix|first\s+call\s+resolution)\b",
        ),
    ),
    (
        "Design and Creative",
        (
            r"\b(?:ui/ux|ux\s+designer|ui\s+designer|graphic\s+designer|motion\s+graphics|"
            r"illustrator|product\s+designer|visual\s+designer|web\s+designer|creative\s+director|"
            r"video\s+editor|animator|3d\s+artist|freelance\s+creatives|content\s+writer|"
            r"script\s+writer|technical\s+writer)\b",
        ),
        (
            r"\b(?:figma|wireframes|prototyping|adobe\s+photoshop|illustrator|typography|"
            r"visual\s+design|brand\s+identity|user\s+research)\b",
        ),
    ),
    (
        "Education",
        (
            r"\b(?:teacher|lecturer|professor|faculty|instructor|tutor|academic\s+counselor|"
            r"curriculum\s+designer|principal|trainer|technical\s+trainer|edtech)\b",
        ),
        (
            r"\b(?:classroom\s+teaching|lesson\s+plans|curriculum\s+development|student\s+mentoring|"
            r"pedagogy|assessment\s+design)\b",
        ),
    ),
    (
        "Research and Development",
        (
            r"\b(?:research\s+(?:scientist|engineer|associate|fellow|analyst)|r&d\b|"
            r"principal\s+investigator|postdoctoral|laboratory\s+scientist)\b",
        ),
        (
            r"\b(?:literature\s+review|experimental\s+design|peer[- ]reviewed|patent\s+filing|"
            r"prototype\s+development|research\s+methodology)\b",
        ),
    ),
    (
        "Hospitality and Tourism",
        (
            r"\b(?:hotel|hospitality|chef|cook|sous\s+chef|front\s+desk|concierge|housekeeping|"
            r"f&b|food\s+and\s+beverage|travel\s+consultant|tour\s+manager|resort|airline|cabin\s+crew)\b",
        ),
        (
            r"\b(?:guest\s+satisfaction|hotel\s+operations|reservation\s+system|banquet|"
            r"travel\s+itinerary|hospitality\s+management)\b",
        ),
    ),
    (
        "Legal and Compliance",
        (
            r"\b(?:legal\s+(?:counsel|advisor|associate|executive|manager)|lawyer|advocate|attorney|"
            r"paralegal|company\s+secretary|compliance\s+(?:officer|manager|analyst)|"
            r"regulatory\s+affairs|contract\s+specialist)\b",
        ),
        (
            r"\b(?:contract\s+drafting|regulatory\s+compliance|corporate\s+law|due\s+diligence|"
            r"intellectual\s+property|litigation|statutory\s+compliance)\b",
        ),
    ),
    (
        "Government and Public Sector",
        (
            r"\b(?:government|public\s+sector|\bpsu\b|civil\s+services|municipal|panchayat|"
            r"state\s+bank|railways|isro|drdo|bhel|ongc|ntpc|ias|ips|upsc|tnpsc|ssc\b|"
            r"public\s+policy|collectorate|ministry)\b",
        ),
        (
            r"\b(?:government\s+of\s+india|public\s+sector\s+undertaking|gazette\s+notification|"
            r"civil\s+service|state\s+government|central\s+government|pay\s+matrix\s+level)\b",
        ),
    ),
]

_IT_COMPANY_CATEGORY_HINTS = {
    "IT Services & Software",
    "SaaS & Product",
    "AI & Data Analytics",
    "Startups & Tech Parks",
}


def _has_valid_experience_context(text: str, start: int, end: int, title: str = "") -> bool:
    """Ensure a numeric duration match represents candidate experience, not company history."""
    window = text[max(0, start - 110):min(len(text), end + 130)]
    window_lower = window.lower()

    if _COMPANY_HISTORY_RE.search(window_lower):
        return False

    if re.search(
        r"\b(?:over\s+the\s+past|for\s+the\s+past|in\s+the\s+last|past|last)\s+\d{1,2}\s*(?:years?|yrs?)\b"
        r"|\b\d{1,2}\s*(?:years?|yrs?)\s+ago\b",
        window_lower,
    ):
        return False

    # Ignore copyright / founding years / company milestones.
    company_ctx = re.search(
        r"\b(?:company|founded|anniversary|journey|history|growing|growth|serving\s+clients|"
        r"global\s+presence|customers|trusted\s+by|since\s+19\d\d|since\s+20\d\d)\b",
        window_lower,
    )
    job_ctx = re.search(
        r"\b(?:experience|exp\.?|hands-on|professional|relevant|required|minimum|min\.?|at\s+least|"
        r"candidate|applicant|role|position|job|skills?)\b",
        window_lower,
    )
    if company_ctx and not re.search(
        r"\b(?:minimum|at\s+least|required|requires|candidate|applicant|hands-on|relevant\s+experience)\b",
        window_lower,
    ):
        return False

    # Guard against "15 years" / "18 years" boilerplate leaking onto explicit fresher/intern titles.
    matched_nums = [int(n) for n in re.findall(r"\d+", text[start:end])]
    if matched_nums and max(matched_nums) >= 10:
        if re.search(r"\b(?:intern|internship|fresher|trainee|apprentice)\b", title or "", re.I):
            if not re.search(r"\b(?:minimum|required|experience\s*:)\b", window_lower):
                return False

    return bool(job_ctx)


def classify_experience_level(
    min_months: int | None,
    max_months: int | None,
    *,
    employment_type: str = "UNKNOWN",
    explicit_fresher: bool = False,
) -> str:
    """Map normalized month bounds to canonical experience_level without guessing unknown as fresher."""
    if employment_type == "INTERNSHIP" and (min_months is None or min_months <= 12):
        return "INTERNSHIP"

    if min_months is None and max_months is None:
        return "FRESHER" if explicit_fresher else "NOT_SPECIFIED"

    eff_min = min_months if min_months is not None else 0
    if eff_min == 0:
        if max_months is None:
            return "FRESHER" if explicit_fresher else "ENTRY_LEVEL"
        if max_months <= 12:
            return "FRESHER"
        if max_months <= 24:
            return "ENTRY_LEVEL"
        if max_months <= 36:
            return "JUNIOR_MID"
        return "MID_LEVEL"

    if eff_min < 12:
        if max_months is not None and max_months <= 12:
            return "FRESHER"
        if max_months is not None and max_months <= 24:
            return "ENTRY_LEVEL"
        return "JUNIOR_MID"

    if eff_min < 36:
        if max_months is not None and max_months >= 48 and eff_min >= 24:
            return "MID_LEVEL"
        return "JUNIOR_MID"

    if eff_min < 60:
        return "MID_LEVEL"

    if eff_min < 96:
        return "SENIOR"

    return "LEAD_PRINCIPAL"


def extract_experience_details(
    text: str | None,
    title: str | None = None,
    existing_mentions: list[str] | None = None,
) -> dict[str, Any]:
    """Normalize experience into min_months, max_months, experience_level, and original_experience_text."""
    raw_text = text or ""
    raw_title = title or ""
    combined = f"{raw_title}\n{raw_text}".strip()

    normalized = (
        combined.replace("â€“", "-")
        .replace("â€”", "-")
    )
    normalized = re.sub(r"[\u2010-\u2015\u2212]", "-", normalized)

    min_months: int | None = None
    max_months: int | None = None
    original_text: str | None = None
    explicit_fresher = False

    # 1. Highest priority: labeled Experience field.
    labeled = _LABELED_EXP_RE.search(normalized)
    if labeled:
        val = labeled.group(1).strip()
        val_lower = val.lower()
        if "not specified" in val_lower:
            return {
                "experience_min_months": None,
                "experience_max_months": None,
                "experience_level": "NOT_SPECIFIED",
                "original_experience_text": "Not specified",
                "experience_min_years": None,
                "experience_max_years": None,
            }
        original_text = val
        if "fresher" in val_lower or "entry" in val_lower:
            explicit_fresher = True
            min_months, max_months = 0, 12
        else:
            m_rng = _MONTH_RANGE_RE.search(val)
            m_sng = _MONTH_SINGLE_RE.search(val)
            y_rng = _YEAR_RANGE_RE.search(val)
            y_sng = _YEAR_SINGLE_RE.search(val)
            if m_rng:
                a, b = int(m_rng.group(1)), int(m_rng.group(2))
                if a <= b:
                    min_months, max_months = a, b
            elif m_sng:
                a = int(m_sng.group(1))
                min_months = a
                max_months = None if m_sng.group(2) == "+" else a
            elif y_rng:
                a, b = int(y_rng.group(1)), int(y_rng.group(2))
                if a <= b:
                    min_months, max_months = a * 12, b * 12
            elif y_sng:
                a = int(y_sng.group(1))
                min_months = a * 12
                max_months = None if y_sng.group(2) == "+" else a * 12

    # 2. Month ranges and counts in contextual prose.
    if min_months is None and max_months is None:
        for match in _MONTH_RANGE_RE.finditer(normalized):
            if not _has_valid_experience_context(normalized, match.start(), match.end(), raw_title):
                continue
            a, b = int(match.group(1)), int(match.group(2))
            if a <= b:
                min_months, max_months = a, b
                original_text = match.group(0).strip()
                break

    if min_months is None and max_months is None:
        for match in _MONTH_SINGLE_RE.finditer(normalized):
            if not _has_valid_experience_context(normalized, match.start(), match.end(), raw_title):
                continue
            a = int(match.group(1))
            min_months = a
            max_months = None if match.group(2) == "+" else a
            original_text = match.group(0).strip()
            break

    # 3. Year ranges and single counts in contextual prose.
    if min_months is None and max_months is None:
        for match in _YEAR_RANGE_RE.finditer(normalized):
            if not _has_valid_experience_context(normalized, match.start(), match.end(), raw_title):
                continue
            a, b = int(match.group(1)), int(match.group(2))
            if a <= b:
                min_months, max_months = a * 12, b * 12
                original_text = match.group(0).strip()
                break

    if min_months is None and max_months is None:
        for match in _YEAR_SINGLE_RE.finditer(normalized):
            if not _has_valid_experience_context(normalized, match.start(), match.end(), raw_title):
                continue
            a = int(match.group(1))
            min_months = a * 12
            max_months = None if match.group(2) == "+" else a * 12
            original_text = match.group(0).strip()
            break

    # 4. Explicit fresher wording (never infer from missing text).
    if min_months is None and max_months is None:
        fresher_match = _FRESHER_EXPLICIT_RE.search(normalized)
        if fresher_match:
            explicit_fresher = True
            min_months, max_months = 0, 0
            original_text = fresher_match.group(0).strip()

    # 5. Fallback to clean existing_mentions only when still empty.
    if min_months is None and max_months is None and existing_mentions:
        joined = " | ".join(str(m) for m in existing_mentions if m)
        if joined:
            if _FRESHER_EXPLICIT_RE.search(joined):
                explicit_fresher = True
                min_months, max_months = 0, 0
                original_text = existing_mentions[0]
            else:
                for pat, mult in ((_YEAR_RANGE_RE, 12), (_MONTH_RANGE_RE, 1)):
                    m = pat.search(joined)
                    if m:
                        a, b = int(m.group(1)), int(m.group(2))
                        if a <= b and b < 20:
                            min_months, max_months = a * mult, b * mult
                            original_text = m.group(0).strip()
                            break

    emp_type = extract_employment_type(raw_text, raw_title)
    exp_level = classify_experience_level(
        min_months,
        max_months,
        employment_type=emp_type,
        explicit_fresher=explicit_fresher,
    )

    min_years = (min_months // 12) if min_months is not None else None
    max_years = (max_months // 12) if max_months is not None else None

    return {
        "experience_min_months": min_months,
        "experience_max_months": max_months,
        "experience_level": exp_level,
        "original_experience_text": original_text,
        "experience_min_years": min_years,
        "experience_max_years": max_years,
    }


def extract_employment_type(
    text: str | None,
    title: str | None = None,
    existing: str | None = None,
) -> str:
    """Classify employment type cleanly without assuming full-time when unknown."""
    if existing:
        ex_lower = existing.strip().lower()
        if "intern" in ex_lower:
            return "INTERNSHIP"
        if "apprentice" in ex_lower:
            return "APPRENTICESHIP"
        if "contract" in ex_lower:
            return "CONTRACT"
        if "part" in ex_lower:
            return "PART_TIME"
        if "freelance" in ex_lower:
            return "FREELANCE"
        if "temp" in ex_lower:
            return "TEMPORARY"
        if "trainee" in ex_lower:
            return "TRAINEE"
        if "full" in ex_lower or "permanent" in ex_lower:
            return "FULL_TIME"

    title_lower = (title or "").lower()
    text_lower = (text or "").lower()

    if re.search(r"\bapprenticeships?\b|\bapprentice\b", title_lower):
        return "APPRENTICESHIP"
    if re.search(r"\binternships?\b|\bintern\b", title_lower):
        return "INTERNSHIP"
    if re.search(r"\b(?:graduate\s+engineer(?:ing)?\s+trainee|graduate\s+trainee|management\s+trainee|trainee)\b", title_lower):
        return "TRAINEE"
    if re.search(r"\bfreelance\b|\bfreelancer\b", title_lower):
        return "FREELANCE"
    if re.search(r"\bcontract\b|\bcontractor\b", title_lower):
        return "CONTRACT"
    if re.search(r"\bpart[- ]?time\b", title_lower):
        return "PART_TIME"

    if re.search(r"\bemployment\s*type\s*[:\-–—]\s*contract\b|\bcontract\s+(?:role|position|basis)\b", text_lower):
        return "CONTRACT"
    if re.search(r"\bemployment\s*type\s*[:\-–—]\s*part[- ]?time\b|\bpart[- ]?time\s+(?:role|position)\b", text_lower):
        return "PART_TIME"
    if re.search(r"\bemployment\s*type\s*[:\-–—]\s*intern(?:ship)?\b", text_lower):
        return "INTERNSHIP"
    if re.search(r"\bfull[- ]?time\b|\bpermanent\s+(?:role|position|employment)\b", f"{title_lower} {text_lower}"):
        return "FULL_TIME"
    if re.search(r"\b(?:developer|engineer|manager|analyst|accountant|executive|officer|nurse|doctor|teacher|specialist|coordinator|lead|architect|supervisor|associate|consultant|designer|technician|administrator|recruiter)\b", title_lower):
        return "FULL_TIME"

    return "UNKNOWN"


def extract_salary(text: str | None) -> dict[str, Any]:
    """Extract disclosed salary or stipend text without inventing missing values."""
    if not text:
        return {"salary_text": None, "salary_min": None, "salary_max": None, "salary_currency": None}

    for pat in _SALARY_PATTERNS:
        match = pat.search(text)
        if not match:
            continue
        snippet = (match.group(1) if match.lastindex else match.group(0)).strip()
        if not snippet or len(snippet) > 80:
            continue
        # Reject plain years like "2026" or experience durations mistakenly matched.
        if re.fullmatch(r"20\d{2}", snippet):
            continue
        if not re.search(r"[₹$€£]|INR|Rs|LPA|lac|lakh|k\b|per\s*(?:month|annum|year|hour)|p\.?[am]\.?", snippet, re.I):
            continue
        currency = "INR" if re.search(r"₹|INR|Rs|LPA|lac|lakh", snippet, re.I) else (
            "USD" if "$" in snippet or "USD" in snippet.upper() else None
        )
        return {
            "salary_text": snippet,
            "salary_min": None,
            "salary_max": None,
            "salary_currency": currency,
        }

    return {"salary_text": None, "salary_min": None, "salary_max": None, "salary_currency": None}


def extract_all_skills(text: str | None) -> list[str]:
    """Extract IT and non-IT skills present in the job text."""
    if not text:
        return []
    found: list[str] = []
    for skill in _EXTENDED_TECH_AND_SKILLS:
        # Use word-ish boundaries for short tokens like C, Go, R, AI, HRIS, SEO, GST
        escaped = re.escape(skill)
        pattern = rf"(?<![A-Za-z0-9+#.]){escaped}(?![A-Za-z0-9+#])"
        if re.search(pattern, text, re.I):
            found.append(skill)
    return found


def classify_industry_and_function(
    job_title: str | None,
    description: str | None = None,
    *,
    employment_type: str | None = None,
    opportunity_type: str | None = None,
    company_industry: str | None = None,
) -> dict[str, Any]:
    """Classify a job into one or more of the 20 industry groups and a specific job function.

    Rules:
    - Never assume every role at an IT company is an IT job.
    - Never classify an unknown industry as IT by default.
    """
    title = (job_title or "").strip()
    desc = (description or "").strip()
    scores: dict[str, int] = {}

    for industry_name, title_pats, desc_pats in _INDUSTRY_RULES:
        score = 0
        for pat in title_pats:
            if re.search(pat, title, re.I):
                score += 10
        if desc:
            for pat in desc_pats:
                hits = len(re.findall(pat, desc, re.I))
                if hits:
                    score += min(hits * 2, 6)
        if score > 0:
            scores[industry_name] = score

    # Disambiguation: if title clearly indicates non-IT role (e.g., HR, Sales, Finance, Design, Legal, Healthcare),
    # suppress spurious low-score "IT and Software" matches from generic company boilerplate in description.
    non_it_title_strong = any(
        scores.get(ind, 0) >= 10
        for ind in (
            "Finance and Accounting",
            "HR and Recruitment",
            "Sales and Marketing",
            "Banking and Insurance",
            "Healthcare",
            "Manufacturing",
            "Logistics and Supply Chain",
            "Design and Creative",
            "Education",
            "Hospitality and Tourism",
            "Legal and Compliance",
            "Government and Public Sector",
            "Electronics and Embedded Systems",
            "Customer and Technical Support",
        )
    )
    if non_it_title_strong and scores.get("IT and Software", 0) < 10:
        scores.pop("IT and Software", None)

    # Disambiguation: "Software Developer Coordinator" or "Technical Project Manager" vs pure Operations
    if "Business and Operations" in scores and scores.get("IT and Software", 0) >= 10:
        pass  # Keep both when appropriate

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    selected_industries: list[str] = []
    if ranked:
        top_score = ranked[0][1]
        for ind, sc in ranked:
            # Keep primary (score >= 4) and genuinely relevant secondary industries (>= 6 or >= 50% of top).
            if sc >= 10 or (sc >= 4 and sc >= top_score * 0.5):
                selected_industries.append(ind)

    emp = (employment_type or "").upper()
    opp = (opportunity_type or "").upper()
    if (
        emp in {"INTERNSHIP", "APPRENTICESHIP"}
        or opp == "INTERNSHIP"
        or re.search(r"\b(?:intern|internship|apprentice|apprenticeship)\b", title, re.I)
    ):
        if "Internships and Apprenticeships" not in selected_industries:
            selected_industries.append("Internships and Apprenticeships")

    # Never default unknown to IT! Only use company_industry when it is explicitly non-IT & specific,
    # or when title is generic-technical and no conflicting signal exists. Never blindly tag HR/Sales at IT firm as IT.
    if not selected_industries and company_industry:
        mapped_comp = _map_company_industry(company_industry)
        if mapped_comp and mapped_comp not in {"IT and Software"}:
            selected_industries.append(mapped_comp)
        elif mapped_comp == "IT and Software" and re.search(r"\b(?:engineer|developer|tech|system|software)\b", title, re.I):
            selected_industries.append("IT and Software")

    primary_industry = selected_industries[0] if selected_industries else "Unknown"
    if primary_industry == "Internships and Apprenticeships" and len(selected_industries) > 1:
        # Prefer domain industry as primary when both domain and internship apply
        primary_industry = selected_industries[0]

    job_function = _infer_job_function(title, primary_industry, selected_industries)
    return {
        "industry": primary_industry,
        "industries": selected_industries,
        "job_function": job_function,
    }


def _map_company_industry(company_category: str | None) -> str | None:
    if not company_category:
        return None
    c = company_category.lower()
    if "automobile" in c or "manufacturing" in c:
        return "Manufacturing"
    if "healthcare" in c or "biotech" in c:
        return "Healthcare"
    if "fintech" in c or "banking" in c:
        return "Banking and Insurance"
    if "engineering" in c or "electronics" in c:
        return "Electronics and Embedded Systems"
    if "data" in c or "ai" in c:
        return "Data and Analytics"
    if "consulting" in c:
        return "Business and Operations"
    if "software" in c or "saas" in c or "it services" in c:
        return "IT and Software"
    return None


def _infer_job_function(title: str, primary_industry: str, industries: list[str]) -> str:
    t = title.lower()
    if re.search(r"\b(?:qa|tester|testing|sdet)\b", t):
        return "Quality Assurance & Testing"
    if re.search(r"\b(?:devops|sre|cloud|infrastructure|linux|windows|system\s+admin)\b", t):
        return "Cloud, DevOps & Systems"
    if re.search(r"\b(?:embedded|firmware|fpga|vlsi|semiconductor|hardware|labview)\b", t):
        return "Embedded & Hardware Engineering"
    if re.search(r"\b(?:data\s+scientist|data\s+analyst|data\s+engineer|analytics|bi\b|power\s+bi|looker|ai/ml)\b", t):
        return "Data Science & Analytics"
    if re.search(r"\b(?:software|developer|programmer|full\s*stack|frontend|backend|architect)\b", t):
        return "Software Engineering"
    if re.search(r"\b(?:accountant|accounts|audit|tax|finance|treasury|capital)\b", t):
        return "Finance & Accounting"
    if re.search(r"\b(?:hr\b|recruit|talent|people)\b", t):
        return "Human Resources & Talent Acquisition"
    if re.search(r"\b(?:sales|business\s+development|bde|bdm|presales|account\s+executive|account\s+director)\b", t):
        return "Sales & Business Development"
    if re.search(r"\b(?:marketing|seo|sem|growth|brand|social\s+media)\b", t):
        return "Marketing & Growth"
    if re.search(r"\b(?:supply\s+chain|logistics|warehouse|procurement|inventory)\b", t):
        return "Supply Chain & Logistics"
    if re.search(r"\b(?:support|noc|helpdesk|service\s+desk|workspace\s+support)\b", t):
        return "Customer & Technical Support"
    if re.search(r"\b(?:ux|ui|graphic|designer|illustrator|creative|writer)\b", t):
        return "Design & Creative"
    if re.search(r"\b(?:project\s+manager|delivery\s+lead|consultant|operations|coordinator|product\s+manager)\b", t):
        return "Operations & Management"
    if re.search(r"\b(?:doctor|nurse|pharmacist|clinical|medical)\b", t):
        return "Healthcare & Clinical"
    if re.search(r"\b(?:legal|lawyer|compliance|counsel|paralegal)\b", t):
        return "Legal & Compliance"
    if re.search(r"\b(?:teacher|lecturer|professor|trainer)\b", t):
        return "Education & Training"
    if re.search(r"\b(?:intern|internship|trainee|apprentice)\b", t):
        return "Early Careers & Traineeships"
    if primary_industry != "Unknown":
        return primary_industry
    return "General"


def _canonical_degree_group(deg: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]", "", deg.lower())
    if cleaned in {"be", "btech", "engineeringbachelors"}:
        return "ENG_BACHELORS"
    if cleaned in {"me", "mtech"}:
        return "ENG_MASTERS"
    if cleaned in {"bca", "bsc"}:
        return "SCIENCE_BACHELORS"
    if cleaned in {"mca", "msc"}:
        return "SCIENCE_MASTERS"
    if cleaned in {"bcom", "bba"}:
        return "COMMERCE_BACHELORS"
    if cleaned in {"mcom", "mba"}:
        return "COMMERCE_MASTERS"
    return cleaned.upper()


def evaluate_candidate_eligibility(
    job_data: dict[str, Any],
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate candidate eligibility independently of job validity and storage.

    Returns one of: ELIGIBLE, POTENTIALLY_ELIGIBLE, NEEDS_REVIEW, NOT_ELIGIBLE, UNKNOWN.
    """
    prof = profile or load_candidate_profile()
    cand_months = int(prof.get("experience_months") or 0)
    cand_grad_year = int(prof.get("graduation_year") or 2026)
    cand_degree = str(prof.get("degree") or "B.E.")
    cand_degree_group = _canonical_degree_group(cand_degree)

    title = str(job_data.get("job_title") or "")
    desc = str(job_data.get("description") or "")
    opp_type = str(job_data.get("opportunity_type") or "UNKNOWN").upper()
    emp_type = str(job_data.get("employment_type") or "UNKNOWN").upper()
    exp_level = str(job_data.get("experience_level") or "NOT_SPECIFIED").upper()
    min_months = job_data.get("experience_min_months")
    max_months = job_data.get("experience_max_months")
    grad_years = job_data.get("graduation_years") or []
    req_quals = job_data.get("required_qualifications") or []

    # 1. Non-specific / generic pages cannot be marked eligible.
    if opp_type in {"UNKNOWN", "TRAINING_PROGRAM"}:
        return {
            "candidate_eligibility": "NEEDS_REVIEW",
            "eligibility_reason": f"Opportunity type ({opp_type}) requires manual verification",
        }

    # 2. Check graduation year restrictions if explicitly present.
    parsed_grad_years: set[int] = set()
    for item in grad_years:
        for yr in re.findall(r"\b20\d{2}\b", str(item)):
            parsed_grad_years.add(int(yr))
    if parsed_grad_years and cand_grad_year not in parsed_grad_years:
        return {
            "candidate_eligibility": "NOT_ELIGIBLE",
            "eligibility_reason": (
                f"Restricted to {sorted(parsed_grad_years)} batch; candidate is {cand_grad_year} batch"
            ),
        }

    # 3. Check explicit qualification restrictions if present.
    if req_quals:
        req_groups = {_canonical_degree_group(q) for q in req_quals}
        # Allow "ANY_GRADUATE" / "GRADUATE" if extracted
        open_grad = "ANYGRADUATE" in req_groups or "GRADUATE" in req_groups
        if not open_grad and cand_degree_group not in req_groups:
            # Check master's-only vs bachelor's candidate
            return {
                "candidate_eligibility": "NOT_ELIGIBLE",
                "eligibility_reason": (
                    f"Requires {', '.join(req_quals)}; candidate holds {cand_degree}"
                ),
            }

    # 4. Check experience requirements against candidate experience.
    if min_months is not None and min_months > cand_months:
        # Check for conflicting fresher mention in text/title
        if _FRESHER_EXPLICIT_RE.search(f"{title} {desc}"):
            return {
                "candidate_eligibility": "NEEDS_REVIEW",
                "eligibility_reason": (
                    f"Conflicting signals: requires {min_months}+ months experience while mentioning fresher"
                ),
            }
        yrs_lbl = f"{min_months // 12}+ years" if min_months >= 12 else f"{min_months}+ months"
        return {
            "candidate_eligibility": "NOT_ELIGIBLE",
            "eligibility_reason": f"Requires {yrs_lbl} experience; candidate has {cand_months} months",
        }

    # 5. Title explicitly states "(Experience)" without numeric years when candidate has 0 exp
    if cand_months == 0 and re.search(r"\(\s*experience[d]?\s*\)", title, re.I):
        return {
            "candidate_eligibility": "NOT_ELIGIBLE",
            "eligibility_reason": "Role explicitly marked for experienced candidates",
        }

    # 6. Senior / lead titles with unspecified experience -> not suitable for fresher without review
    if cand_months == 0 and re.search(
        r"\b(?:senior|sr\.?|lead|principal|staff|architect|director|head|vp|manager)\b",
        title,
        re.I,
    ) and exp_level == "NOT_SPECIFIED":
        return {
            "candidate_eligibility": "NOT_ELIGIBLE",
            "eligibility_reason": "Senior/leadership title does not match 0-year experience profile",
        }

    # 7. Explicit fresher / 0-1 yr / GET / Internship matching degree/batch
    if exp_level == "FRESHER" or emp_type == "INTERNSHIP" or exp_level == "INTERNSHIP":
        if min_months is not None and min_months <= cand_months:
            return {
                "candidate_eligibility": "ELIGIBLE",
                "eligibility_reason": (
                    f"Matches candidate experience ({cand_months} months) and qualification profile"
                ),
            }
        if emp_type == "INTERNSHIP" or exp_level == "INTERNSHIP":
            return {
                "candidate_eligibility": "ELIGIBLE",
                "eligibility_reason": "Internship opportunity compatible with 2026 graduate profile",
            }
        return {
            "candidate_eligibility": "ELIGIBLE",
            "eligibility_reason": "Explicit fresher requirement compatible with candidate profile",
        }

    if exp_level == "ENTRY_LEVEL" or emp_type == "TRAINEE" or opp_type == "GRADUATE_TRAINEE":
        if max_months is not None and max_months > 12 and cand_months == 0:
            return {
                "candidate_eligibility": "POTENTIALLY_ELIGIBLE",
                "eligibility_reason": (
                    f"Entry-level / 0–{max_months // 12} yr role; 2026 graduate can apply"
                ),
            }
        return {
            "candidate_eligibility": "ELIGIBLE",
            "eligibility_reason": "Graduate trainee / entry-level role compatible with candidate profile",
        }

    # 8. Unspecified experience -> NEVER mark as ELIGIBLE by default!
    if exp_level == "NOT_SPECIFIED":
        if re.search(r"\b(?:associate|junior|jr\.?)\b", title, re.I):
            return {
                "candidate_eligibility": "POTENTIALLY_ELIGIBLE",
                "eligibility_reason": "Associate/Junior title with unspecified years; verify eligibility before applying",
            }
        return {
            "candidate_eligibility": "UNKNOWN",
            "eligibility_reason": "Experience requirement not specified; cannot confirm eligibility automatically",
        }

    if min_months is not None and min_months <= cand_months:
        return {
            "candidate_eligibility": "ELIGIBLE",
            "eligibility_reason": "Meets experience and qualification criteria",
        }

    return {
        "candidate_eligibility": "UNKNOWN",
        "eligibility_reason": "Insufficient structured eligibility data",
    }


def classify_job_universal(
    job: dict[str, Any],
    *,
    profile: dict[str, Any] | None = None,
    company_industry: str | None = None,
) -> dict[str, Any]:
    """Compute complete universal classification fields for a job record."""
    title = (job.get("job_title") or "").strip()
    description = (job.get("description") or "").strip()
    combined = f"{title}\n{description}".strip()

    employment_type = extract_employment_type(
        description,
        title,
        existing=job.get("employment_type"),
    )
    exp = extract_experience_details(
        description,
        title,
        existing_mentions=job.get("experience_mentions"),
    )
    salary = extract_salary(combined)
    industry_info = classify_industry_and_function(
        title,
        description,
        employment_type=employment_type,
        opportunity_type=job.get("opportunity_type"),
        company_industry=company_industry or job.get("company_industry"),
    )

    skills = list(
        dict.fromkeys(
            [
                *(job.get("skills") or []),
                *(job.get("technologies") or []),
                *extract_all_skills(combined),
            ]
        )
    )

    enriched = {
        **job,
        "employment_type": employment_type,
        **exp,
        **salary,
        **industry_info,
        "skills": skills,
    }
    elig = evaluate_candidate_eligibility(enriched, profile=profile)
    enriched.update(elig)

    # Map legacy eligibility_status cleanly while preserving explicit semantic separation
    if exp["experience_level"] in {"FRESHER", "ENTRY_LEVEL"}:
        legacy_elig = "FRESHER_ELIGIBLE"
    elif exp["experience_level"] == "INTERNSHIP" or employment_type == "INTERNSHIP":
        legacy_elig = "INTERNSHIP"
    elif exp["experience_level"] in {"JUNIOR_MID", "MID_LEVEL", "SENIOR", "LEAD_PRINCIPAL"}:
        legacy_elig = "NOT_FRESHER_ELIGIBLE"
    elif elig["candidate_eligibility"] == "NEEDS_REVIEW":
        legacy_elig = "REVIEW_REQUIRED"
    else:
        legacy_elig = "UNKNOWN"

    enriched["legacy_eligibility_status"] = legacy_elig
    return enriched
