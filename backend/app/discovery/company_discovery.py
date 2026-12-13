import asyncio
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from sqlalchemy import func, select

from backend.app.core.database import SessionLocal
from backend.app.discovery.google_places import (
    QuotaTracker,
    discover_hubs_for_city,
    search_places_text,
)
from backend.app.models.models import Company, Job, ScanHistory
from backend.app.scraper.career_finder import check_website, find_career_page
from backend.app.scraper.spa_renderer import SpaBrowserSession


BASE_DIR = Path(__file__).resolve().parents[3]
LOCATIONS_CONFIG_FILE = BASE_DIR / "data" / "locations_config.json"
CANDIDATE_PROFILE_FILE = BASE_DIR / "data" / "candidate_profile.json"
DISCOVERED_FILE = BASE_DIR / "data" / "discovered_companies.json"
DISCOVERY_STATE_FILE = BASE_DIR / "data" / "discovery_state.json"
DISCOVERY_REPORT_FILE = BASE_DIR / "data" / "discovery_report.json"
DISCOVERY_HISTORY_FILE = BASE_DIR / "data" / "discovery_history.json"

CITY_ALIASES = {
    "bengaluru": "Bangalore",
    "bangalore": "Bangalore",
    "chennai": "Chennai",
    "coimbatore": "Coimbatore",
    "madurai": "Madurai",
}

INDUSTRY_QUERIES: list[tuple[str, str]] = [
    ("IT Services & Software", "IT services and software development company"),
    ("SaaS & Product", "SaaS and software product company"),
    ("AI & Data Analytics", "artificial intelligence machine learning data analytics company"),
    ("Fintech & Banking", "fintech banking insurance financial services company"),
    ("Finance & Accounting", "chartered accountancy audit tax financial advisory firm"),
    ("Healthcare & Healthtech", "healthcare hospital pharma biotech medical devices company"),
    ("Automobile & Manufacturing", "automobile engineering manufacturing industrial production company"),
    ("Engineering & Electronics", "engineering semiconductor electronics embedded R&D company"),
    ("Logistics & Supply Chain", "logistics supply chain freight warehousing distribution company"),
    ("HR & Recruitment", "human resources staffing recruitment consulting firm"),
    ("Sales, Marketing & Retail", "marketing agency retail e-commerce consumer goods company"),
    ("Design & Creative", "design studio media creative digital agency"),
    ("Hospitality & Tourism", "hospitality hotel resort travel tourism company"),
    ("Legal & Compliance", "law firm legal advisory regulatory compliance company"),
    ("Education & Research", "university research institute edtech education organization"),
    ("Government & Public Sector", "public sector undertaking government enterprise"),
    ("Telecom & Consulting", "telecom technology and management consulting firm"),
    ("Startups & Tech Parks", "technology startup and corporate office"),
]

EXCLUDED_PLACE_TYPES = {
    "restaurant",
    "cafe",
    "bakery",
    "bar",
    "night_club",
    "meal_takeaway",
    "meal_delivery",
    "supermarket",
    "grocery_or_supermarket",
    "convenience_store",
    "clothing_store",
    "shoe_store",
    "jewelry_store",
    "shopping_mall",
    "department_store",
    "beauty_salon",
    "hair_care",
    "spa",
    "gym",
    "movie_theater",
    "lodging",
    "hotel",
    "resort_hotel",
    "pharmacy",
    "drugstore",
    "dentist",
    "doctor",
    "veterinary_care",
    "car_wash",
    "car_repair",
    "gas_station",
    "real_estate_agency",
    "travel_agency",
    "school",
    "primary_school",
    "secondary_school",
    "church",
    "hindu_temple",
    "mosque",
    "parking",
    "atm",
    "coworking_space",
    "educational_institution",
    "university",
    "training_center",
    "coaching_center",
    "apartment_building",
    "condominium_complex",
    "event_venue",
    "convention_center",
    "self_storage",
}

STRICT_EXCLUDED_PRIMARY_TYPES = {
    "coworking_space",
    "educational_institution",
    "university",
    "school",
    "primary_school",
    "secondary_school",
    "training_center",
    "coaching_center",
    "real_estate_agency",
    "shopping_mall",
    "hotel",
    "resort_hotel",
    "lodging",
    "restaurant",
    "cafe",
    "hospital",
}

CORPORATE_PLACE_TYPES = {
    "corporate_office",
    "software_company",
    "telecommunications_service_provider",
    "consultant",
    "research_institute",
    "manufacturer",
    "financial_institution",
    "bank",
    "insurance_agency",
}

