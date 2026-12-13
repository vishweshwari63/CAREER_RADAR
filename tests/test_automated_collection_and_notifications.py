from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
import json
import os
import unittest
from unittest.mock import patch

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi.testclient import TestClient
import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base, get_db
from backend.app.linkedin_intel.collector import (
    GMAIL_READONLY_SCOPE,
    GMAIL_SEND_SCOPE,
    fetch_gmail_job_alerts,
    get_gmail_oauth_status,
)
from backend.app.main import app, register_scheduled_jobs
from backend.app.models.models import Company, Job, JobSkill, JobSource, NotificationOutbox, ScanHistory
from backend.app.scraper.ats_collection_engine import ATSCollectionEngine
from backend.app.scraper.greenhouse_adapter import GreenhouseAdapter
from backend.app.scraper.lever_adapter import LeverAdapter
from backend.app.scraper.workday_adapter import WorkdayAdapter
from backend.app.services.ats_persistence import COLLECTION_LOCK, persist_collected_jobs, resolve_company_for_job
from backend.app.services.notification_service import (
    build_job_notification_email,
    process_pending_notifications,
    queue_job_notification,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "TEXT"


class AutomatedCollectionAndNotificationsTests(unittest.TestCase):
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

    def test_greenhouse_lever_workday_adapters_with_mocked_http(self) -> None:
        async def run_all():
            gh_payload = {
                "jobs": [
                    {
                        "id": 9001,
                        "title": "Software Engineer - Fresher",
                        "location": {"name": "Bengaluru, India"},
                        "content": "<p>Hiring 2026 B.E. CSE freshers (0-1 years) skilled in Python, FastAPI, SQL.</p>",
                        "absolute_url": "https://boards.greenhouse.io/acmesoft/jobs/9001",
                        "departments": [{"name": "Engineering"}],
                        "offices": [{"name": "Bengaluru"}],
                        "updated_at": "2026-12-08T10:00:00Z",
                    }
                ]
            }
            lv_payload = [
                {
                    "id": "abcd1234-5678-90ef-1111-222233334444",
                    "text": "Graduate Engineer Trainee",
                    "categories": {"location": "Chennai", "department": "R&D", "commitment": "Full-time"},
                    "descriptionPlain": "Graduate Engineer Trainee opening for Java and SQL graduates.",
                    "hostedUrl": "https://jobs.lever.co/leverco/abcd1234-5678-90ef-1111-222233334444",
                    "applyUrl": "https://jobs.lever.co/leverco/abcd1234-5678-90ef-1111-222233334444/apply",
                    "createdAt": 1733600000000,
                }
            ]
            wd_payload = {
                "total": 1,
                "jobPostings": [
                    {
                        "title": "Senior Cloud Architect",
                        "externalPath": "/job/Chennai/Senior-Cloud-Architect_R-551",
                        "locationsText": "Chennai, India",
                        "postedOn": "Posted Today",
                        "bulletFields": ["R-551"],
                    }
                ],
            }

            class MockAsyncClient:
                def __init__(self, handler):
                    self._handler = handler

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    return False

                async def get(self, url, **kwargs):
                    return self._handler("GET", url, kwargs)

                async def post(self, url, **kwargs):
                    return self._handler("POST", url, kwargs)

            def gh_handler(method, url, _kw):
                return httpx.Response(200, json=gh_payload, request=httpx.Request(method, url))

            def lv_handler(method, url, _kw):
                return httpx.Response(200, json=lv_payload, request=httpx.Request(method, url))

            def wd_handler(method, url, _kw):
                return httpx.Response(200, json=wd_payload, request=httpx.Request(method, url))

            with patch("backend.app.scraper.greenhouse_adapter.httpx.AsyncClient", return_value=MockAsyncClient(gh_handler)):
                gh_res = await GreenhouseAdapter().collect_company_jobs("AcmeSoft", "https://boards.greenhouse.io/acmesoft")
            self.assertEqual(gh_res["status"], "SUCCESS")
            self.assertEqual(len(gh_res["jobs"]), 1)
            self.assertEqual(gh_res["jobs"][0]["external_id"], "9001")

            with patch("backend.app.scraper.lever_adapter.httpx.AsyncClient", return_value=MockAsyncClient(lv_handler)):
                lv_res = await LeverAdapter().collect_company_jobs("LeverCo", "https://jobs.lever.co/leverco")
            self.assertEqual(lv_res["status"], "SUCCESS")
            self.assertEqual(len(lv_res["jobs"]), 1)
            self.assertEqual(lv_res["jobs"][0]["source_platform"], "Lever")

            with patch("backend.app.scraper.workday_adapter.httpx.AsyncClient", return_value=MockAsyncClient(wd_handler)):
                wd_res = await WorkdayAdapter().collect_company_jobs("WorkdayCo", "https://wdco.wd103.myworkdayjobs.com/en-US/Careers")
            self.assertEqual(wd_res["status"], "SUCCESS")
            self.assertEqual(len(wd_res["jobs"]), 1)
            self.assertEqual(wd_res["jobs"][0]["external_id"], "R-551")
            self.assertIn("wdco.wd103.myworkdayjobs.com", wd_res["jobs"][0]["application_url"])

        asyncio.run(run_all())

    def test_persistence_dedup_updates_preserves_verified_and_outbox_e2e(self) -> None:
        with self.Session() as db:
            c1 = Company(
                id=1,
                name="Acme Software Pvt Ltd",
                website="https://acmesoft.com",
                career_url="https://boards.greenhouse.io/acmesoft",
                ats_platform="Greenhouse",
                city="Bengaluru",
                industry="IT and Software",
                verification_status="CAREER_PAGE_FOUND",
                monitoring_enabled=True,
            )
            db.add(c1)
            db.commit()

            # Resolve company by normalized name & domain
            self.assertIsNotNone(resolve_company_for_job(db, company_name="Acme Software"))

            collected_batch_1 = [
                {
                    "company_id": 1,
                    "company": "Acme Software Pvt Ltd",
                    "external_id": "9001",
                    "job_title": "Software Developer",
                    "location": "Bengaluru",
                    "description": "Hiring 2026 B.E. CSE freshers (0-1 years) skilled in Python, FastAPI, PostgreSQL. Full-time role.",
                    "application_url": "https://boards.greenhouse.io/acmesoft/jobs/9001?utm_source=gh",
                    "job_url": "https://boards.greenhouse.io/acmesoft/jobs/9001?utm_source=gh",
                    "board_url": "https://boards.greenhouse.io/acmesoft",
                    "source_platform": "Greenhouse",
                },
                {
                    "company_id": 1,
                    "company": "Acme Software Pvt Ltd",
                    "external_id": "9002",
                    "job_title": "Senior Staff Architect",
                    "location": "Bengaluru",
                    "description": "Minimum 8+ years building distributed cloud systems in Go and Kubernetes.",
                    "application_url": "https://boards.greenhouse.io/acmesoft/jobs/9002",
                    "job_url": "https://boards.greenhouse.io/acmesoft/jobs/9002",
                    "board_url": "https://boards.greenhouse.io/acmesoft",
                    "source_platform": "Greenhouse",
                },
            ]

            with patch.dict(os.environ, {"NOTIFICATION_EMAIL": "alerts.user@example.com"}):
                rep1 = asyncio.run(
                    persist_collected_jobs(
                        db,
                        collected_batch_1,
                        board_results=[{"company_id": 1, "platform": "Greenhouse", "status": "SUCCESS"}],
                        verify_live_urls=False,
                    )
                )

                self.assertEqual(rep1["new_jobs_saved"], 2)
                self.assertEqual(rep1["jobs_updated"], 0)
                self.assertEqual(rep1["duplicates_skipped"], 0)
                self.assertEqual(rep1["notifications_queued"], 2)

                jobs_in_db = db.scalars(select(Job).order_by(Job.record_id)).all()
                self.assertEqual(len(jobs_in_db), 2)
                j_fresher, j_senior = jobs_in_db[0], jobs_in_db[1]
                self.assertEqual(j_fresher.publication_status, "VERIFIED_ACTIVE")
                self.assertEqual(j_fresher.eligibility_status, "FRESHER_ELIGIBLE")
                self.assertEqual(j_senior.eligibility_status, "NOT_FRESHER_ELIGIBLE")
                # Clean URL without tracking params
                self.assertEqual(j_fresher.application_url, "https://boards.greenhouse.io/acmesoft/jobs/9001")

                # ScanHistory records actual database jobs saved (2)
                scan = db.scalar(select(ScanHistory).order_by(ScanHistory.id.desc()))
                self.assertIsNotNone(scan)
                self.assertEqual(scan.records_saved, 2)

                # Pending NotificationOutbox queued once per job
                outbox_rows = db.scalars(select(NotificationOutbox).order_by(NotificationOutbox.id)).all()
                self.assertEqual(len(outbox_rows), 2)
                self.assertTrue(all(o.delivery_status == "PENDING" for o in outbox_rows))

                # Duplicate run skips unchanged jobs and never queues duplicate notifications
                rep2 = asyncio.run(
                    persist_collected_jobs(
                        db,
                        collected_batch_1,
                        board_results=[{"company_id": 1, "platform": "Greenhouse", "status": "SUCCESS"}],
                        verify_live_urls=False,
                    )
                )
                self.assertEqual(rep2["new_jobs_saved"], 0)
                self.assertEqual(rep2["duplicates_skipped"], 2)
                self.assertEqual(rep2["notifications_queued"], 0)
                self.assertEqual(len(db.scalars(select(Job)).all()), 2)
                self.assertEqual(len(db.scalars(select(NotificationOutbox)).all()), 2)

                # Material update (changed description + new skill) updates existing record without overwriting verified fields
                updated_batch = [
                    {
                        **collected_batch_1[0],
                        "description": "Hiring 2026 B.E. CSE freshers (0-1 years) skilled in Python, FastAPI, PostgreSQL, Docker. Updated benefits.",
                    },
                    collected_batch_1[1],
                ]
                rep3 = asyncio.run(
                    persist_collected_jobs(
                        db,
                        updated_batch,
                        board_results=[{"company_id": 1, "platform": "Greenhouse", "status": "SUCCESS"}],
                        notify_on_updates=True,
                        verify_live_urls=False,
                    )
                )
                self.assertEqual(rep3["jobs_updated"], 1)
                self.assertEqual(rep3["notifications_queued"], 1)  # JOB_UPDATE queued once

    def test_gmail_mime_delivery_and_failed_retry_idempotency(self) -> None:
        with self.Session() as db:
            comp = Company(
                id=1,
                name="Acme Software",
                website="https://acmesoft.com",
                career_url="https://boards.greenhouse.io/acmesoft",
                verification_status="CAREER_PAGE_FOUND",
            )
            job_ok = Job(
                record_id="CR-00010",
                company_id=1,
                job_title="Python Backend Developer",
                normalized_title="python backend developer",
                description="Fresher developer role with Python and React.",
                opportunity_type="EMPLOYMENT",
                employment_type="FULL_TIME",
                eligibility_status="FRESHER_ELIGIBLE",
                experience_level="FRESHER",
                original_experience_text="0-1 years",
                publication_status="VERIFIED_ACTIVE",
                review_status="APPROVED",
                location="Bengaluru",
                application_url="https://boards.greenhouse.io/acmesoft/jobs/10",
                source_url="https://boards.greenhouse.io/acmesoft/jobs/10",
                ats_platform="Greenhouse",
                technologies=["Python", "React"],
                required_qualifications=["B.E.", "B.Tech"],
                graduation_years=["2026"],
            )
            job_expired = Job(
                record_id="CR-00011",
                company_id=1,
                job_title="Expired Role",
                normalized_title="expired role",
                publication_status="EXPIRED",
                is_expired=True,
                application_url="https://boards.greenhouse.io/acmesoft/jobs/11",
            )
            db.add_all([comp, job_ok, job_expired])
            db.commit()
            db.refresh(job_ok)

            # MIME email formatting
            mime_res = build_job_notification_email(
                job_ok,
                recipient_email="me@example.com",
                notification_type="NEW_JOB",
            )
            self.assertEqual(mime_res["subject"], "[CareerRadar] New Fresher Job – Python Backend Developer at Acme Software")
            decoded_bytes = base64.urlsafe_b64decode(mime_res["raw"].encode("ascii"))
            parsed_msg = message_from_bytes(decoded_bytes)
            self.assertEqual(parsed_msg["To"], "me@example.com")
            self.assertIn("Python", decoded_bytes.decode("utf-8", errors="ignore"))

            # Queue rejects expired job cleanly, accepts verified active job once
            self.assertIsNone(queue_job_notification(db, job_expired, recipient_email="me@example.com"))
            queued = queue_job_notification(db, job_ok, recipient_email="me@example.com")
            self.assertIsNotNone(queued)
            # Duplicate call does not enqueue a second NEW_JOB row
            self.assertIsNone(queue_job_notification(db, job_ok, recipient_email="me@example.com"))
            db.commit()

            # Attempt 1 fails with HTTP 500 -> marks FAILED with exponential backoff
            def fail_handler(request: httpx.Request) -> httpx.Response:
                return httpx.Response(500, json={"error": "transient"})

            res_fail = asyncio.run(
                process_pending_notifications(
                    db,
                    access_token_override="mock-token",
                    transport=httpx.MockTransport(fail_handler),
                )
            )
            self.assertEqual(res_fail["failed"], 1)
            row = db.scalar(select(NotificationOutbox))
            self.assertEqual(row.delivery_status, "FAILED")
            self.assertEqual(row.attempts, 1)
            self.assertIsNotNone(row.next_retry_at)

            # Fast-forward next_retry_at to simulate due backoff retry -> succeeds cleanly
            row.next_retry_at = datetime.now(timezone.utc) - timedelta(minutes=1)
            db.commit()

            sent_payloads = []

            def ok_handler(request: httpx.Request) -> httpx.Response:
                sent_payloads.append(json.loads(request.content.decode("utf-8")))
                return httpx.Response(200, json={"id": "gmail-msg-123"})

            res_retry = asyncio.run(
                process_pending_notifications(
                    db,
                    include_failed_retries=True,
                    access_token_override="mock-token",
                    transport=httpx.MockTransport(ok_handler),
                )
            )
            self.assertEqual(res_retry["sent"], 1)
            db.refresh(row)
            self.assertEqual(row.delivery_status, "SENT")
            self.assertIsNotNone(row.sent_at)
            self.assertIsNone(row.error_message)
            self.assertEqual(len(sent_payloads), 1)

            # Subsequent delivery sweep sends zero duplicates
            res_again = asyncio.run(
                process_pending_notifications(
                    db,
                    include_failed_retries=True,
                    access_token_override="mock-token",
                    transport=httpx.MockTransport(ok_handler),
                )
            )
            self.assertEqual(res_again["processed"], 0)
            self.assertEqual(len(sent_payloads), 1)

    def test_concurrent_lock_scheduler_and_readonly_gmail_preserved(self) -> None:
        # 1. Scheduler registration check
        sched = BackgroundScheduler(timezone="Asia/Kolkata")
        register_scheduled_jobs(sched)
        job_ids = {j.id: j for j in sched.get_jobs()}
        for expected_id in ("company_monitor", "ats_job_collection", "notification_delivery", "notification_retry"):
            self.assertIn(expected_id, job_ids)
            self.assertEqual(job_ids[expected_id].max_instances, 1)
            self.assertTrue(job_ids[expected_id].coalesce)

        # 2. Concurrent collection protection
        acquired = COLLECTION_LOCK.acquire(blocking=False)
        self.assertTrue(acquired)
        try:
            engine = ATSCollectionEngine()
            out = asyncio.run(engine.run(persist_to_db=False, write_json_artifacts=False, boards_override=[]))
            self.assertTrue(out.get("skipped_concurrent"))
            self.assertEqual(out.get("status"), "ALREADY_RUNNING")
        finally:
            COLLECTION_LOCK.release()

        # 3. Existing Gmail read-only fetch & scope status still work
        def gmail_read_handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if u.endswith("/messages") or "messages?" in u:
                return httpx.Response(200, json={"messages": [{"id": "m1"}]})
            body_txt = "Company: Acme\nRole: Python Intern\nhttps://www.linkedin.com/jobs/view/123456/"
            b64 = base64.urlsafe_b64encode(body_txt.encode("utf-8")).decode("ascii")
            return httpx.Response(
                200,
                json={
                    "id": "m1",
                    "payload": {
                        "headers": [{"name": "Subject", "value": "Acme Python Intern"}, {"name": "Date", "value": "Mon, 8 Dec 2026 10:00:00 +0000"}],
                        "mimeType": "text/plain",
                        "body": {"data": b64},
                    },
                },
            )

        alerts = asyncio.run(
            fetch_gmail_job_alerts(
                access_token_override="ro-token",
                transport=httpx.MockTransport(gmail_read_handler),
            )
        )
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["gmail_message_id"], "m1")

        # Scope check flags missing gmail.send clearly
        with patch("backend.app.linkedin_intel.collector._load_authorized_token_payload", return_value={"refresh_token": "r", "scope": GMAIL_READONLY_SCOPE}), \
             patch.dict(os.environ, {"GOOGLE_GMAIL_CLIENT_ID": "cid", "GOOGLE_GMAIL_CLIENT_SECRET": "sec", "GOOGLE_GMAIL_REFRESH_TOKEN": "rt", "NOTIFICATION_EMAIL": "u@example.com"}):
            st = get_gmail_oauth_status()
            self.assertTrue(st["has_readonly_scope"])
            self.assertFalse(st["has_send_scope"])
            self.assertTrue(st["reauthorization_required"])
            self.assertFalse(st["send_ready"])

        with patch("backend.app.linkedin_intel.collector._load_authorized_token_payload", return_value={"refresh_token": "r", "scope": f"{GMAIL_READONLY_SCOPE} {GMAIL_SEND_SCOPE}"}), \
             patch.dict(os.environ, {"GOOGLE_GMAIL_CLIENT_ID": "cid", "GOOGLE_GMAIL_CLIENT_SECRET": "sec", "GOOGLE_GMAIL_REFRESH_TOKEN": "rt", "NOTIFICATION_EMAIL": "u@example.com"}):
            st2 = get_gmail_oauth_status()
            self.assertTrue(st2["has_send_scope"])
            self.assertFalse(st2["reauthorization_required"])
            self.assertTrue(st2["send_ready"])

        # 4. API endpoints smoke test
        def override_get_db():
            with self.Session() as s:
                yield s

        app.dependency_overrides[get_db] = override_get_db
        client = TestClient(app)
        self.assertEqual(client.get("/api/collection/status").status_code, 200)
        n_stat = client.get("/api/notifications/status")
        self.assertEqual(n_stat.status_code, 200)
        self.assertTrue(n_stat.json()["table_ready"])
        self.assertEqual(client.get("/api/notifications/pending").status_code, 200)
        self.assertEqual(client.get("/api/notifications/failed").status_code, 200)
        sched_res = client.get("/api/monitor/scheduler")
        self.assertEqual(sched_res.status_code, 200)
        self.assertIn("ats_collection_interval", sched_res.json())
        self.assertIn("notification_interval", sched_res.json())


if __name__ == "__main__":
    unittest.main()
