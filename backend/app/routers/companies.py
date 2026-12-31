import json
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from backend.app.core.database import get_db
from backend.app.discovery.company_discovery import (
    CITY_ALIASES,
    DISCOVERED_FILE,
    canonicalize_city,
    clean_official_website,
    get_configured_locations,
    normalize_company_name,
)
from backend.app.models.models import Company, Job
from backend.app.scraper.company_monitor import resolve_company_monitoring_status

router = APIRouter(
    prefix="/api/companies",
    tags=["Companies"],
)

EXTENDED_CITY_ALIASES: dict[str, str] = {
    **CITY_ALIASES,
    "madras": "Chennai",
    "kovai": "Coimbatore",
}

# Ordered from most specific neighborhood/park to broader corridor so card labels stay precise.
CITY_AREA_RULES: dict[str, list[tuple[str, list[str]]]] = {
    "Chennai": [
        ("Siruseri", ["siruseri"]),
        ("Sholinganallur", ["sholinganallur"]),
        ("Navalur", ["navalur"]),
        ("Kelambakkam", ["kelambakkam"]),
        ("Perungudi", ["perungudi"]),
        ("Taramani", ["taramani", "tharamani"]),
        ("Thoraipakkam", ["thoraipakkam", "toraipakkam"]),
        ("Kandanchavadi", ["kandanchavadi"]),
        ("Guindy", ["guindy"]),
        ("Ambattur", ["ambattur"]),
        ("OMR corridor", ["omr", "old mahabalipuram", "rajiv gandhi salai"]),
    ],
    "Bangalore": [
        ("Whitefield", ["whitefield"]),
        ("Electronic City", ["electronic city"]),
        ("HSR Layout", ["hsr layout"]),
        ("Koramangala", ["koramangala"]),
        ("Marathahalli", ["marathahalli"]),
        ("Bellandur", ["bellandur"]),
        ("Manyata Tech Park", ["manyata tech park", "manyata"]),
        ("Outer Ring Road", ["outer ring road"]),
        ("Jayanagar", ["jayanagar"]),
        ("Vijayanagar", ["vijayanagar"]),
        ("BTM Layout", ["btm layout", "btm 1st stage", "btm 2nd stage"]),
        ("Basavanagudi", ["basavanagudi"]),
        ("Rajajinagar", ["rajajinagar"]),
        ("Ashok Nagar", ["ashok nagar"]),
    ],
    "Coimbatore": [
        ("TIDEL Park Coimbatore", ["tidel park"]),
        ("CHIL SEZ", ["chil sez"]),
        ("Saravanampatti", ["saravanampatti"]),
        ("Peelamedu", ["peelamedu"]),
        ("Ganapathy", ["ganapathy"]),
        ("Gandhipuram", ["gandhipuram"]),
        ("RS Puram", ["rs puram", "r.s. puram"]),
        ("Avinashi Road", ["avinashi road", "avinashi rd"]),
    ],
    "Madurai": [
        ("ELCOT IT Park", ["elcot it park", "elcot - sez", "elcot"]),
        ("Vadapalanji", ["vadapalanji"]),
        ("TIDEL Park Madurai", ["tidel park"]),
        ("Anna Nagar", ["anna nagar"]),
        ("KK Nagar", ["kk nagar", "k.k. nagar"]),
        ("K.Pudur", ["k.pudur", "k. pudur"]),
        ("Chinna Chokikulam", ["chinna chokikulam"]),
        ("Gomathipuram", ["gomathipuram"]),
        ("Simmakkal", ["simmakkal"]),
        ("Uthangudi", ["uthangudi"]),
        ("Avaniyapuram", ["avaniyapuram"]),
    ],
}

AREA_FILTER_SYNONYMS: dict[str, list[str]] = {}
for _city_rules in CITY_AREA_RULES.values():
    for _label, _tokens in _city_rules:
        AREA_FILTER_SYNONYMS[_label.lower()] = _tokens