CORPORATE_NAME_RE = re.compile(
    r"\b(?:technolog(?:y|ies)|systems|solutions|software|analytics|labs?|"
    r"consulting|consultancy|engineering|industries|industrial|motors|"
    r"semiconductor|electronics|telecom|financial|fintech|infotech|cyber|"
    r"healthtech|biotech|pharma|automation|robotics|pvt\.?\s*ltd|"
    r"private\s+limited|limited|llp|inc\.?|corp\.?|corporation|global|services)\b",
    re.IGNORECASE,
)

PARK_OR_BUILDING_RE = re.compile(
    r"\b(?:it\s+park|tech(?:nology)?\s+park|techno\s+park|biotech(?:nology)?\s+park|"
    r"bio\s+park|business\s+park|industrial\s+(?:park|estate)|info(?:city)?\s+park|"
    r"cyber\s+park|ticel\s+park|tecci\s+park|sipcot(?:\s+it)?\s+park|"
    r"software\s+technology\s+parks?|special\s+economic\s+zone|\bsez\b|"
    r"coworking|co-working|business\s+cent(?:er|re)|serviced\s+offices?|"
    r"(?:technology\s+)?business\s+incubator|fintech\s+tower|infinity\s+tower|"
    r"(?:techie|shared|coworking|co-working)\s+workspace)\b",
    re.IGNORECASE,
)

TRAINING_OR_ACADEMY_RE = re.compile(
    r"\b(?:training\s+(?:institute|center|centre|academy|and\s+placement)|"
    r"software\s+training|course\s+training|coaching\s+(?:center|centre|institute)|"
    r"institute\s+of\s+analytics|learning\s+platform|academy)\b|\.training\b",
    re.IGNORECASE,
)

TRAINING_WEBSITE_RE = re.compile(
    r"(?:software-training|course-training|data-science-course|data-analytics-course|"
    r"training-institute|\.training(?:/|$))",
    re.IGNORECASE,
)

DIRECTORY_NAME_RE = re.compile(
    r"\b(?:directory|yellow\s*pages|list\s+of|top\s+\d+\s+(?:it|software|tech)|"
    r"best\s+.*companies\s+in)\b",
    re.IGNORECASE,
)

SOCIAL_OR_DIRECTORY_DOMAINS = {
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "youtu.be",
    "wa.me",
    "whatsapp.com",
    "t.me",
    "justdial.com",
    "indiamart.com",
    "sulekha.com",
    "linktr.ee",
    "sites.google.com",
    "blogspot.com",
    "wordpress.com",
    "ambitionbox.com",
    "glassdoor.com",
    "glassdoor.co.in",
    "naukri.com",
    "indeed.com",
    "foundit.in",
    "shine.com",
    "timesjobs.com",
    "clutch.co",
    "goodfirms.co",
    "crunchbase.com",
    "zaubacorp.com",
    "tofler.in",
    "dnb.com",
    "wikipedia.org",
    "tradeindia.com",
    "exportersindia.com",
}

TRACKING_QUERY_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "ref",
}

LEGAL_SUFFIXES = (
    "private limited",
    "pvt ltd",
    "pvt. ltd.",
    "limited",
    "ltd",
    "inc",
    "llp",
    "corp",
    "corporation",
)

AREA_COOLDOWN_DAYS = 7
CAREER_SCAN_INTERVAL_HOURS = 6

_DISCOVERY_LOCK = asyncio.Lock()


def canonicalize_city(city: str | None) -> str:
    clean = re.sub(r"\s+", " ", (city or "").strip())
    if not clean:
        return ""
    return CITY_ALIASES.get(clean.lower(), clean)


def normalize_company_name(name: str | None) -> str:
    value = (name or "").lower().strip()
    value = re.sub(r"\([^)]*\)", " ", value)
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    for suffix in LEGAL_SUFFIXES:
        value = re.sub(rf"\b{re.escape(suffix)}\b", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def clean_official_website(url: str | None) -> tuple[str | None, str | None]:
    """Return (clean_website_url, normalized_domain) filtering out social/directory links."""
    if not url:
        return None, None
    raw = url.strip()
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower().strip(".")
    if not host:
        return None, None

    root = host[4:] if host.startswith("www.") else host
    for blocked in SOCIAL_OR_DIRECTORY_DOMAINS:
        if root == blocked or root.endswith("." + blocked):
            return None, None

    kept_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_PARAMS
    ]
    cleaned = urlunparse((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        parsed.path or "/",
        "",
        urlencode(kept_query),
        "",
    ))
    return cleaned, root


