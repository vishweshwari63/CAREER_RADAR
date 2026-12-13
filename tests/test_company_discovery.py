import asyncio
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

import httpx

from backend.app.discovery.company_discovery import (
    apply_career_discovery_if_unverified,
    backfill_missing_company_fields,
    clean_official_website,
    is_relevant_employer,
    run_discovery,
)
from backend.app.discovery.google_places import QuotaTracker, search_places_text
from backend.app.models.models import Company


class CompanyDiscoveryFilterTests(unittest.TestCase):
    def test_excludes_it_parks_towers_coworking_directories_and_training(self):
        cases = [
            ({"name": "SIPCOT IT Park", "types": ["corporate_office"]}, "business_park_or_building"),
            ({"name": "Golden Jubilee Biotechnology Park for Women", "primary_type": "corporate_office", "types": ["corporate_office"]}, "business_park_or_building"),
            ({"name": "Ozone Techno Park", "primary_type": "corporate_office", "types": ["corporate_office"]}, "business_park_or_building"),
            ({"name": "Tecci Park", "types": ["point_of_interest"]}, "business_park_or_building"),
            ({"name": "TICEL Park", "types": ["service"]}, "business_park_or_building"),
            ({"name": "TIDCO FINTECH TOWER", "types": ["corporate_office"]}, "business_park_or_building"),
            ({"name": "Infinity Tower", "types": ["corporate_office"]}, "business_park_or_building"),
            ({"name": "Techie Workspace", "types": ["point_of_interest"]}, "business_park_or_building"),
            ({"name": "Awfis Coworking Space", "primary_type": "coworking_space", "types": ["coworking_space", "corporate_office"]}, "business_park_or_building"),
            ({"name": "Awfis Hub", "primary_type": "coworking_space", "types": ["coworking_space", "corporate_office"]}, "excluded_primary_type:coworking_space"),
            ({"name": "Top 10 IT Companies in Chennai", "types": ["point_of_interest"]}, "directory_entry"),
            ({"name": "360DigiTMG - Data Analytics, Data Science Course Training in Chennai", "types": ["university", "educational_institution"], "website": "https://360digitmg.com/india/chennai/data-science-certification-course-training-institute"}, "training_or_academy"),
            ({"name": "Aimore Technologies - OMR, Karapakkam", "types": ["point_of_interest"], "website": "https://www.aimoretechnologies.com/software-training-institute-karapakkam-omr/"}, "training_or_academy"),
            ({"name": "FITA Academy OMR", "types": ["point_of_interest"], "website": "https://www.fita.in/fita-omr-chennai/"}, "training_or_academy"),
            ({"name": "Greens Technologies", "primary_type": "educational_institution", "types": ["educational_institution"], "website": "https://greenstech.in/data-analytics-courses-in-chennai.html"}, "training_or_academy"),
            ({"name": "T-Machine Software Solutions Pvt. Ltd.", "types": ["school", "educational_institution"]}, "excluded_place_type:educational_institution"),
            ({"name": "Closed Corp", "business_status": "CLOSED_PERMANENTLY"}, "closed_permanently"),
        ]
        for place, expected_reason in cases:
            with self.subTest(name=place["name"]):
                ok, reason = is_relevant_employer(place)
                self.assertFalse(ok)
                self.assertEqual(reason, expected_reason)

    def test_keeps_legitimate_employers(self):
        legitimate = [
            {"name": "Zuper", "primary_type": "corporate_office", "types": ["corporate_office"], "website": "https://www.zuper.co/"},
            {"name": "Tiger Analytics", "types": ["point_of_interest"], "website": "https://www.tigeranalytics.com/"},
            {"name": "Anunta - Cloud Based VDI Services | Digital Workspace", "types": ["corporate_office"], "website": "https://www.anuntatech.com/"},
            {"name": "Vestel Telecom Services", "primary_type": "corporate_office", "types": ["corporate_office", "educational_institution"]},
            {"name": "EQuad Engineering Services", "primary_type": "service", "types": ["manufacturer", "educational_institution"]},
        ]
        for place in legitimate:
            with self.subTest(name=place["name"]):
                ok, reason = is_relevant_employer(place)
                self.assertTrue(ok)
                self.assertEqual(reason, "relevant")

    def test_clean_official_website_filters_directories(self):
        self.assertEqual(clean_official_website("https://www.justdial.com/Chennai/Test"), (None, None))
        self.assertEqual(clean_official_website("https://www.linkedin.com/company/test"), (None, None))
        clean_url, domain = clean_official_website("https://www.zuper.co/?utm_source=google")
        self.assertEqual(clean_url, "https://www.zuper.co/")
        self.assertEqual(domain, "zuper.co")