_CATEGORY_CACHE: dict[str, object] = {
    "mtime": None,
    "by_place_id": {},
    "by_domain": {},
    "by_name_city": {},
}


def _get_category_lookup() -> tuple[dict[str, str], dict[str, str], dict[tuple[str, str], str]]:
    """Load mtime-cached verified category metadata from discovered_companies.json."""
    path: Path = DISCOVERED_FILE
    if not path.exists():
        return {}, {}, {}

    mtime = path.stat().st_mtime
    if _CATEGORY_CACHE["mtime"] == mtime:
        return (
            _CATEGORY_CACHE["by_place_id"],  # type: ignore[return-value]
            _CATEGORY_CACHE["by_domain"],  # type: ignore[return-value]
            _CATEGORY_CACHE["by_name_city"],  # type: ignore[return-value]
        )

    records = json.loads(path.read_text(encoding="utf-8"))
    by_place_id: dict[str, str] = {}
    by_domain: dict[str, str] = {}
    by_name_city: dict[tuple[str, str], str] = {}

    for item in records:
        category = item.get("category")
        if not category:
            continue
        pid = item.get("place_id")
        if pid:
            by_place_id[pid] = category
        _, domain = clean_official_website(item.get("website"))
        if domain:
            by_domain[domain] = category
        norm_name = normalize_company_name(item.get("name"))
        norm_city = canonicalize_city(item.get("city")).lower()
        if norm_name and norm_city:
            by_name_city[(norm_name, norm_city)] = category

    _CATEGORY_CACHE["mtime"] = mtime
    _CATEGORY_CACHE["by_place_id"] = by_place_id
    _CATEGORY_CACHE["by_domain"] = by_domain
    _CATEGORY_CACHE["by_name_city"] = by_name_city
    return by_place_id, by_domain, by_name_city


def resolve_company_category(
    company: Company,
    lookup: tuple[dict[str, str], dict[str, str], dict[tuple[str, str], str]] | None = None,
) -> str | None:
    """Return verified industry/category if available without inventing missing data."""
    by_place_id, by_domain, by_name_city = lookup or _get_category_lookup()
    if company.place_id and company.place_id in by_place_id:
        return by_place_id[company.place_id]
    _, domain = clean_official_website(company.website)
    if domain and domain in by_domain:
        return by_domain[domain]
    norm_name = normalize_company_name(company.name)
    norm_city = canonicalize_city(company.city).lower()
    if norm_name and norm_city and (norm_name, norm_city) in by_name_city:
        return by_name_city[(norm_name, norm_city)]
    return None


