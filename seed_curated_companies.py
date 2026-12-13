import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from sqlalchemy import select

from backend.app.core.database import SessionLocal
from backend.app.models.models import Company


# Curated Chennai IT corridor companies.
# Only verified URLs are marked *_verified=True. Unverified or bot-blocked URLs
# are intentionally flagged for manual review and never stored as verified.
CURATED_COMPANIES = [
    {
        "name": "Changepond Technologies",
        "aliases": ["changepond", "changepond technologies private limited"],
        "city": "Chennai",
        "address": (
            "H-2, SIPCOT IT Park, Old Mahabalipuram Road (OMR), "
            "Siruseri, Chennai, Tamil Nadu 603103, India"
        ),
        "business_status": "OPERATIONAL",
        "website": "https://www.changepond.com/",
        "website_verified": True,
        "career_url": None,
        "career_url_verified": False,
        "manual_review_note": (
            "SPA shell (3,634 bytes) on / and /careers/ with empty sitemap; "
            "verify exact JS career route manually."
        ),
    },
    {
        "name": "Cognizant",
        "aliases": [
            "cognizant technology solutions",
            "cognizant technology solutions india",
        ],
        "city": "Chennai",
        "address": (
            "Plot No. H-4, SIPCOT IT Park, Siruseri / ELCOT SEZ, "
            "Sholinganallur, Old Mahabalipuram Road (OMR), "
            "Chennai, Tamil Nadu 600119, India"
        ),
        "business_status": "OPERATIONAL",
        "website": "https://www.cognizant.com/in/en",
        "website_verified": True,
        "career_url": None,
        "career_url_verified": False,
        "manual_review_note": (
            "Official careers redirect (https://www.cognizant.com/in/en/careers -> "
            "https://careers.cognizant.com/india-en/) returns HTTP 403 Cloudflare "
            "challenge to automated HTTP clients; flagged for manual review."
        ),
    },
    {
        "name": "Tata Consultancy Services (TCS)",
        "aliases": ["tata consultancy services", "tcs"],
        "city": "Chennai",
        "address": (
            "Plot No. 1/G1, SIPCOT IT Park, Siruseri Special Economic Zone, "
            "Navalur Post, Old Mahabalipuram Road (OMR), "
            "Chennai, Tamil Nadu 603103, India"
        ),
        "business_status": "OPERATIONAL",
        "website": "https://www.tcs.com/",
        "website_verified": True,
        "career_url": "https://www.tcs.com/careers",
        "career_url_verified": True,
        "manual_review_note": None,
    },
    {
        "name": "LatentView Analytics",
        "aliases": [
            "latentview",
            "latentview analytics limited",
            "latentview analytics private limited",
        ],
        "city": "Chennai",
        "address": (
            "5th Floor, Neville Tower, Ramanujan IT City SEZ, "
            "Rajiv Gandhi Salai (OMR), Taramani, Chennai, Tamil Nadu 600113, India"
        ),
        "business_status": "OPERATIONAL",
        "website": "https://www.latentview.com/",
        "website_verified": True,
        "career_url": "https://www.latentview.com/career/",
        "career_url_verified": True,
        "manual_review_note": None,
    },
]

LEGAL_SUFFIXES = (
    "private limited",
    "pvt ltd",
    "pvt. ltd.",
    "limited",
    "ltd",
    "inc",
    "llp",
)