class CompanyPreservationTests(unittest.TestCase):
    def test_backfill_never_overwrites_verified_fields(self):
        comp = Company(
            id=1,
            name="Wondersoft Private Limited",
            place_id="pid-1",
            website="https://www.wondersoft.com/",
            address="Old Address",
            city="Chennai",
            business_status="OPERATIONAL",
            career_url="https://www.wondersoft.com/jobs/",
            ats_platform="Greenhouse",
            verification_status="CAREER_PAGE_FOUND",
            monitoring_enabled=False,
        )
        backfill_missing_company_fields(
            comp,
            {
                "place_id": "pid-new",
                "website": "https://other.example.com/",
                "address": "New Address",
                "city": "Madurai",
                "business_status": "CLOSED_TEMPORARILY",
            },
        )
        self.assertEqual(comp.place_id, "pid-1")
        self.assertEqual(comp.website, "https://www.wondersoft.com/")
        self.assertEqual(comp.address, "Old Address")
        self.assertEqual(comp.city, "Chennai")
        self.assertEqual(comp.career_url, "https://www.wondersoft.com/jobs/")
        self.assertEqual(comp.ats_platform, "Greenhouse")
        self.assertEqual(comp.verification_status, "CAREER_PAGE_FOUND")
        self.assertFalse(comp.monitoring_enabled)

    def test_apply_career_discovery_preserves_verified_company(self):
        now = datetime.now(timezone.utc)
        comp = Company(
            id=2,
            name="Verified Co",
            website="https://verified.example.com/",
            career_url="https://boards.greenhouse.io/verified",
            ats_platform="Greenhouse",
            verification_status="CAREER_PAGE_FOUND",
            monitoring_enabled=False,
        )
        applied = apply_career_discovery_if_unverified(
            comp,
            {
                "verification_status": "NO_CAREER_PAGE_FOUND",
                "career_url": None,
                "ats_platform": None,
                "last_scan_status": "NO_CAREER_PAGE_FOUND",
            },
            now,
            now + timedelta(hours=6),
        )
        self.assertFalse(applied)
        self.assertEqual(comp.career_url, "https://boards.greenhouse.io/verified")
        self.assertEqual(comp.ats_platform, "Greenhouse")
        self.assertEqual(comp.verification_status, "CAREER_PAGE_FOUND")
        self.assertFalse(comp.monitoring_enabled)


class QuotaAndResumabilityTests(unittest.TestCase):
    def test_daily_429_stops_immediately_without_retries(self):
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(
                429,
                json={
                    "error": {
                        "code": 429,
                        "message": "Quota exceeded for quota metric 'SearchTextRequest' and limit 'SearchTextRequest per day'",
                    }
                },
            )

        async def run():
            tracker = QuotaTracker(max_requests=45)
            transport = httpx.MockTransport(handler)
            async with httpx.AsyncClient(transport=transport) as client:
                with patch("backend.app.discovery.google_places._get_api_key", return_value="test-key"):
                    res = await search_places_text(
                        client,
                        "software company in Chennai, India",
                        "Chennai",
                        max_pages=2,
                        budget=tracker,
                    )
            return res, tracker

        res, tracker = asyncio.run(run())
        self.assertEqual(calls, 1)
        self.assertEqual(tracker.requests_made, 1)
        self.assertTrue(tracker.quota_exhausted)
        self.assertEqual(res["pages_fetched"], 0)


if __name__ == "__main__":
    unittest.main()