def load_json(path: Path, default: Any):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=4, ensure_ascii=False),
        encoding="utf-8",
    )


def get_configured_locations(include_db_cities: bool = True) -> list[dict[str, Any]]:
    """Load configured discovery cities and target areas dynamically from all configured sources."""
    city_map: dict[str, list[str]] = {}

    def add_city(city_name: str, areas: list[str] | None = None):
        canon = canonicalize_city(city_name)
        if not canon:
            return
        bucket = city_map.setdefault(canon, [])
        existing_lower = {a.lower() for a in bucket}
        for area in areas or []:
            clean_area = re.sub(r"\s+", " ", str(area).strip())
            if clean_area and clean_area.lower() not in existing_lower:
                bucket.append(clean_area)
                existing_lower.add(clean_area.lower())

    config = load_json(LOCATIONS_CONFIG_FILE, {})
    for item in config.get("locations", []):
        add_city(item.get("city", ""), item.get("areas", []))

    profile = load_json(CANDIDATE_PROFILE_FILE, {})
    for loc in profile.get("preferred_locations", []):
        add_city(loc)

    if include_db_cities:
        try:
            db = SessionLocal()
            try:
                db_cities = db.scalars(
                    select(Company.city).distinct().where(Company.city.is_not(None))
                ).all()
                for city_name in db_cities:
                    add_city(city_name)
            finally:
                db.close()
        except Exception:
            pass

    return [
        {"city": city, "areas": areas}
        for city, areas in city_map.items()
    ]


def is_relevant_employer(place: dict[str, Any]) -> tuple[bool, str]:
    """Filter out closed businesses, parks/buildings, coworking, directories, training institutes, and consumer venues."""
    status = place.get("business_status") or place.get("businessStatus")
    if status == "CLOSED_PERMANENTLY":
        return False, "closed_permanently"

    name = (place.get("name") or "").strip()
    if not name:
        return False, "missing_name"

    if DIRECTORY_NAME_RE.search(name):
        return False, "directory_entry"

    if PARK_OR_BUILDING_RE.search(name):
        return False, "business_park_or_building"

    website = (place.get("website") or "").strip()
    if TRAINING_OR_ACADEMY_RE.search(name) or (website and TRAINING_WEBSITE_RE.search(website)):
        return False, "training_or_academy"

    types = {str(t).lower() for t in (place.get("types") or [])}
    primary = str(place.get("primary_type") or "").lower()
    if primary:
        types.add(primary)

    if primary in STRICT_EXCLUDED_PRIMARY_TYPES:
        return False, f"excluded_primary_type:{primary}"

    strict_non_employer_types = {
        "coworking_space",
        "educational_institution",
        "university",
        "school",
        "primary_school",
        "secondary_school",
        "training_center",
        "coaching_center",
    }
    strong_employer_types = {
        "corporate_office",
        "software_company",
        "manufacturer",
        "financial_institution",
        "bank",
        "research_institute",
    }
    if types.intersection(strict_non_employer_types) and not types.intersection(strong_employer_types):
        matched = sorted(types.intersection(strict_non_employer_types))[0]
        return False, f"excluded_place_type:{matched}"

    has_corporate_signal = bool(
        types.intersection(CORPORATE_PLACE_TYPES)
        or CORPORATE_NAME_RE.search(name)
    )

    if types.intersection(EXCLUDED_PLACE_TYPES) and not has_corporate_signal:
        return False, f"excluded_place_type:{sorted(types.intersection(EXCLUDED_PLACE_TYPES))[0]}"

    return True, "relevant"


def classify_business_category(place: dict[str, Any], query_category: str) -> str:
    """Assign an industry category without assuming every discovered company is IT."""
    types = {str(t).lower() for t in (place.get("types") or [])}
    primary = str(place.get("primary_type") or "").lower()
    if primary:
        types.add(primary)

    name_lower = (place.get("name") or "").lower()

    if "bank" in types or "financial_institution" in types or "fintech" in name_lower:
        return "Fintech & Banking"
    if "telecommunications_service_provider" in types or "telecom" in name_lower:
        return "Telecom"
    if "manufacturer" in types or any(k in name_lower for k in ("motors", "automotive", "manufacturing")):
        return "Automobile & Manufacturing"
    if any(k in name_lower for k in ("biotech", "pharma", "health", "medtech")):
        return "Healthcare & Healthtech"
    if any(k in name_lower for k in ("ai ", "artificial intelligence", "analytics", "data ")):
        return "AI & Data Analytics"
    if any(k in name_lower for k in ("semiconductor", "electronics", "engineering", "r&d")):
        return "Engineering & Electronics"
    if "consultant" in types or "consulting" in name_lower:
        return "Consulting"
    if "software_company" in types or any(k in name_lower for k in ("software", "technologies", "systems", "infotech", "solutions")):
        return "IT Services & Software"

    return query_category


