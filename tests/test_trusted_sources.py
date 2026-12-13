from __future__ import annotations

import json
import unittest

from fastapi import Response
import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base
from backend.app.models.models import Company, CompanySource
from backend.app.scraper.source_extractors import (
    extract_aptean_jibe_jobs,
    extract_remnow_careers,
    extract_ripplehire_jobs,
    matches_city_filter,
    run_source_monitoring_cycle,
)
from register_trusted_sources import find_existing_company, run_registration


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "TEXT"


class TrustedSourcesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_duplicate_detection_reuses_aliases_and_preserves_verified_data(self) -> None:
        with self.Session() as db:
            db.add(
                Company(
                    id=10,
                    name="LTIMindtree Limited",
                    city="Chennai",
                    website="https://www.ltm.com/",
                    career_url="https://www.ltm.com/india-careers",
                    ats_platform="RippleHire",
                    verification_status="CAREER_PAGE_FOUND",
                )
            )
            db.commit()

            companies = db.scalars(select(Company)).all()
            matched, _ = find_existing_company(
                companies,
                name="LTM",
                aliases=["LTIMindtree"],
                website="https://www.ltm.com/",
            )
            self.assertIsNotNone(matched)
            self.assertEqual(matched.id, 10)

            rep = run_registration(db=db, include_additional_verified=False, dry_run=False)
            db.commit()

            # LTM reused company id 10; Aptean + Remnow created cleanly
            self.assertEqual(len(rep["reused_existing_companies"]), 1)
            self.assertEqual(len(rep["planned_companies"]), 2)

            ltm_row = db.get(Company, 10)
            self.assertEqual(ltm_row.career_url, "https://www.ltm.com/india-careers")
            self.assertEqual(ltm_row.ats_platform, "RippleHire")

            # Aptean has 2 independent location sources
            aptean = db.scalar(select(Company).where(Company.name == "Aptean"))
            self.assertIsNotNone(aptean)
            aptean_sources = db.scalars(select(CompanySource).where(CompanySource.company_id == aptean.id)).all()
            self.assertEqual(len(aptean_sources), 2)
            self.assertEqual({s.location_filter for s in aptean_sources}, {"Madurai", "Bengaluru"})

    async def test_aptean_location_isolation_remnow_and_ripplehire_failure(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "careers.aptean.com/api/jobs" in u:
                return httpx.Response(
                    200,
                    json={
                        "totalCount": 3,
                        "jobs": [
                            {
                                "data": {
                                    "req_id": "7319",
                                    "title": "Support Technician, IT",
                                    "city": "Madurai",
                                    "state": "Tamil Nadu",
                                    "country": "India",
                                    "description": "<p>Madurai IT support</p>",
                                    "canonical_url": "https://careers.aptean.com/jobs/7319?lang=en-us",
                                    "apply_url": "https://asiapac-aptean.icims.com/jobs/7319/login",
                                }
                            },
                            {
                                "data": {
                                    "req_id": "7217",
                                    "title": "Lead Data Engineer",
                                    "city": "Bengaluru",
                                    "state": "Karnataka",
                                    "country": "India",
                                    "description": "<p>Bengaluru engineering</p>",
                                    "canonical_url": "https://careers.aptean.com/jobs/7217?lang=en-us",
                                    "apply_url": "https://asiapac-aptean.icims.com/jobs/7217/login",
                                }
                            },
                            {
                                "data": {
                                    "req_id": "7001",
                                    "title": "Junior Engineer",
                                    "city": "Bangalore",
                                    "country": "India",
                                    "description": "<p>Bangalore alias test</p>",
                                    "canonical_url": "https://careers.aptean.com/jobs/7001?lang=en-us",
                                    "apply_url": "https://asiapac-aptean.icims.com/jobs/7001/login",
                                }
                            },
                        ],
                    },
                )
            if "remnow.co.in/careers" in u:
                return httpx.Response(
                    200,
                    text="<html><body><h1>Careers in Madurai</h1><p>No open roles listed right now.</p><a href='mailto:info@remnow.co.in'>info@remnow.co.in</a></body></html>",
                )
            if "ripplehire.com" in u and request.method == "GET":
                return httpx.Response(200, text="<html><body><div id='app-wrapper'></div></body></html>")
            if "candidatejobsearch" in u and request.method == "POST":
                return httpx.Response(500, text="An unexpected error occurred")
            return httpx.Response(404)

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            madurai = await extract_aptean_jibe_jobs(client, city_filter="Madurai", location_aliases=["Madurai"])
            self.assertEqual(madurai["extraction_status"], "ACTIVE")
            self.assertEqual(len(madurai["jobs"]), 1)
            self.assertEqual(madurai["jobs"][0]["city"], "Madurai")

            bengaluru = await extract_aptean_jibe_jobs(
                client,
                city_filter="Bengaluru",
                location_aliases=["Bengaluru", "Bangalore"],
            )
            self.assertEqual(len(bengaluru["jobs"]), 2)
            self.assertNotIn("Madurai", {j["city"] for j in bengaluru["jobs"]})

            remnow = await extract_remnow_careers(client)
            self.assertEqual(remnow["extraction_status"], "NO_OPEN_ROLES")
            self.assertEqual(remnow["jobs"], [])
            self.assertEqual(remnow["contact_email"], "info@remnow.co.in")

            rh = await extract_ripplehire_jobs(
                client,
                "https://ltimindtree.ripplehire.com/candidate/?token=xviyQvbnyYZdGtozXoNm&lang=en&source=CAREERSITE",
                search_filter="Fullstack",
                geo_filter="India",
            )
            self.assertEqual(rh["extraction_status"], "EXTRACTION_FAILED")

        # Full source monitoring cycle updates status and next_scheduled_scan cleanly
        with self.Session() as db:
            run_registration(db=db, include_additional_verified=False, dry_run=False)
            db.commit()
            summaries = await run_source_monitoring_cycle(db, transport=transport, dry_run=False)
            self.assertEqual(len(summaries), 5)
            by_url = {s["source_url"]: s for s in summaries}
            self.assertEqual(by_url["https://careers.aptean.com/jobs/locations/city/Madurai"]["discovered_job_count"], 1)
            self.assertEqual(by_url["https://careers.aptean.com/jobs/locations/city/Bengaluru"]["discovered_job_count"], 2)
            self.assertEqual(by_url["https://remnow.co.in/careers"]["extraction_status"], "NO_OPEN_ROLES")
            self.assertEqual(
                by_url["https://ltimindtree.ripplehire.com/candidate/?token=xviyQvbnyYZdGtozXoNm&lang=en&source=CAREERSITE#list/search=Fullstack&geo=India"]["extraction_status"],
                "EXTRACTION_FAILED",
            )


if __name__ == "__main__":
    unittest.main()