def normalize_company_name(name: str | None) -> str:
    """Normalize a company name for duplicate-safe matching."""
    value = (name or "").lower().strip()
    value = re.sub(r"\([^)]*\)", " ", value)
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    for suffix in LEGAL_SUFFIXES:
        value = re.sub(rf"\b{re.escape(suffix)}\b", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def extract_domain(url: str | None) -> str | None:
    """Extract normalized domain (without www.) from a URL."""
    if not url:
        return None
    raw = url.strip()
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    hostname = (urlparse(raw).hostname or "").lower()
    if hostname.startswith("www."):
        hostname = hostname[4:]
    return hostname or None


def find_existing_company(
    existing_companies: list[Company],
    entry: dict,
) -> tuple[Company | None, str | None]:
    """Match an existing company by normalized name/aliases or domain."""
    candidate_names = {
        normalize_company_name(entry["name"]),
        *(normalize_company_name(alias) for alias in entry.get("aliases", [])),
    }
    candidate_names.discard("")

    target_domain = extract_domain(entry.get("website"))

    for company in existing_companies:
        if normalize_company_name(company.name) in candidate_names:
            return company, "normalized_name"

    if target_domain:
        for company in existing_companies:
            existing_domain = extract_domain(company.website)
            if existing_domain and existing_domain == target_domain:
                return company, "domain"

    return None, None


def inspect_suspicious_existing_companies(companies: list[Company]) -> list[dict]:
    """Read-only scan for suspicious existing domains/URLs requiring manual review."""
    curated_names = {c["name"] for c in CURATED_COMPANIES}
    flagged = []

    for company in companies:
        if company.name in curated_names:
            continue
        reasons = []
        website = company.website or ""
        career_url = company.career_url or ""
        domain = extract_domain(website)

        if not website:
            reasons.append("missing_website")
        else:
            parsed = urlparse(website)
            if any(token in website.lower() for token in ("slots", "casino", "bet", "gambl")):
                reasons.append(f"suspicious_website_content ({website})")
            if "utm_" in website.lower():
                reasons.append("utm_params_in_website")
            if parsed.path and parsed.path not in ("", "/"):
                reasons.append(f"non_root_website_path ({parsed.path})")

            if domain:
                raw_tokens = [
                    tok for tok in re.sub(
                        r"[^a-z0-9\s]",
                        " ",
                        (company.name or "").lower(),
                    ).split()
                    if len(tok) >= 3
                ]
                domain_base = domain.split(".")[0]
                if raw_tokens and not any(tok in domain_base for tok in raw_tokens):
                    reasons.append(f"domain_name_mismatch ({domain})")

        if career_url and any(
            token in career_url.lower() for token in ("/login", "signin", "sign-in")
        ):
            reasons.append(f"login_page_as_career_url ({career_url})")

        if company.verification_status == "WEBSITE_UNAVAILABLE":
            reasons.append("website_unavailable")

        if reasons:
            flagged.append({
                "id": company.id,
                "name": company.name,
                "website": company.website,
                "career_url": company.career_url,
                "reasons": reasons,
            })

    return flagged


def seed_curated_companies():
    session = SessionLocal()
    now = datetime.now(timezone.utc)

    inserted = []
    updated = []
    unchanged = []
    manual_review_curated = []

    try:
        existing_companies = session.scalars(
            select(Company).order_by(Company.id)
        ).all()

        # Report suspicious existing records without modifying them.
        suspicious_existing = inspect_suspicious_existing_companies(existing_companies)

        for entry in CURATED_COMPANIES:
            existing, match_reason = find_existing_company(existing_companies, entry)
            is_new = existing is None

            if is_new:
                company = Company(
                    name=entry["name"],
                    city=entry["city"],
                    address=entry["address"],
                    business_status=entry["business_status"],
                    monitoring_enabled=True,
                    next_scan_at=now,
                    verification_status="NEEDS_RESEARCH",
                )
                session.add(company)
                session.flush()
                existing_companies.append(company)
            else:
                company = existing

            changed_fields = []

            if not company.city and entry.get("city"):
                company.city = entry["city"]
                changed_fields.append("city")

            if not company.address and entry.get("address"):
                company.address = entry["address"]
                changed_fields.append("address")

            if not company.business_status and entry.get("business_status"):
                company.business_status = entry["business_status"]
                changed_fields.append("business_status")

            # Never overwrite a verified website with an unverified one.
            if entry.get("website_verified") and entry.get("website"):
                if not company.website:
                    company.website = entry["website"]
                    changed_fields.append("website")
            elif entry.get("website"):
                manual_review_curated.append((entry["name"], "website_unverified"))

            # Never overwrite a verified career URL with an unverified one.
            if entry.get("career_url_verified") and entry.get("career_url"):
                if not company.career_url or company.verification_status != "CAREER_PAGE_FOUND":
                    if company.career_url != entry["career_url"]:
                        company.career_url = entry["career_url"]
                        changed_fields.append("career_url")
                if company.verification_status != "CAREER_PAGE_FOUND":
                    company.verification_status = "CAREER_PAGE_FOUND"
                    changed_fields.append("verification_status")
            else:
                if not company.career_url and company.verification_status != "CAREER_PAGE_FOUND":
                    target_status = (
                        "MANUAL_REVIEW"
                        if entry.get("website_verified")
                        else "NEEDS_RESEARCH"
                    )
                    if company.verification_status != target_status:
                        company.verification_status = target_status
                        changed_fields.append("verification_status")

                if entry.get("manual_review_note"):
                    manual_review_curated.append(
                        (entry["name"], entry["manual_review_note"])
                    )

            if not company.monitoring_enabled:
                company.monitoring_enabled = True
                changed_fields.append("monitoring_enabled")

            if company.next_scan_at is None:
                company.next_scan_at = now
                changed_fields.append("next_scan_at")

            record_summary = {
                "id": company.id,
                "name": company.name,
                "website": company.website,
                "career_url": company.career_url,
                "verification_status": company.verification_status,
                "match_reason": match_reason,
                "changed_fields": changed_fields,
            }

            if is_new:
                inserted.append(record_summary)
            elif changed_fields:
                updated.append(record_summary)
            else:
                unchanged.append(record_summary)

        session.commit()

        print("\n========== CURATED CHENNAI COMPANY SEED REPORT ==========")
        print(f"Curated companies processed: {len(CURATED_COMPANIES)}")
        print(f"Newly registered:            {len(inserted)}")
        print(f"Existing matched & updated:  {len(updated)}")
        print(f"Existing unchanged:          {len(unchanged)}")

        if inserted:
            print("\n--- NEWLY REGISTERED ---")
            for item in inserted:
                print(
                    f"  [ID {item['id']}] {item['name']} | "
                    f"website={item['website']} | "
                    f"career_url={item['career_url']} | "
                    f"status={item['verification_status']}"
                )

        if updated:
            print("\n--- MATCHED & UPDATED ---")
            for item in updated:
                print(
                    f"  [ID {item['id']}] {item['name']} "
                    f"(matched by {item['match_reason']}) | "
                    f"updated={item['changed_fields']}"
                )

        if unchanged:
            print("\n--- EXISTING UNCHANGED (IDEMPOTENT) ---")
            for item in unchanged:
                print(
                    f"  [ID {item['id']}] {item['name']} "
                    f"(matched by {item['match_reason']}) | "
                    f"status={item['verification_status']}"
                )

        if manual_review_curated:
            print("\n--- CURATED COMPANIES FLAGGED FOR MANUAL REVIEW ---")
            for name, note in manual_review_curated:
                print(f"  * {name}: {note}")

        print("\n--- SUSPICIOUS EXISTING DB DOMAINS (READ-ONLY REPORT) ---")
        if suspicious_existing:
            for item in suspicious_existing:
                print(
                    f"  [ID {item['id']}] {item['name']} | "
                    f"web={item['website']} | career={item['career_url']} | "
                    f"flags={', '.join(item['reasons'])}"
                )
        else:
            print("  None found.")

        print("==========================================================")

    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    seed_curated_companies()