def _load_discovery_state() -> dict[str, Any]:
    state = load_json(DISCOVERY_STATE_FILE, {})
    if not isinstance(state, dict):
        return {"searches": {}, "last_run": None}
    state.setdefault("searches", {})
    return state


def _is_search_recent(
    state: dict[str, Any],
    search_key: str,
    now: datetime,
    cooldown_days: int,
) -> bool:
    entry = state.get("searches", {}).get(search_key)
    if not entry:
        return False
    cooldown_until = entry.get("cooldown_until")
    if not cooldown_until:
        return False
    try:
        until_dt = datetime.fromisoformat(cooldown_until)
        return until_dt > now and cooldown_days > 0
    except ValueError:
        return False


def _match_existing_db_company(
    candidate: dict[str, Any],
    by_place_id: dict[str, Company],
    by_domain: dict[str, Company],
    by_name_city: dict[tuple[str, str], Company],
) -> tuple[Company | None, str | None]:
    place_id = candidate.get("place_id")
    if place_id and place_id in by_place_id:
        return by_place_id[place_id], "place_id"

    domain = candidate.get("domain")
    if domain and domain in by_domain:
        return by_domain[domain], "domain"

    norm_name = normalize_company_name(candidate.get("name"))
    norm_city = canonicalize_city(candidate.get("city")).lower()
    if norm_name and norm_city and (norm_name, norm_city) in by_name_city:
        return by_name_city[(norm_name, norm_city)], "name_city"

    return None, None


def backfill_missing_company_fields(
    existing: Company,
    candidate: dict[str, Any],
    by_place_id: dict[str, Company] | None = None,
    by_domain: dict[str, Company] | None = None,
) -> None:
    """Backfill only missing identity/location fields without overwriting verified career/ATS/monitoring values."""
    if not existing.place_id and candidate.get("place_id"):
        existing.place_id = candidate["place_id"]
        if by_place_id is not None:
            by_place_id[existing.place_id] = existing
    if not existing.website and candidate.get("website"):
        existing.website = candidate["website"]
        if by_domain is not None and candidate.get("domain"):
            by_domain[candidate["domain"]] = existing
    if not existing.address and candidate.get("address"):
        existing.address = candidate["address"]
    if not existing.city and candidate.get("city"):
        existing.city = candidate["city"]
    if not existing.business_status and candidate.get("business_status"):
        existing.business_status = candidate["business_status"]


def apply_career_discovery_if_unverified(
    comp: Company,
    career_res: dict[str, Any],
    scanned_at: datetime,
    next_scan_at: datetime,
) -> bool:
    """Apply Phase 2A career discovery only when verified career/ATS/monitoring values are not already set."""
    has_verified_career = bool(
        comp.career_url and comp.verification_status == "CAREER_PAGE_FOUND"
    )
    if has_verified_career:
        return False

    comp.verification_status = career_res["verification_status"]
    if not comp.career_url and career_res.get("career_url"):
        comp.career_url = career_res["career_url"]
    if not comp.ats_platform and career_res.get("ats_platform"):
        comp.ats_platform = career_res["ats_platform"]
    comp.last_scanned_at = scanned_at
    comp.next_scan_at = next_scan_at
    comp.last_scan_status = career_res["last_scan_status"]
    if comp.monitoring_enabled is None:
        comp.monitoring_enabled = True
    return True


