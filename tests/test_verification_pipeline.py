from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import unittest

from fastapi.testclient import TestClient
import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base, get_db
from backend.app.main import app
from backend.app.models.models import Company, Job, JobApplication, JobSource, LinkedInOpportunity, VerificationHistory
from backend.app.scraper.company_monitor import (
    apply_monitor_result,
    evaluate_company_job_deltas,
    resolve_company_monitoring_status,
    scan_company,
)
from backend.app.verification import (
    classify_source_url,
    detect_opportunity_duplicates,
    resolve_application_url,
    validate_job_metadata,
)
from backend.app.verification.service import (
    compute_verification_stats,
    retry_failed_verifications,
    verify_job_record,
    verify_linkedin_record,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "TEXT"


class OpportunityVerificationPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.engine.dispose()

    def test_source_classification_official_ats_and_linkedin_post_rules(self) -> None:
        official = classify_source_url(
            "https://careers.acmesoft.com/jobs/123",
            company_website="https://www.acmesoft.com/",
            company_career_url="https://careers.acmesoft.com/jobs",
        )
        self.assertEqual(official["source_category"], "OFFICIAL_CAREER_PAGE")
        self.assertTrue(official["can_be_official_application_url"])

        for ats_url, expected in (
            ("https://boards.greenhouse.io/acmecorp/jobs/9876543", "Greenhouse"),
            ("https://jobs.lever.co/acmecorp/12345678-1234-1234-1234-1234567890ab", "Lever"),
            ("https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/Bengaluru/SDE_R-1001", "Workday"),
            ("https://jobs.smartrecruiters.com/Acme/7439999999-dev", "SmartRecruiters"),
            ("https://jobs.ashbyhq.com/acme/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "Ashby"),
            ("https://acme.recruitee.com/o/backend-engineer", "Recruitee"),
        ):
            res = classify_source_url(ats_url)
            self.assertEqual(res["source_category"], "ATS_PLATFORM")
            self.assertEqual(res["ats_platform"], expected)
            self.assertTrue(res["can_be_official_application_url"])

        li_post = classify_source_url("https://www.linkedin.com/posts/hr-hiring-freshers-123")
        self.assertEqual(li_post["source_category"], "LINKEDIN_POST")
        self.assertFalse(li_post["can_be_official_application_url"])

        li_job = classify_source_url("https://www.linkedin.com/jobs/view/4499887766/?trkEmail=abc")
        self.assertEqual(li_job["source_category"], "LINKEDIN_JOB")
        self.assertFalse(li_job["can_be_official_application_url"])

        job_board = classify_source_url("https://www.naukri.com/job-listings-software-engineer-123")
        self.assertEqual(job_board["source_category"], "JOB_BOARD_OR_THIRD_PARTY")
        self.assertFalse(job_board["can_be_official_application_url"])

    def test_url_resolution_redirect_tracking_removal_and_expired_soft_404(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "redir.example.com" in u:
                return httpx.Response(
                    302,
                    headers={"Location": "https://boards.greenhouse.io/acmecorp/jobs/554433?gh_src=li&utm_medium=social"},
                )
            if "greenhouse.io/acmecorp/jobs/554433" in u:
                return httpx.Response(
                    200,
                    text="<html><h1>Backend Engineer</h1><p>Responsibilities: Python APIs. Apply for this job now.</p></html>",
                )
            if "softclosed.example.com" in u:
                return httpx.Response(
                    200,
                    text="<html><h1>Software Engineer</h1><p>We are no longer accepting applications for this role. Position has been filled.</p></html>",
                )
            if "blocked403.example.com" in u:
                return httpx.Response(403, text="Forbidden")
            if "ratelimited429.example.com" in u:
                return httpx.Response(429, text="Too Many Requests")
            return httpx.Response(404, text="Not found")

        transport = httpx.MockTransport(handler)
        raw_tracked = "https://f6hhvgpg.r.ap-south-1.awstrack.me/L0/https:%2F%2Fredir.example.com%2Fapply%3Futm_source%3Dli/1/0109/sig=abc"
        res = asyncio.run(
            resolve_application_url(
                raw_tracked,
                application_url="https://redir.example.com/apply?utm_source=li",
                follow_live_redirects=True,
                transport=transport,
            )
        )
        self.assertEqual(res["original_source_url"], raw_tracked)
        self.assertEqual(res["resolved_application_url"], "https://boards.greenhouse.io/acmecorp/jobs/554433")
        self.assertNotIn("gh_src", res["resolved_application_url"])
        self.assertNotIn("utm_medium", res["resolved_application_url"])
        self.assertEqual(res["source_category"], "ATS_PLATFORM")
        self.assertEqual(res["ats_platform"], "Greenhouse")
        self.assertEqual(res["ats_job_id"], "554433")

        with self.Session() as db:
            comp = Company(
                id=1,
                name="Acme Corp",
                website="https://acmecorp.com",
                career_url="https://acmecorp.com/careers",
                verification_status="CAREER_PAGE_FOUND",
            )
            soft_job = Job(
                record_id="JOB-SOFT-404",
                company_id=1,
                job_title="Software Engineer",
                normalized_title="software engineer",
                application_url="https://softclosed.example.com/jobs/1",
                source_url="https://softclosed.example.com/jobs/1",
            )
            j403 = Job(
                record_id="JOB-403",
                company_id=1,
                job_title="Verified Active Engineer",
                normalized_title="verified active engineer",
                publication_status="VERIFIED_ACTIVE",
                review_status="APPROVED",
                application_url="https://blocked403.example.com/jobs/2",
                source_url="https://blocked403.example.com/jobs/2",
            )
            j429 = Job(
                record_id="JOB-429",
                company_id=1,
                job_title="Data Engineer",
                normalized_title="data engineer",
                publication_status="UNVERIFIED",
                review_status="PENDING_VERIFICATION",
                application_url="https://ratelimited429.example.com/jobs/3",
                source_url="https://ratelimited429.example.com/jobs/3",
            )
            db.add_all([comp, soft_job, j403, j429])
            db.commit()

            r_soft = asyncio.run(verify_job_record(db, soft_job, live_check=True, persist=True, transport=transport))
            self.assertIn(r_soft["verification_status"], {"CLOSED", "EXPIRED"})
            self.assertEqual(r_soft["application_availability"], "CLOSED_OR_EXPIRED")
            self.assertFalse(r_soft["has_valid_application_destination"])

            # 403 on already verified record -> reports ACCESS_RESTRICTED, never marks EXPIRED/CLOSED and preserves VERIFIED_ACTIVE
            r_403 = asyncio.run(verify_job_record(db, j403, live_check=True, persist=True, transport=transport))
            self.assertEqual(r_403["verification_status"], "ACCESS_RESTRICTED")
            self.assertFalse(j403.is_expired)
            self.assertEqual(j403.publication_status, "VERIFIED_ACTIVE")

            # 429 on unverified record -> ACCESS_RESTRICTED with retry count incremented
            r_429 = asyncio.run(verify_job_record(db, j429, live_check=True, persist=True, transport=transport))
            self.assertEqual(r_429["verification_status"], "ACCESS_RESTRICTED")
            self.assertEqual(r_429["retry_count"], 1)
            self.assertFalse(j429.is_expired)

    def test_unknown_experience_and_non_technical_it_company_validation(self) -> None:
        # Software job with unknown experience remains discoverable without inventing experience
        sw = validate_job_metadata(
            company_name="Acme Soft",
            job_title="Backend Software Engineer",
            description="Build REST services using Python and SQL.",
            skills=["Python", "SQL"],
            company_industry="IT and Software",
            verification_status="VERIFIED",
            source_category="ATS_PLATFORM",
            application_availability="DIRECT_APPLICATION_OPEN",
        )
        self.assertEqual(sw["axes"]["candidate_eligibility"]["experience_level"], "NOT_SPECIFIED")
        self.assertEqual(sw["axes"]["job_relevance"]["category"], "IT_SOFTWARE")
        self.assertTrue(sw["is_software_discoverable"])

        # Non-technical role at an IT company must NOT become IT_SOFTWARE
        hr_at_it = validate_job_metadata(
            company_name="TechSoft Systems",
            job_title="HR Recruiter",
            description="End to end campus recruitment and onboarding coordination.",
            company_industry="IT and Software",
        )
        self.assertEqual(hr_at_it["axes"]["job_relevance"]["category"], "NON_IT")
        self.assertFalse(hr_at_it["is_software_discoverable"])

    def test_non_destructive_duplicate_detection_preserves_applications(self) -> None:
        with self.Session() as db:
            comp = Company(id=1, name="Trioangle Technologies", website="https://www.trioangle.com/", career_url="https://www.trioangle.com/careers", verification_status="CAREER_PAGE_FOUND")
            j1 = Job(
                record_id="JOB-100",
                company_id=1,
                job_title="Python Developer",
                normalized_title="python developer",
                location="Madurai",
                application_url="https://boards.greenhouse.io/trioangle/jobs/7770001",
                source_url="https://www.linkedin.com/jobs/view/888999111/",
            )
            app_row = JobApplication(
                application_key="job:JOB-100",
                record_id="JOB-100",
                company_id=1,
                company_name="Trioangle Technologies",
                job_title="Python Developer",
                status="SAVED",
            )
            li_dup = LinkedInOpportunity(
                id=5,
                opportunity_uid="li:dup-test-5",
                collection_source="MANUAL_URL",
                source_url="https://www.linkedin.com/comm/jobs/view/888999111/?trk=abc",
                company_name="Trioangle Technologies",
                job_title="Python Developer",
                normalized_title="python developer",
                location="Madurai",
                application_url="https://boards.greenhouse.io/trioangle/jobs/7770001?utm_source=li",
                verification_status="NEEDS_VERIFICATION",
                user_status="APPLIED",
            )
            db.add_all([comp, j1, app_row, li_dup])
            db.commit()

            dup = detect_opportunity_duplicates(
                db,
                exclude_linkedin_id=5,
                company_name="Trioangle Technologies",
                job_title="Python Developer",
                location="Madurai",
                source_url=li_dup.source_url,
                application_url=li_dup.application_url,
            )
            self.assertTrue(dup["is_duplicate"])
            self.assertEqual(dup["duplicate_of"], "JOB-100")

            # Running verification flags duplicate non-destructively without deleting rows or changing user status
            asyncio.run(verify_linkedin_record(db, li_dup, live_check=False, persist=True))
            self.assertEqual(len(db.scalars(select(Job)).all()), 1)
            self.assertEqual(len(db.scalars(select(LinkedInOpportunity)).all()), 1)
            self.assertEqual(db.get(JobApplication, app_row.id).status, "SAVED")
            self.assertEqual(db.get(LinkedInOpportunity, 5).user_status, "APPLIED")

    def test_company_monitoring_states_and_job_deltas(self) -> None:
        now = datetime.now(timezone.utc)
        c_unscanned = Company(id=1, name="Fresh Co", verification_status="NEEDS_RESEARCH")
        self.assertEqual(resolve_company_monitoring_status(c_unscanned, active_job_count=0), "NOT_YET_SCANNED")

        c_restricted = Company(
            id=2,
            name="Restricted Co",
            website="https://restricted.example.com",
            career_url="https://restricted.example.com/careers",
            verification_status="CAREER_PAGE_FOUND",
            last_scanned_at=now,
            last_scan_status="ACCESS_RESTRICTED",
        )
        self.assertEqual(resolve_company_monitoring_status(c_restricted, active_job_count=0), "ACCESS_RESTRICTED")

        # HTTP 403 during scan_company must return ACCESS_RESTRICTED and preserve verified career_url
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/careers":
                return httpx.Response(403, text="Cloudflare block")
            return httpx.Response(200, text="<html><body><a href='/careers'>Careers</a></body></html>")

        async def run_scan():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                sem = asyncio.Semaphore(1)
                return await scan_company(
                    client,
                    sem,
                    {
                        "id": 2,
                        "website": "https://restricted.example.com",
                        "career_url": "https://restricted.example.com/careers",
                        "ats_platform": "Custom",
                        "verification_status": "CAREER_PAGE_FOUND",
                    },
                )

        scan_res = asyncio.run(run_scan())
        self.assertEqual(scan_res["status"], "ACCESS_RESTRICTED")
        self.assertTrue(scan_res["preserve_existing_career_url"])
        apply_monitor_result(c_restricted, scan_res, now)
        self.assertEqual(c_restricted.career_url, "https://restricted.example.com/careers")
        self.assertEqual(c_restricted.verification_status, "CAREER_PAGE_FOUND")

        # Job delta tracking detects new, changed description, and closed jobs ONLY when scan succeeded
        existing = [
            Job(record_id="J1", company_id=2, job_title="Backend Engineer", normalized_title="backend engineer", description="Old Python specs", application_url="https://restricted.example.com/jobs/1"),
            Job(record_id="J2", company_id=2, job_title="Old Role", normalized_title="old role", description="Legacy", application_url="https://restricted.example.com/jobs/2"),
        ]
        observed = [
            {"job_title": "Backend Engineer", "description": "New Python + FastAPI specs", "application_url": "https://restricted.example.com/jobs/1"},
            {"job_title": "Frontend Intern", "description": "React UI role", "application_url": "https://restricted.example.com/jobs/3"},
        ]
        deltas_ok = evaluate_company_job_deltas(existing, observed, scan_succeeded=True, now=now)
        self.assertEqual(len(deltas_ok["new_jobs"]), 1)
        self.assertEqual(len(deltas_ok["changed_descriptions"]), 1)
        self.assertEqual(len(deltas_ok["removed_or_closed"]), 1)

        deltas_blocked = evaluate_company_job_deltas(existing, [], scan_succeeded=False, now=now)
        self.assertEqual(deltas_blocked["removed_or_closed"], [])

    def test_verification_api_endpoints_and_retry_flow(self) -> None:
        with self.Session() as db:
            comp = Company(
                id=1,
                name="Acme Corp",
                website="https://acmecorp.com",
                career_url="https://acmecorp.com/careers",
                verification_status="CAREER_PAGE_FOUND",
                last_scanned_at=datetime.now(timezone.utc),
                last_scan_status="CAREER_PAGE_ACCESSIBLE",
            )
            job_ok = Job(
                record_id="JOB-API-1",
                company_id=1,
                job_title="Software Engineer",
                normalized_title="software engineer",
                publication_status="VERIFIED_ACTIVE",
                review_status="APPROVED",
                application_url="https://boards.greenhouse.io/acmecorp/jobs/101",
                source_url="https://boards.greenhouse.io/acmecorp/jobs/101",
            )
            job_retry = Job(
                record_id="JOB-API-2",
                company_id=1,
                job_title="QA Engineer",
                normalized_title="qa engineer",
                publication_status="UNVERIFIED",
                review_status="PENDING_VERIFICATION",
                application_url="https://boards.greenhouse.io/acmecorp/jobs/102",
                source_url="https://boards.greenhouse.io/acmecorp/jobs/102",
            )
            db.add_all([comp, job_ok, job_retry])
            db.commit()

        def override_get_db():
            with self.Session() as s:
                yield s

        app.dependency_overrides[get_db] = override_get_db
        client = TestClient(app)

        stats_res = client.get("/api/verification/stats")
        self.assertEqual(stats_res.status_code, 200)
        self.assertEqual(stats_res.json()["jobs"]["total"], 2)

        opp_res = client.get("/api/verification/opportunities?source_type_group=jobs&limit=10&offset=0")
        self.assertEqual(opp_res.status_code, 200)
        self.assertEqual(opp_res.json()["total"], 2)

        resolve_res = client.post(
            "/api/verification/resolve-url",
            json={"source_url": "https://www.linkedin.com/posts/hiring-freshers-555", "follow_live_redirects": False},
        )
        self.assertEqual(resolve_res.status_code, 200)
        self.assertEqual(resolve_res.json()["source_category"], "LINKEDIN_POST")
        self.assertIsNone(resolve_res.json()["resolved_application_url"])

        verify_res = client.post(
            "/api/verification/jobs/JOB-API-2/verify",
            json={"live_check": False, "persist": True},
        )
        self.assertEqual(verify_res.status_code, 200)
        self.assertEqual(verify_res.json()["verification_status"], "VERIFIED")

        hist_res = client.get("/api/verification/history?target_type=JOB&target_id=JOB-API-2")
        self.assertEqual(hist_res.status_code, 200)
        self.assertTrue(hist_res.json()["table_ready"])
        self.assertEqual(hist_res.json()["total"], 1)

        comp_res = client.get("/api/verification/companies/status?monitoring_status=OPENINGS_DETECTED")
        self.assertEqual(comp_res.status_code, 200)
        self.assertEqual(comp_res.json()["total"], 1)

        # Retry helper runs cleanly across failed/pending targets
        with self.Session() as db:
            retry_out = asyncio.run(retry_failed_verifications(db, limit=5, live_check=False, persist=False))
            self.assertEqual(retry_out["retried_count"], 0)  # JOB-API-2 was already verified above
            self.assertIsNotNone(compute_verification_stats(db))


if __name__ == "__main__":
    unittest.main()
