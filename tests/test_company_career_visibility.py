from __future__ import annotations

from datetime import datetime, timezone
import unittest

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base, get_db
from backend.app.main import app
from backend.app.models.models import Company, Job
from backend.app.scraper.company_monitor import apply_monitor_result


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "TEXT"


class CompanyCareerVisibilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)

        now = datetime(2026, 12, 6, 4, 0, tzinfo=timezone.utc)
        with self.Session() as db:
            db.add_all([
                Company(
                    id=1,
                    name="Alpha Tech",
                    city="Chennai",
                    address="12 OMR Road, Guindy, Chennai",
                    website="https://alphatech.example.com",
                    career_url="https://alphatech.example.com/careers",
                    ats_platform="Greenhouse",
                    verification_status="CAREER_PAGE_FOUND",
                    monitoring_enabled=True,
                    last_scanned_at=now,
                    next_scan_at=now,
                    last_scan_status="CAREER_PAGE_ACCESSIBLE",
                ),
                Company(
                    id=2,
                    name="Beta Systems",
                    city="Chennai",
                    address="45 Tidel Park, Taramani, Chennai",
                    website="https://betasystems.example.com",
                    career_url="   ",
                    ats_platform=None,
                    verification_status="NO_CAREER_PAGE_FOUND",
                    monitoring_enabled=True,
                    last_scanned_at=now,
                    next_scan_at=now,
                    last_scan_status="NO_CAREER_PAGE_FOUND",
                ),
                Company(
                    id=3,
                    name="Gamma Cloud",
                    city="Bangalore",
                    address="Whitefield Main Rd, Bangalore",
                    website="https://gammacloud.example.com",
                    career_url=None,
                    ats_platform=None,
                    verification_status="MANUAL_REVIEW",
                    monitoring_enabled=True,
                ),
                Company(
                    id=4,
                    name="Delta Robotics",
                    city="Coimbatore",
                    address="Saravanampatti, Coimbatore",
                    website="https://deltarobotics.example.com",
                    career_url=None,
                    ats_platform=None,
                    verification_status="WEBSITE_UNAVAILABLE",
                    monitoring_enabled=True,
                ),
                Company(
                    id=5,
                    name="Epsilon Labs",
                    city="Chennai",
                    address="Siruseri SIPCOT, Chennai",
                    website=None,
                    career_url=None,
                    ats_platform=None,
                    verification_status="NEEDS_RESEARCH",
                    monitoring_enabled=True,
                ),
                Company(
                    id=6,
                    name="Zeta Works",
                    city="Chennai",
                    address="Guindy Industrial Estate, Chennai",
                    website="https://zetaworks.example.com",
                    career_url="https://jobs.lever.co/zetaworks",
                    ats_platform="Lever",
                    verification_status="CAREER_PAGE_FOUND",
                    monitoring_enabled=True,
                ),
            ])
            db.add_all([
                Job(
                    record_id="CR-00001",
                    company_id=1,
                    job_title="Software Engineer",
                    normalized_title="software engineer",
                    description="Backend Python role",
                ),
                Job(
                    record_id="CR-00002",
                    company_id=6,
                    job_title="Frontend Engineer",
                    normalized_title="frontend engineer",
                    description="React UI role",
                ),
                Job(
                    record_id="CR-00003",
                    company_id=6,
                    job_title="QA Engineer",
                    normalized_title="qa engineer",
                    description="Playwright automation role",
                ),
            ])
            db.commit()

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.engine.dispose()

    def _client(self) -> TestClient:
        def _override_get_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = _override_get_db
        return TestClient(app)

    def test_companies_api_returns_career_url_when_present_and_null_when_missing(self) -> None:
        client = self._client()

        list_res = client.get("/api/companies", params={"sort_by": "name_asc", "limit": 20})
        self.assertEqual(list_res.status_code, 200)
        by_name = {c["name"]: c for c in list_res.json()["results"]}

        self.assertEqual(by_name["Alpha Tech"]["career_url"], "https://alphatech.example.com/careers")
        self.assertTrue(by_name["Alpha Tech"]["has_career_url"])
        self.assertEqual(by_name["Alpha Tech"]["job_count"], 1)
        self.assertEqual(by_name["Zeta Works"]["job_count"], 2)
        self.assertEqual(by_name["Beta Systems"]["job_count"], 0)
        self.assertEqual(by_name["Gamma Cloud"]["job_count"], 0)

        # Whitespace-only career_url normalizes cleanly to None and is never invented
        self.assertIsNone(by_name["Beta Systems"]["career_url"])
        self.assertFalse(by_name["Beta Systems"]["has_career_url"])

        # Company detail endpoint returns full profile fields
        detail_res = client.get("/api/companies/1")
        self.assertEqual(detail_res.status_code, 200)
        detail = detail_res.json()
        self.assertEqual(detail["career_url"], "https://alphatech.example.com/careers")
        self.assertEqual(detail["website"], "https://alphatech.example.com")
        self.assertEqual(detail["ats_platform"], "Greenhouse")
        self.assertEqual(detail["city"], "Chennai")
        self.assertEqual(detail["area"], "Guindy")
        self.assertIsNotNone(detail["last_scanned_at"])
        self.assertIsNotNone(detail["next_scan_at"])
        self.assertTrue(detail["monitoring_enabled"])

    def test_career_page_filters_ats_city_area_and_pagination(self) -> None:
        client = self._client()

        filters_res = client.get("/api/companies/filters")
        self.assertEqual(filters_res.status_code, 200)
        statuses = filters_res.json()["verification_statuses"]
        for expected in (
            "CAREER_PAGE_FOUND",
            "NO_CAREER_PAGE_FOUND",
            "MANUAL_REVIEW",
            "WEBSITE_UNAVAILABLE",
            "NEEDS_RESEARCH",
        ):
            self.assertIn(expected, statuses)
        self.assertIn("Greenhouse", filters_res.json()["ats_platforms"])

        # Filter by each career status
        for expected_status, expected_company in [
            ("CAREER_PAGE_FOUND", {"Alpha Tech", "Zeta Works"}),
            ("NO_CAREER_PAGE_FOUND", {"Beta Systems"}),
            ("MANUAL_REVIEW", {"Gamma Cloud"}),
            ("WEBSITE_UNAVAILABLE", {"Delta Robotics"}),
            ("NEEDS_RESEARCH", {"Epsilon Labs"}),
        ]:
            res = client.get("/api/companies", params={"verification_status": expected_status})
            self.assertEqual(res.status_code, 200)
            names = {c["name"] for c in res.json()["results"]}
            self.assertEqual(names, expected_company)

        # ATS platform filter
        ats_res = client.get("/api/companies", params={"ats_platform": "Lever"})
        self.assertEqual([c["name"] for c in ats_res.json()["results"]], ["Zeta Works"])

        # has_career_url filter
        has_url_res = client.get("/api/companies", params={"has_career_url": True})
        self.assertEqual(
            {c["name"] for c in has_url_res.json()["results"]},
            {"Alpha Tech", "Zeta Works"},
        )
        missing_url_res = client.get("/api/companies", params={"has_career_url": False})
        self.assertEqual(missing_url_res.json()["total"], 4)

        # City + area filters
        area_res = client.get("/api/companies", params={"city": "Chennai", "area": "Guindy"})
        self.assertEqual(
            {c["name"] for c in area_res.json()["results"]},
            {"Alpha Tech", "Zeta Works"},
        )

        # Pagination
        p1 = client.get("/api/companies", params={"sort_by": "name_asc", "limit": 2, "offset": 0}).json()
        p2 = client.get("/api/companies", params={"sort_by": "name_asc", "limit": 2, "offset": 2}).json()
        self.assertEqual(p1["total"], 6)
        self.assertTrue(p1["has_next"])
        self.assertFalse(p1["has_previous"])
        self.assertTrue(p2["has_previous"])
        self.assertNotEqual(
            [c["id"] for c in p1["results"]],
            [c["id"] for c in p2["results"]],
        )

    def test_existing_verified_career_url_is_never_overwritten_with_null(self) -> None:
        now = datetime(2026, 12, 6, 5, 0, tzinfo=timezone.utc)
        with self.Session() as db:
            verified = db.get(Company, 1)
            assert verified is not None

            # Simulate transient failed / empty rescan result
            apply_monitor_result(
                verified,
                {
                    "id": 1,
                    "status": "NO_CAREER_PAGE_FOUND",
                    "verification_status": "NO_CAREER_PAGE_FOUND",
                    "career_url": None,
                    "ats_platform": None,
                    "preserve_existing_career_url": False,
                },
                now,
            )
            db.commit()
            db.refresh(verified)

            self.assertEqual(verified.career_url, "https://alphatech.example.com/careers")
            self.assertEqual(verified.ats_platform, "Greenhouse")
            self.assertEqual(verified.verification_status, "CAREER_PAGE_FOUND")

            # Missing career page company keeps monitoring enabled and schedules next rescan
            missing = db.get(Company, 5)
            assert missing is not None
            missing.monitoring_enabled = None  # type: ignore[assignment]
            apply_monitor_result(
                missing,
                {
                    "id": 5,
                    "status": "NO_CAREER_PAGE_FOUND",
                    "verification_status": "NO_CAREER_PAGE_FOUND",
                    "career_url": None,
                    "ats_platform": None,
                    "preserve_existing_career_url": False,
                },
                now,
            )
            db.commit()
            db.refresh(missing)
            self.assertIsNone(missing.career_url)
            self.assertEqual(missing.verification_status, "NO_CAREER_PAGE_FOUND")
            self.assertTrue(missing.monitoring_enabled)
            self.assertIsNotNone(missing.next_scan_at)


if __name__ == "__main__":
    unittest.main()