async def _run_career_discovery_batch(
    companies_to_scan: list[dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """Run Phase 2A website & career-page verification for newly registered companies."""
    if not companies_to_scan:
        return {}

    semaphore = asyncio.Semaphore(10)
    results: dict[int, dict[str, Any]] = {}

    async def _scan_impl(
        client: httpx.AsyncClient,
        comp: dict[str, Any],
        browser_session: SpaBrowserSession,
    ):
        cid = comp["id"]
        website = comp.get("website")
        if not website:
            results[cid] = {
                "verification_status": "NEEDS_RESEARCH",
                "career_url": None,
                "ats_platform": None,
                "last_scan_status": "NEEDS_RESEARCH",
            }
            return

        web_check = await check_website(client, website)
        if not web_check["accessible"] or not web_check["final_url"]:
            results[cid] = {
                "verification_status": "WEBSITE_UNAVAILABLE",
                "career_url": None,
                "ats_platform": None,
                "last_scan_status": "WEBSITE_UNAVAILABLE",
            }
            return

        career_res = await find_career_page(
            client,
            web_check["final_url"],
            homepage_html=web_check.get("html", ""),
            browser_session=browser_session,
        )
        status = career_res["verification_status"]
        results[cid] = {
            "verification_status": status,
            "career_url": career_res.get("career_url"),
            "ats_platform": career_res.get("ats_platform"),
            "last_scan_status": (
                "CAREER_PAGE_ACCESSIBLE"
                if status == "CAREER_PAGE_FOUND"
                else status
            ),
        }

    async def scan_one(
        client: httpx.AsyncClient,
        comp: dict[str, Any],
        browser_session: SpaBrowserSession,
    ):
        cid = comp["id"]
        async with semaphore:
            try:
                await asyncio.wait_for(_scan_impl(client, comp, browser_session), timeout=40)
            except asyncio.TimeoutError:
                results[cid] = {
                    "verification_status": "MANUAL_REVIEW",
                    "career_url": None,
                    "ats_platform": None,
                    "last_scan_status": "MANUAL_REVIEW_TIMEOUT",
                }
            except Exception:
                results[cid] = {
                    "verification_status": "MANUAL_REVIEW",
                    "career_url": None,
                    "ats_platform": None,
                    "last_scan_status": "MANUAL_REVIEW_ERROR",
                }

    async with httpx.AsyncClient(
        headers={"User-Agent": "CareerRadar/1.0 (phase3-career-discovery)"},
        timeout=8,
    ) as client, SpaBrowserSession() as browser_session:
        await asyncio.gather(*(scan_one(client, c, browser_session) for c in companies_to_scan))

    return results


async def run_discovery(
    *,
    cities: list[str] | None = None,
    max_areas_per_city: int = 3,
    max_queries_per_area: int = 3,
    max_pages_per_query: int = 2,
    max_api_requests: int = 25,
    discover_hubs: bool = True,
    cooldown_days: int = AREA_COOLDOWN_DAYS,
    force_refresh: bool = False,
    run_career_discovery: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run controlled, incremental, resumable multi-area & multi-industry company discovery."""
    if _DISCOVERY_LOCK.locked():
        return {
            "status": "ALREADY_RUNNING",
            "message": "Another company discovery run is already in progress.",
        }

    async with _DISCOVERY_LOCK:
        now = datetime.now(timezone.utc)
        country = load_json(LOCATIONS_CONFIG_FILE, {}).get("country", "India")
        configured = get_configured_locations(include_db_cities=not dry_run)

        if cities:
            requested = {canonicalize_city(c).lower() for c in cities if c}
            target_locations = [
                loc for loc in configured if loc["city"].lower() in requested
            ]
            # Also support an ad-hoc city explicitly passed by caller
            known_lower = {loc["city"].lower() for loc in target_locations}
            for raw_city in cities:
                canon = canonicalize_city(raw_city)
                if canon and canon.lower() not in known_lower:
                    target_locations.append({"city": canon, "areas": []})
                    known_lower.add(canon.lower())
        else:
            target_locations = configured

        state = _load_discovery_state()
        tracker = QuotaTracker(max_requests=max_api_requests)

        session = SessionLocal()
        scan_row: ScanHistory | None = None
        if not dry_run:
            scan_row = ScanHistory(
                scan_type="COMPANY_DISCOVERY",
                status="RUNNING",
                records_discovered=0,
                records_saved=0,
                records_failed=0,
                started_at=now,
            )
            session.add(scan_row)
            session.commit()
            session.refresh(scan_row)

        locations_searched: list[str] = []
        search_areas_covered: list[str] = []
        categories_searched: list[str] = []
        search_queries_executed: list[str] = []
        raw_businesses_discovered = 0
        irrelevant_filtered = 0
        excluded_records: list[dict[str, Any]] = []
        excluded_reason_counts: Counter = Counter()
        in_batch_duplicates = 0
        skipped_recent_searches = 0

        batch_by_place_id: dict[str, dict[str, Any]] = {}
        batch_by_domain: dict[str, dict[str, Any]] = {}
        batch_by_name_city: dict[tuple[str, str], dict[str, Any]] = {}
        unique_candidates: list[dict[str, Any]] = []

        try:
            async with httpx.AsyncClient(timeout=30) as places_client:
                for loc in target_locations:
                    if not tracker.can_request():
                        break

                    city = loc["city"]
                    locations_searched.append(city)

                    area_entries: list[dict[str, Any]] = [
                        {"name": area, "latitude": None, "longitude": None, "source": "configured"}
                        for area in loc.get("areas", [])
                    ]
                    seen_area_names = {a["name"].lower() for a in area_entries}

                    if discover_hubs:
                        state.setdefault("hubs", {})
                        hub_cache = state["hubs"].get(city.lower())
                        cached_fresh = False
                        if hub_cache and not force_refresh:
                            try:
                                if datetime.fromisoformat(hub_cache.get("cooldown_until", "")) > now and cooldown_days > 0:
                                    cached_fresh = True
                            except ValueError:
                                cached_fresh = False

                        if cached_fresh:
                            discovered_hubs = hub_cache.get("items", [])
                        elif tracker.can_request():
                            discovered_hubs = await discover_hubs_for_city(
                                places_client,
                                city,
                                country=country,
                                budget=tracker,
                            )
                            state["hubs"][city.lower()] = {
                                "cooldown_until": (now + timedelta(days=max(cooldown_days, 1))).isoformat(),
                                "items": discovered_hubs,
                            }
                        else:
                            discovered_hubs = []

                        for hub in discovered_hubs:
                            if hub["name"].lower() not in seen_area_names:
                                area_entries.append(hub)
                                seen_area_names.add(hub["name"].lower())

                    if not loc.get("areas") and city.lower() not in seen_area_names:
                        area_entries.append({"name": city, "latitude": None, "longitude": None, "source": "city_center"})
                        seen_area_names.add(city.lower())

                    areas_executed_in_city = 0
                    for area_info in area_entries:
                        if not tracker.can_request() or areas_executed_in_city >= max_areas_per_city:
                            break
                        area_name = area_info["name"]

                        location_bias = None
                        if area_info.get("latitude") is not None and area_info.get("longitude") is not None:
                            location_bias = {
                                "circle": {
                                    "center": {
                                        "latitude": area_info["latitude"],
                                        "longitude": area_info["longitude"],
                                    },
                                    "radius": 5000.0,
                                }
                            }

                        queries_executed_in_area = 0
                        for query_category, query_text in INDUSTRY_QUERIES:
                            if not tracker.can_request() or queries_executed_in_area >= max_queries_per_area:
                                break

                            search_key = f"{city.lower()}|{area_name.lower()}|{query_category.lower()}"
                            if not force_refresh and _is_search_recent(
                                state, search_key, now, cooldown_days
                            ):
                                skipped_recent_searches += 1
                                continue

                            full_query = (
                                f"{query_text} in {city}, {country}"
                                if area_name.lower() == city.lower()
                                else f"{query_text} in {area_name}, {city}, {country}"
                            )

                            res = await search_places_text(
                                places_client,
                                full_query,
                                city,
                                page_size=20,
                                max_pages=max_pages_per_query,
                                location_bias=location_bias,
                                budget=tracker,
                            )

                            if res["pages_fetched"] <= 0:
                                continue

                            area_label = f"{city} :: {area_name}"
                            if area_label not in search_areas_covered:
                                search_areas_covered.append(area_label)
                            if query_category not in categories_searched:
                                categories_searched.append(query_category)

                            queries_executed_in_area += 1
                            if queries_executed_in_area == 1:
                                areas_executed_in_city += 1
                            search_queries_executed.append(full_query)

                            state["searches"][search_key] = {
                                "city": city,
                                "area": area_name,
                                "category": query_category,
                                "last_searched_at": now.isoformat(),
                                "cooldown_until": (now + timedelta(days=max(cooldown_days, 1))).isoformat(),
                                "pages_fetched": res["pages_fetched"],
                                "places_found": len(res["places"]),
                            }

                            for place in res["places"]:
                                raw_businesses_discovered += 1
                                relevant, exclusion_reason = is_relevant_employer(place)
                                if not relevant:
                                    irrelevant_filtered += 1
                                    excluded_reason_counts[exclusion_reason] += 1
                                    excluded_records.append({
                                        "name": re.sub(r"\s+", " ", (place.get("name") or "").strip()),
                                        "city": canonicalize_city(place.get("city")),
                                        "search_area": area_name,
                                        "website": place.get("website"),
                                        "reason": exclusion_reason,
                                    })
                                    continue

                                clean_site, domain = clean_official_website(place.get("website"))
                                pid = place.get("place_id")
                                norm_name = normalize_company_name(place.get("name"))
                                norm_city = canonicalize_city(place.get("city")).lower()
                                name_city_key = (norm_name, norm_city) if norm_name and norm_city else None

                                if (
                                    (pid and pid in batch_by_place_id)
                                    or (domain and domain in batch_by_domain)
                                    or (name_city_key and name_city_key in batch_by_name_city)
                                ):
                                    in_batch_duplicates += 1
                                    continue

                                category = classify_business_category(place, query_category)
                                candidate = {
                                    "place_id": pid,
                                    "name": re.sub(r"\s+", " ", (place.get("name") or "").strip()),
                                    "address": place.get("address"),
                                    "city": canonicalize_city(place.get("city")),
                                    "website": clean_site,
                                    "domain": domain,
                                    "google_maps_url": place.get("google_maps_url"),
                                    "business_status": place.get("business_status") or "OPERATIONAL",
                                    "primary_type": place.get("primary_type"),
                                    "types": place.get("types", []),
                                    "category": category,
                                    "search_area": area_name,
                                    "search_query": full_query,
                                    "discovery_source": "google_places_text_search_v1",
                                    "discovered_at": now.isoformat(),
                                }
                                unique_candidates.append(candidate)
                                if pid:
                                    batch_by_place_id[pid] = candidate
                                if domain:
                                    batch_by_domain[domain] = candidate
                                if name_city_key:
                                    batch_by_name_city[name_city_key] = candidate

            if not dry_run:
                state["last_run"] = now.isoformat()
                save_json(DISCOVERY_STATE_FILE, state)

            # Deduplicate against PostgreSQL & safely register new companies
            existing_companies = session.scalars(
                select(Company).order_by(Company.id)
            ).all()

            by_place_id: dict[str, Company] = {}
            by_domain: dict[str, Company] = {}
            by_name_city: dict[tuple[str, str], Company] = {}

            for comp in existing_companies:
                if comp.place_id:
                    by_place_id[comp.place_id] = comp
                _, dom = clean_official_website(comp.website)
                if dom:
                    by_domain[dom] = comp
                nn = normalize_company_name(comp.name)
                nc = canonicalize_city(comp.city).lower()
                if nn and nc:
                    by_name_city[(nn, nc)] = comp

            existing_matched = 0
            dup_breakdown = Counter()
            new_company_rows: list[Company] = []
            without_websites = 0

            for candidate in unique_candidates:
                existing, reason = _match_existing_db_company(
                    candidate,
                    by_place_id,
                    by_domain,
                    by_name_city,
                )
                if existing:
                    existing_matched += 1
                    dup_breakdown[reason or "existing"] += 1
                    if not dry_run:
                        backfill_missing_company_fields(
                            existing,
                            candidate,
                            by_place_id=by_place_id,
                            by_domain=by_domain,
                        )
                    continue

                if not candidate.get("website"):
                    without_websites += 1

                if dry_run:
                    continue

                # Avoid rare exact-name collisions across cities/case if unique constraint applies
                exact_name_row = session.scalar(
                    select(Company).where(Company.name == candidate["name"])
                )
                if exact_name_row:
                    existing_matched += 1
                    dup_breakdown["exact_name"] += 1
                    continue

                new_comp = Company(
                    name=candidate["name"],
                    place_id=candidate.get("place_id"),
                    website=candidate.get("website"),
                    address=candidate.get("address"),
                    city=candidate.get("city"),
                    business_status=candidate.get("business_status"),
                    verification_status="NEEDS_RESEARCH",
                    monitoring_enabled=True,
                    next_scan_at=now,
                )
                session.add(new_comp)
                session.flush()
                new_company_rows.append(new_comp)

                if new_comp.place_id:
                    by_place_id[new_comp.place_id] = new_comp
                if candidate.get("domain"):
                    by_domain[candidate["domain"]] = new_comp
                nn = normalize_company_name(new_comp.name)
                nc = canonicalize_city(new_comp.city).lower()
                if nn and nc:
                    by_name_city[(nn, nc)] = new_comp

            if not dry_run:
                session.commit()

            # Trigger Phase 2A career-page discovery for newly registered companies
            career_found_count = 0
            manual_review_count = 0
            no_career_count = 0
            unavailable_count = 0

            if not dry_run and run_career_discovery and new_company_rows:
                scan_targets = [
                    {"id": c.id, "website": c.website}
                    for c in new_company_rows
                    if c.website
                ]
                career_results = await _run_career_discovery_batch(scan_targets)
                next_scan = now + timedelta(hours=CAREER_SCAN_INTERVAL_HOURS)

                for comp in new_company_rows:
                    if not comp.website:
                        continue
                    c_res = career_results.get(comp.id)
                    if not c_res:
                        continue
                    applied = apply_career_discovery_if_unverified(
                        comp, c_res, now, next_scan
                    )
                    if not applied:
                        continue

                    if c_res["verification_status"] == "CAREER_PAGE_FOUND":
                        career_found_count += 1
                    elif c_res["verification_status"] == "MANUAL_REVIEW":
                        manual_review_count += 1
                    elif c_res["verification_status"] == "NO_CAREER_PAGE_FOUND":
                        no_career_count += 1
                    elif c_res["verification_status"] == "WEBSITE_UNAVAILABLE":
                        unavailable_count += 1

                session.commit()

            # Merge discovered company metadata artifact without discarding prior history
            if not dry_run:
                existing_discovered = load_json(DISCOVERED_FILE, [])
                merged_map: dict[str, dict[str, Any]] = {}
                for row in existing_discovered:
                    key = row.get("place_id") or f"{normalize_company_name(row.get('name'))}|{canonicalize_city(row.get('city')).lower()}"
                    merged_map[key] = row
                for item in unique_candidates:
                    key = item.get("place_id") or f"{normalize_company_name(item.get('name'))}|{canonicalize_city(item.get('city')).lower()}"
                    merged_map[key] = {k: v for k, v in item.items() if k != "domain"}
                save_json(DISCOVERED_FILE, list(merged_map.values()))

                state["last_run"] = now.isoformat()
                save_json(DISCOVERY_STATE_FILE, state)

            db_company_count = session.scalar(select(func.count(Company.id))) or 0
            db_job_count = session.scalar(select(func.count(Job.record_id))) or 0
            category_breakdown = dict(Counter(c["category"] for c in unique_candidates))
            report = {
                "generated_at": now.isoformat(),
                "dry_run": dry_run,
                "status": (
                    "COMPLETED_WITH_ERRORS"
                    if tracker.errors
                    else "SUCCESS"
                ),
                "stopped_reason": tracker.stopped_reason,
                "locations_searched": locations_searched,
                "search_areas_covered": search_areas_covered,
                "categories_searched": categories_searched,
                "search_queries_executed": search_queries_executed,
                "google_places_pages_retrieved": tracker.pages_fetched,
                "api_requests_made": tracker.requests_made,
                "max_api_requests": max_api_requests,
                "skipped_recent_searches": skipped_recent_searches,
                "raw_businesses_discovered": raw_businesses_discovered,
                "irrelevant_businesses_filtered": irrelevant_filtered,
                "excluded_reason_breakdown": dict(excluded_reason_counts),
                "excluded_records": excluded_records,
                "unique_companies_identified": len(unique_candidates),
                "existing_companies_matched": existing_matched,
                "new_companies_registered": len(new_company_rows) if not dry_run else 0,
                "duplicates_skipped": {
                    "in_batch": in_batch_duplicates,
                    "existing_place_id": dup_breakdown.get("place_id", 0),
                    "existing_domain": dup_breakdown.get("domain", 0),
                    "existing_name_city": dup_breakdown.get("name_city", 0) + dup_breakdown.get("exact_name", 0),
                    "total": in_batch_duplicates + existing_matched,
                },
                "companies_without_websites": without_websites,
                "career_pages_discovered": career_found_count,
                "manual_review_companies": manual_review_count,
                "no_career_page_companies": no_career_count,
                "website_unavailable_companies": unavailable_count,
                "database_company_count": db_company_count,
                "database_job_count": db_job_count,
                "category_breakdown": category_breakdown,
                "new_company_samples": [
                    {
                        "id": c.id,
                        "name": c.name,
                        "city": c.city,
                        "website": c.website,
                        "career_url": c.career_url,
                        "ats_platform": c.ats_platform,
                        "verification_status": c.verification_status,
                    }
                    for c in new_company_rows[:25]
                ],
                "api_errors": tracker.errors,
            }

            if not dry_run:
                save_json(DISCOVERY_REPORT_FILE, report)
                history = load_json(DISCOVERY_HISTORY_FILE, [])
                if not isinstance(history, list):
                    history = []
                history.append(report)
                save_json(DISCOVERY_HISTORY_FILE, history)
                if scan_row is not None:
                    scan_row.records_discovered = len(unique_candidates)
                    scan_row.records_saved = len(new_company_rows)
                    scan_row.records_failed = len(tracker.errors)
                    scan_row.status = report["status"]
                    scan_row.completed_at = datetime.now(timezone.utc)
                    session.commit()

            return report

        except Exception:
            session.rollback()
            if not dry_run and scan_row is not None and scan_row.id is not None:
                failed = session.get(ScanHistory, scan_row.id)
                if failed:
                    failed.status = "FAILED"
                    failed.completed_at = datetime.now(timezone.utc)
                    session.commit()
            raise

        finally:
            session.close()
