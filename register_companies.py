import json
from pathlib import Path
from datetime import datetime, timezone

from sqlalchemy import select

from backend.app.core.database import SessionLocal
from backend.app.discovery.company_discovery import (
    _match_existing_db_company,
    canonicalize_city,
    clean_official_website,
    normalize_company_name,
)
from backend.app.models.models import Company


INPUT_FILE = Path("data/verified_companies.json")


def register_companies():
    with INPUT_FILE.open("r", encoding="utf-8") as file:
        records = json.load(file)

    session = SessionLocal()

    inserted = 0
    updated = 0
    skipped = 0

    now = datetime.now(timezone.utc)

    try:
        existing_companies = session.scalars(select(Company).order_by(Company.id)).all()
        by_place_id = {c.place_id: c for c in existing_companies if c.place_id}
        by_domain = {}
        by_name_city = {}
        for comp in existing_companies:
            _, dom = clean_official_website(comp.website)
            if dom:
                by_domain[dom] = comp
            nn = normalize_company_name(comp.name)
            nc = canonicalize_city(comp.city).lower()
            if nn and nc:
                by_name_city[(nn, nc)] = comp

        for record in records:
            name = (record.get("name") or "").strip()

            if not name:
                skipped += 1
                continue

            clean_site, domain = clean_official_website(record.get("website"))
            cand = {
                "place_id": record.get("place_id"),
                "name": name,
                "city": canonicalize_city(record.get("city")),
                "domain": domain,
            }

            company, _ = _match_existing_db_company(
                cand, by_place_id, by_domain, by_name_city
            )
            if not company:
                company = session.scalar(select(Company).where(Company.name == name))

            is_new = company is None

            if is_new:
                company = Company(name=name, verification_status="NEEDS_RESEARCH")
                session.add(company)
                session.flush()

            # Preserve existing verified websites, career URLs, ATS platforms, and monitoring settings.
            if not company.place_id and record.get("place_id"):
                company.place_id = record["place_id"]
            if not company.website and clean_site:
                company.website = clean_site
            if not company.address and record.get("address"):
                company.address = record["address"]
            if not company.city and cand["city"]:
                company.city = cand["city"]
            if not company.business_status and record.get("business_status"):
                company.business_status = record["business_status"]

            has_verified_career = bool(
                company.career_url
                and company.verification_status == "CAREER_PAGE_FOUND"
            )
            verification = (record.get("verification_status") or "").upper()
            if record.get("career_url") and not has_verified_career:
                company.career_url = record["career_url"]
                if not company.ats_platform and record.get("ats_platform"):
                    company.ats_platform = record["ats_platform"]
                if verification:
                    company.verification_status = verification
            elif verification and company.verification_status in (None, "", "NEEDS_RESEARCH"):
                company.verification_status = verification

            if not company.ats_platform and record.get("ats_platform") and not has_verified_career:
                company.ats_platform = record["ats_platform"]

            if is_new or company.monitoring_enabled is None:
                company.monitoring_enabled = True

            if company.next_scan_at is None:
                company.next_scan_at = now

            if company.place_id:
                by_place_id[company.place_id] = company
            if domain:
                by_domain[domain] = company
            nn = normalize_company_name(company.name)
            nc = canonicalize_city(company.city).lower()
            if nn and nc:
                by_name_city[(nn, nc)] = company

            if is_new:
                inserted += 1
            else:
                updated += 1

        session.commit()

        print("\n========== COMPANY REGISTRATION ==========")
        print("Source records:", len(records))
        print("New companies:", inserted)
        print("Existing companies updated:", updated)
        print("Skipped:", skipped)
        print("==========================================")

    except Exception:
        session.rollback()
        raise

    finally:
        session.close()


if __name__ == "__main__":
    register_companies()