from __future__ import annotations

import base64
import json
import unittest

from fastapi.testclient import TestClient
import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base, get_db
from backend.app.linkedin_intel.classifier import classify_linkedin_opportunity
from backend.app.linkedin_intel.extractor import extract_opportunity_fields
from backend.app.linkedin_intel.pipeline import (
    ingest_email_notification_text,
    ingest_single_candidate,
    sync_gmail_alerts_pipeline,
)
from backend.app.main import app
from backend.app.models.models import Company, Job, JobSource, LinkedInOpportunity


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "TEXT"


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


class LinkedInIntelligenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)

        with self.Session() as db:
            db.add(
                Company(
                    id=1,
                    name="Psibertech Solutions Pvt Ltd",
                    city="Chennai",
                    website="https://psibertech.com.sg/",
                    career_url="https://psibertech.com.sg/careers",
                    verification_status="CAREER_PAGE_FOUND",
                    monitoring_enabled=True,
                )
            )
            db.add(
                Job(
                    record_id="CR-00001",
                    company_id=1,
                    job_title=".NET Developer (Fresher)",
                    normalized_title="net developer fresher",
                    description="Fresher opening at Psibertech",
                )
            )
            db.add(
                JobSource(
                    job_id="CR-00001",
                    source_url="https://psibertech.com.sg/careers/16",
                    canonical_url="https://psibertech.com.sg/careers/16",
                    source_type="HTML",
                )
            )
            db.commit()

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.engine.dispose()

    def test_post_text_and_url_extraction_strips_tracking(self) -> None:
        post_text = """
        Company: Psibertech Solutions Pvt Ltd
        Role: Software Developer (Fresher)
        Location: Chennai
        Experience: 0-1 years (2026 batch B.E. CSE eligible)
        Skills: Python, React, SQL, FastAPI, Git
        Salary: 4.5 LPA
        Apply here: https://psibertech.com.sg/careers/new-grad?utm_source=linkedin&trk=feed
        Recruiter Email: talent@psibertech.com.sg
        Posted: 2 days ago
        Deadline: 2027-01-15
        """
        extracted = extract_opportunity_fields(
            raw_text=post_text,
            post_url="https://www.linkedin.com/posts/psibertech_hiring-12345/?lipi=abc123&trk=public",
        )
        self.assertEqual(extracted["company_name"], "Psibertech Solutions Pvt Ltd")
        self.assertEqual(extracted["job_title"], "Software Developer (Fresher)")
        self.assertEqual(extracted["location"], "Chennai")
        self.assertEqual(extracted["salary"], "4.5 LPA")
        self.assertEqual(extracted["recruiter_email"], "talent@psibertech.com.sg")
        self.assertEqual(extracted["posted_date"], "2 days ago")
        self.assertEqual(extracted["deadline"], "2027-01-15")
        self.assertEqual(
            extracted["application_url"],
            "https://psibertech.com.sg/careers/new-grad",
        )
        self.assertEqual(
            extracted["original_post_url"],
            "https://www.linkedin.com/posts/psibertech_hiring-12345/",
        )
        self.assertIn("Python", extracted["required_skills"])
        self.assertIn("React", extracted["required_skills"])
        self.assertIn(2026, extracted["extracted_graduation_years"])

    def test_classification_categories(self) -> None:
        cases = [
            ("Fresher Python Developer for 2026 batch", "Software Engineer (Fresher)", "0 years", "FRESHER"),
            ("Hiring Summer Software Interns for 2026 CSE students", "Software Engineering Intern", None, "INTERNSHIP"),
            ("Graduate Engineer Trainee program for 2026 B.E graduates", "Graduate Engineer Trainee", "0 years", "GRADUATE_TRAINEE"),
            ("Requires 4+ years experience in Java microservices", "Senior Java Developer", "4+ years", "EXPERIENCED"),
            ("Hiring Field Sales Executive in Chennai", "Field Sales Executive", "0 years", "NOT_RELEVANT"),
            ("Pay registration fee Rs 1500 for guaranteed placement!", "Software Trainee", "0 years", "SUSPICIOUS_OR_UNVERIFIED"),
        ]
        for body, title, exp_hint, expected in cases:
            ext = extract_opportunity_fields(raw_text=f"Role: {title}\n{body}\nExperience: {exp_hint or ''}")
            cls = classify_linkedin_opportunity(ext, raw_text=body)
            self.assertEqual(cls["classification"], expected, f"Failed for {title}: {cls}")

    async def test_gmail_oauth_ingestion_and_dedup(self) -> None:
        html_email = """
        <html><body>
          <div>
            <a href="https://www.linkedin.com/jobs/view/987654/?trk=alert">Junior Python Developer</a>
            <span>Psibertech Solutions Pvt Ltd</span>
            <span>Chennai</span>
            <p>2026 batch B.E CSE freshers apply at https://psibertech.com.sg/careers/py2026</p>
          </div>
          <div>
            <a href="https://jobs.lever.co/acme/intern-2026?utm_source=email">Software Intern</a>
            <span>Acme Corp</span>
            <span>Bengaluru</span>
          </div>
        </body></html>
        """

        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if url.endswith("/messages") or "/messages?" in url:
                return httpx.Response(200, json={"messages": [{"id": "msg-101"}]})
            if url.endswith("/messages/msg-101") or "/messages/msg-101?" in url:
                return httpx.Response(
                    200,
                    json={
                        "id": "msg-101",
                        "payload": {
                            "headers": [
                                {"name": "Subject", "value": "LinkedIn Job Alert: Fresher roles"},
                                {"name": "Date", "value": "Sat, 06 Dec 2026 09:00:00 +0000"},
                            ],
                            "parts": [
                                {"mimeType": "text/html", "body": {"data": _b64(html_email)}},
                            ],
                        },
                    },
                )
            return httpx.Response(404)

        transport = httpx.MockTransport(handler)
        with self.Session() as db:
            res1 = await sync_gmail_alerts_pipeline(
                db,
                max_results=5,
                access_token_override="authorized-test-token",
                transport=transport,
            )
            self.assertEqual(res1["fetched_candidates"], 2)
            self.assertEqual(len(res1["created"]), 2)

            # Second sync deduplicates cleanly without creating duplicate rows
            res2 = await sync_gmail_alerts_pipeline(
                db,
                max_results=5,
                access_token_override="authorized-test-token",
                transport=transport,
            )
            self.assertEqual(len(res2["created"]), 0)
            self.assertEqual(len(res2["duplicates"]), 2)

    async def test_validation_duplicate_with_existing_job_and_never_trusts_unverified_post(self) -> None:
        with self.Session() as db:
            # Duplicate with existing CR-00001 in jobs table (does NOT alter jobs table!)
            dup_rec, created = await ingest_single_candidate(
                db,
                collection_source="POST_TEXT",
                raw_text=(
                    "Company: Psibertech Solutions Pvt Ltd\n"
                    "Role: .NET Developer (Fresher)\n"
                    "Apply: https://psibertech.com.sg/careers/16\n"
                ),
            )
            self.assertTrue(created)
            self.assertTrue(dup_rec.is_duplicate_of_existing)
            self.assertEqual(dup_rec.duplicate_job_record_id, "CR-00001")
            self.assertEqual(len(db.scalars(select(Job)).all()), 1)

            # Random LinkedIn post with no official website / ATS link MUST stay NEEDS_VERIFICATION
            unverified_rec, _ = await ingest_single_candidate(
                db,
                collection_source="LINKEDIN_POST_URL",
                post_url="https://www.linkedin.com/posts/someone_hiring-xyz-999",
                raw_text="Hiring Fresher Java Developer at Unknown Stealth Startup. Apply via post.",
            )
            self.assertFalse(unverified_rec.employer_verified)
            self.assertEqual(unverified_rec.verification_status, "NEEDS_VERIFICATION")

    def test_api_endpoints_save_apply_tabs_and_unmigrated_graceful_handling(self) -> None:
        def _override_get_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = _override_get_db
        client = TestClient(app)

        # Submit fresher post
        sub = client.post(
            "/api/linkedin-opportunities/submit-post",
            json={
                "post_url": "https://www.linkedin.com/posts/psibertech_dev-1",
                "post_text": (
                    "Company: Psibertech Solutions Pvt Ltd\n"
                    "Role: React Developer Fresher\n"
                    "Location: Chennai\n"
                    "2026 B.E CSE batch, Skills: React, TypeScript, SQL\n"
                    "Apply: https://psibertech.com.sg/careers/react-2026"
                ),
            },
        )
        self.assertEqual(sub.status_code, 200)
        opp_id = sub.json()["opportunity"]["id"]
        self.assertEqual(sub.json()["opportunity"]["classification"], "FRESHER")
        self.assertEqual(sub.json()["opportunity"]["verification_status"], "VERIFIED")

        # Submit expired email notification
        email_res = client.post(
            "/api/linkedin-opportunities/parse-email",
            json={
                "subject": "Closed Job Alert",
                "plain_text": "Software Engineer Intern at Acme https://jobs.lever.co/acme/1 - No longer accepting applications.",
            },
        )
        self.assertEqual(email_res.status_code, 200)
        self.assertEqual(email_res.json()["created"][0]["is_expired"], True)

        # Verify tabs: fresher, expired, save -> saved, apply -> applied
        self.assertEqual(client.get("/api/linkedin-opportunities", params={"tab": "fresher"}).json()["total"], 1)
        self.assertEqual(client.get("/api/linkedin-opportunities", params={"tab": "expired"}).json()["total"], 1)

        save_res = client.post(f"/api/linkedin-opportunities/{opp_id}/save")
        self.assertEqual(save_res.status_code, 200)
        self.assertEqual(save_res.json()["opportunity"]["user_status"], "SAVED")
        self.assertEqual(client.get("/api/linkedin-opportunities", params={"tab": "saved"}).json()["total"], 1)

        apply_res = client.post(f"/api/linkedin-opportunities/{opp_id}/apply")
        self.assertEqual(apply_res.status_code, 200)
        self.assertEqual(apply_res.json()["opportunity"]["user_status"], "APPLIED")
        self.assertEqual(client.get("/api/linkedin-opportunities", params={"tab": "applied"}).json()["total"], 1)

        # Graceful unmigrated table handling
        LinkedInOpportunity.__table__.drop(self.engine)
        unmigrated = client.get("/api/linkedin-opportunities")
        self.assertEqual(unmigrated.status_code, 200)
        self.assertFalse(unmigrated.json()["table_ready"])


if __name__ == "__main__":
    unittest.main()