def _normalize_city_terms(city_param: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", city_param.strip())
    canonical = EXTENDED_CITY_ALIASES.get(cleaned.lower(), canonicalize_city(cleaned))
    terms = {canonical.lower(), cleaned.lower()}
    for alias, target in EXTENDED_CITY_ALIASES.items():
        if target.lower() == canonical.lower():
            terms.add(alias.lower())
    return sorted(terms)


def _area_search_tokens(area_param: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", area_param.strip())
    if not cleaned:
        return []
    key = cleaned.lower()
    if key in AREA_FILTER_SYNONYMS:
        return AREA_FILTER_SYNONYMS[key]
    return [cleaned]


def extract_area_from_address(city: str | None, address: str | None) -> str | None:
    """Extract an explicitly mentioned neighborhood/corridor from address, or None if unknown."""
    if not address:
        return None
    canon_city = canonicalize_city(city)
    rules = CITY_AREA_RULES.get(canon_city, [])
    addr_lower = address.lower()
    for label, tokens in rules:
        for token in tokens:
            pattern = rf"(?<![a-z0-9]){re.escape(token.lower())}(?![a-z0-9])"
            if re.search(pattern, addr_lower):
                return label
    return None


def _clean_optional_url(url: str | None) -> str | None:
    if not url:
        return None
    stripped = str(url).strip()
    return stripped or None


CANONICAL_VERIFICATION_STATUSES = [
    "CAREER_PAGE_FOUND",
    "NO_CAREER_PAGE_FOUND",
    "MANUAL_REVIEW",
    "WEBSITE_UNAVAILABLE",
    "NEEDS_RESEARCH",
]


def serialize_company(company: Company, job_count: int, industry: str | None = None):
    area = extract_area_from_address(company.city, company.address)
    career_url = _clean_optional_url(company.career_url)
    website = _clean_optional_url(company.website)
    return {
        "id": company.id,
        "name": company.name,
        "job_count": job_count,

        # Company information
        "website": website,
        "address": company.address,
        "city": canonicalize_city(company.city) if company.city else None,
        "area": area,
        "industry": industry,
        "category": industry,
        "business_status": company.business_status,

        # Career discovery
        "career_url": career_url,
        "has_career_url": bool(career_url),
        "ats_platform": company.ats_platform,
        "verification_status": company.verification_status,

        # Monitoring information
        "monitoring_enabled": company.monitoring_enabled,
        "career_monitoring_status": resolve_company_monitoring_status(company, active_job_count=job_count),
        "last_scanned_at": company.last_scanned_at,
        "next_scan_at": company.next_scan_at,
        "last_scan_status": company.last_scan_status,
    }


@router.get("/filters")
def get_company_filters(db: Session = Depends(get_db)):
    companies = db.scalars(select(Company).order_by(Company.id)).all()
    lookup = _get_category_lookup()

    cities_set: set[str] = set()
    areas_by_city: dict[str, list[str]] = {}
    area_seen_by_city: dict[str, set[str]] = {}

    def add_area(city_name: str, area_name: str):
        bucket = areas_by_city.setdefault(city_name, [])
        seen = area_seen_by_city.setdefault(city_name, set())
        if area_name.lower() not in seen:
            bucket.append(area_name)
            seen.add(area_name.lower())

    for loc in get_configured_locations(include_db_cities=False):
        c_name = canonicalize_city(loc["city"])
        if c_name:
            cities_set.add(c_name)
            for area_name in loc.get("areas", []):
                add_area(c_name, area_name)

    verification_statuses: set[str] = set(CANONICAL_VERIFICATION_STATUSES)
    ats_platforms: set[str] = set()
    industries: set[str] = set()

    for comp in companies:
        c_name = canonicalize_city(comp.city) if comp.city else None
        if c_name:
            cities_set.add(c_name)
            extracted = extract_area_from_address(c_name, comp.address)
            if extracted:
                add_area(c_name, extracted)
        if comp.verification_status:
            verification_statuses.add(comp.verification_status)
        if comp.ats_platform:
            ats_platforms.add(comp.ats_platform)
        cat = resolve_company_category(comp, lookup)
        if cat:
            industries.add(cat)

    ordered_statuses = [s for s in CANONICAL_VERIFICATION_STATUSES if s in verification_statuses]
    ordered_statuses.extend(sorted(s for s in verification_statuses if s not in CANONICAL_VERIFICATION_STATUSES))

    return {
        "cities": sorted(cities_set),
        "areas_by_city": {city: areas_by_city.get(city, []) for city in sorted(cities_set)},
        "verification_statuses": ordered_statuses,
        "industries": sorted(industries),
        "ats_platforms": sorted(ats_platforms),
    }


@router.get("")
def get_companies(
    search: str | None = None,
    city: str | None = None,
    area: str | None = None,
    industry: str | None = None,
    category: str | None = None,
    verification_status: str | None = None,
    has_career_url: bool | None = None,
    ats_platform: str | None = None,
    monitoring_enabled: bool | None = None,

    sort_by: str = Query(
        "name_asc",
        pattern="^(name_asc|name_desc|jobs_desc|jobs_asc)$"
    ),

    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),

    db: Session = Depends(get_db)
):
    lookup = _get_category_lookup()

    query = (
        select(
            Company,
            func.count(Job.record_id).label("job_count")
        )
        .outerjoin(
            Job,
            (Company.id == Job.company_id)
            & (Job.is_duplicate.is_(False))
            & (Job.is_expired.is_(False)),
        )
        .group_by(Company.id)
    )

    if search and search.strip():
        query = query.where(
            Company.name.ilike(f"%{search.strip()}%")
        )

    if city and city.strip():
        city_terms = _normalize_city_terms(city)
        query = query.where(
            or_(*[func.lower(Company.city) == term for term in city_terms])
        )

    if area and area.strip():
        tokens = _area_search_tokens(area)
        if tokens:
            query = query.where(
                Company.address.is_not(None),
                or_(*[Company.address.ilike(f"%{tok}%") for tok in tokens]),
            )

    if verification_status and verification_status.strip():
        query = query.where(
            func.lower(Company.verification_status) == verification_status.strip().lower()
        )

    if has_career_url is True:
        query = query.where(
            Company.career_url.is_not(None),
            func.trim(Company.career_url) != "",
        )
    elif has_career_url is False:
        query = query.where(
            or_(
                Company.career_url.is_(None),
                func.trim(Company.career_url) == "",
            )
        )

    if ats_platform and ats_platform.strip():
        query = query.where(
            Company.ats_platform.is_not(None),
            func.lower(Company.ats_platform) == ats_platform.strip().lower(),
        )

    if monitoring_enabled is not None:
        query = query.where(Company.monitoring_enabled == monitoring_enabled)

    selected_industry = (industry or category or "").strip()
    if selected_industry:
        target_lower = selected_industry.lower()
        all_rows = db.scalars(select(Company)).all()
        matching_ids = [
            comp.id
            for comp in all_rows
            if (resolve_company_category(comp, lookup) or "").lower() == target_lower
        ]
        if not matching_ids:
            return {
                "total": 0,
                "limit": limit,
                "offset": offset,
                "count": 0,
                "has_next": False,
                "has_previous": offset > 0,
                "results": [],
            }
        query = query.where(Company.id.in_(matching_ids))

    total = db.scalar(
        select(func.count()).select_from(
            query.order_by(None).subquery()
        )
    ) or 0

    if sort_by == "name_asc":
        query = query.order_by(Company.name.asc(), Company.id.asc())

    elif sort_by == "name_desc":
        query = query.order_by(Company.name.desc(), Company.id.asc())

    elif sort_by == "jobs_desc":
        query = query.order_by(
            func.count(Job.record_id).desc(),
            Company.name.asc(),
            Company.id.asc(),
        )

    elif sort_by == "jobs_asc":
        query = query.order_by(
            func.count(Job.record_id).asc(),
            Company.name.asc(),
            Company.id.asc(),
        )

    results = db.execute(
        query.limit(limit).offset(offset)
    ).all()

    companies = [
        serialize_company(
            company,
            job_count,
            industry=resolve_company_category(company, lookup),
        )
        for company, job_count in results
    ]

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "count": len(companies),
        "has_next": offset + len(companies) < total,
        "has_previous": offset > 0,
        "results": companies
    }


@router.get("/{company_id}")
def get_company(
    company_id: int,
    db: Session = Depends(get_db)
):

    company = db.scalar(
        select(Company)
        .where(Company.id == company_id)
        .options(selectinload(Company.jobs))
    )

    if not company:
        raise HTTPException(
            status_code=404,
            detail="Company not found"
        )

    active_jobs = [
        job for job in company.jobs
        if not job.is_duplicate and not job.is_expired
    ]

    result = serialize_company(
        company,
        len(active_jobs),
        industry=resolve_company_category(company),
    )

    result["jobs"] = [
        {
            "record_id": job.record_id,
            "job_title": job.job_title,
            "opportunity_type": job.opportunity_type,
            "eligibility_status": job.eligibility_status,
            "publication_status": job.publication_status,
            "review_status": job.review_status
        }
        for job in active_jobs
    ]

    return result