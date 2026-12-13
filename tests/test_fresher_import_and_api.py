from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base, get_db
from backend.app.main import app
from backend.app.models.models import (
    Company,
    Job,
    JobApplication,
    JobSkill,
    JobSource,
    ScanHistory,
)
from import_approved_fresher_jobs import run_fresher_import


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "TEXT"


class FresherImportAndApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)

        with self.Session() as db:
            db.add_all([
                Company(
                    id=425,
                    name="Psibertech Solutions Pvt Ltd",
                    city="Chennai",
                    website="https://psibertech.com.sg/",
                    career_url="https://psibertech.com.sg/careers",
                    ats_platform="Custom",
                    verification_status="STATIC_CAREER_PAGE",
                    monitoring_enabled=True,
                ),
                Company(
                    id=184,
                    name="Aristostech India Pvt Ltd",
                    city="Chennai",
                    website="https://aristostechindia.com/",
                    career_url="https://aristostechindia.com/internship/",
                    ats_platform="Custom",
                    verification_status="STATIC_CAREER_PAGE",
                    monitoring_enabled=True,
                ),
                Company(
                    id=99,
                    name="Existing Corp",
                    city="Bengaluru",
                    website="https://existing.example.com/",
                    career_url="https://existing.example.com/careers",
                    ats_platform="Greenhouse",
                    verification_status="ATS_CAREER_PAGE",
                    monitoring_enabled=True,
                ),
            ])
            db.add(
                Job(
                    record_id="CR-00056",
                    company_id=99,
                    job_title="Graduate Engineer Trainee",
                    normalized_title="graduate engineer trainee",
                    description="Trainee Python & SQL role",
                    opportunity_type="GRADUATE_TRAINEE",
                    eligibility_status="FRESHER_ELIGIBLE",
                    publication_status="VERIFIED_ACTIVE",
                    review_status="APPROVED",
                    technologies=["Python", "SQL"],
                    experience_mentions=["0-1 years"],
                    quality_issues=[],
                    is_duplicate=False,
                )
            )
            db.add(
                JobSource(
                    job_id="CR-00056",
                    source_url="https://existing.example.com/jobs/get",
                    canonical_url="https://existing.example.com/jobs/get",
                    source_type="HTML",
                )
            )
            db.add(JobSkill(job_id="CR-00056", skill_name="Python"))
            db.commit()

        self._tmpdir = tempfile.TemporaryDirectory()
        self.preview_path = Path(self._tmpdir.name) / "preview.json"
        self.audit_jobs_path = Path(self._tmpdir.name) / "audit_jobs.json"
        self.preview_path.write_text(
            json.dumps({
                "buckets": {
                    "READY_TO_APPLY": [
                        {
                            "company": "Psibertech Solutions Pvt Ltd",
                            "company_id": 425,
                            "role": ".NET Developer (Fresher)",
                            "classification": "READY_TO_APPLY",
                            "city": "Chennai",
                            "experience": "0-0 years",
                            "graduation_eligibility": {"reason": "Compatible with 2026 batch"},
                            "skills": ["C#", ".NET", "SQL"],
                            "job_url": "https://psibertech.com.sg/careers/16",
                            "application_url": "https://psibertech.com.sg/careers/16",
                            "employer_url_verified": True,
                            "verification_status": "VERIFIED_READY_TO_APPLY",
                            "already_in_db": False,
                            "existing_db_record_id": None,
                        }
                    ],
                    "INTERNSHIP": [
                        {
                            "company": "Aristostech India Pvt Ltd",
                            "company_id": 184,
                            "role": "Internship",
                            "classification": "INTERNSHIP",
                            "job_url": "https://aristostechindia.com/internship/",
                            "application_url": "https://aristostechindia.com/internship/",
                            "employer_url_verified": True,
                            "already_in_db": False,
                        }
                    ],
                    "ELIGIBILITY_REVIEW": [
                        {"company": "Soft Suave", "role": "Software Developer", "already_in_db": False}
                    ],
                    "NOT_RELEVANT": [],
                    "EXISTING_DATABASE_RECORD": [],
                }
            }),
            encoding="utf-8",
        )
        self.audit_jobs_path.write_text(
            json.dumps([
                {
                    "company_id": 425,
                    "source_url": "https://psibertech.com.sg/careers/16",
                    "job_title": ".NET Developer (Fresher)",
                    "source_type": "HTML",
                    "description": "Entry-level .NET Developer opening in Chennai.",
                    "experience_mentions": ["0 years", "Freshers"],
                }
            ]),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self._tmpdir.cleanup()
        self.engine.dispose()

    def test_dry_run_skips_internships_and_makes_zero_writes(self) -> None:
        with self.Session() as db:
            report = run_fresher_import(
                db=db,
                preview_path=self.preview_path,
                audit_jobs_path=self.audit_jobs_path,
                dry_run=True,
            )
            self.assertTrue(report["dry_run"])
            self.assertFalse(report["database_modified"])
            self.assertEqual(len(report["eligible_to_insert"]), 1)
            self.assertEqual(report["eligible_to_insert"][0]["record_id"], "CR-00057")
            self.assertEqual(report["skipped_by_policy"]["INTERNSHIP"], 1)
            self.assertEqual(report["skipped_by_policy"]["ELIGIBILITY_REVIEW"], 1)
            self.assertEqual(len(db.scalars(select(Job)).all()), 1)

    def test_transactional_apply_deduplicates_and_preserves_existing(self) -> None:
        with self.Session() as db:
            report = run_fresher_import(
                db=db,
                preview_path=self.preview_path,
                audit_jobs_path=self.audit_jobs_path,
                dry_run=False,
            )
            db.commit()
            self.assertTrue(report["database_modified"])
            self.assertEqual(len(report["inserted"]), 1)
            self.assertEqual(report["inserted"][0]["record_id"], "CR-00057")

            all_jobs = db.scalars(select(Job)).all()
            self.assertEqual(len(all_jobs), 2)
            inserted = db.get(Job, "CR-00057")
            self.assertIsNotNone(inserted)
            self.assertEqual(inserted.eligibility_status, "FRESHER_ELIGIBLE")
            self.assertEqual(inserted.publication_status, "VERIFIED_ACTIVE")

            # Existing company metadata preserved
            existing_company = db.get(Company, 99)
            self.assertEqual(existing_company.career_url, "https://existing.example.com/careers")
            self.assertEqual(existing_company.ats_platform, "Greenhouse")

            # Re-run skips duplicate
            second_report = run_fresher_import(
                db=db,
                preview_path=self.preview_path,
                audit_jobs_path=self.audit_jobs_path,
                dry_run=False,
            )
            db.commit()
            self.assertEqual(len(second_report["inserted"]), 0)
            self.assertEqual(len(second_report["skipped_duplicates"]), 1)
            self.assertEqual(len(db.scalars(select(Job)).all()), 2)

    def test_rollback_on_failure_leaves_db_clean(self) -> None:
        def _boom(_session, _inserted):
            raise RuntimeError("Simulated mid-transaction failure")

        with self.Session() as db:
            with self.assertRaises(RuntimeError):
                run_fresher_import(
                    db=db,
                    preview_path=self.preview_path,
                    audit_jobs_path=self.audit_jobs_path,
                    dry_run=False,
                    on_before_commit=_boom,
                )

            self.assertIsNone(db.get(Job, "CR-00057"))
            self.assertEqual(len(db.scalars(select(Job)).all()), 1)
            self.assertEqual(len(db.scalars(select(ScanHistory)).all()), 0)

    def test_jobs_filters_shortlist_and_applications_api(self) -> None:
        def _override_get_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = _override_get_db
        client = TestClient(app)

        # New /api/jobs filters
        res = client.get("/api/jobs", params={"city": "Bengaluru", "track": "GRADUATE_TRAINEE", "skill": "Python"})
        self.assertEqual(res.status_code, 200)
        payload = res.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["results"][0]["city"], "Bengaluru")

        filters_res = client.get("/api/jobs/filters")
        self.assertEqual(filters_res.status_code, 200)
        filters_json = filters_res.json()
        self.assertIn("Bengaluru", filters_json["cities"])
        self.assertIn("Python", filters_json["skills"])

        shortlist_res = client.get("/api/jobs/fresher-shortlist")
        self.assertEqual(shortlist_res.status_code, 200)
        self.assertFalse(shortlist_res.json()["database_modified"])
        self.assertGreaterEqual(shortlist_res.json()["summary"]["total"], 1)

        # Save, apply, update, delete application
        save_res = client.post(
            "/api/applications/save",
            json={
                "record_id": "CR-00056",
                "company_id": 99,
                "company_name": "Existing Corp",
                "job_title": "Graduate Engineer Trainee",
                "city": "Bengaluru",
                "opportunity_type": "GRADUATE_TRAINEE",
                "eligibility_status": "FRESHER_ELIGIBLE",
                "application_url": "https://existing.example.com/jobs/get",
            },
        )
        self.assertEqual(save_res.status_code, 200)
        app_id = save_res.json()["application"]["id"]
        self.assertEqual(save_res.json()["application"]["status"], "SAVED")

        apply_res = client.post(
            "/api/applications/apply",
            json={
                "record_id": "CR-00056",
                "job_title": "Graduate Engineer Trainee",
            },
        )
        self.assertEqual(apply_res.status_code, 200)
        self.assertEqual(apply_res.json()["application"]["status"], "APPLIED")
        self.assertIsNotNone(apply_res.json()["application"]["applied_at"])

        list_res = client.get("/api/applications")
        self.assertEqual(list_res.status_code, 200)
        self.assertTrue(list_res.json()["table_ready"])
        self.assertEqual(list_res.json()["total"], 1)

        del_res = client.delete(f"/api/applications/{app_id}")
        self.assertEqual(del_res.status_code, 200)
        self.assertEqual(client.get("/api/applications").json()["total"], 0)

    def test_applications_graceful_when_table_unmigrated(self) -> None:
        JobApplication.__table__.drop(self.engine)

        def _override_get_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = _override_get_db
        client = TestClient(app)

        list_res = client.get("/api/applications")
        self.assertEqual(list_res.status_code, 200)
        self.assertFalse(list_res.json()["table_ready"])
        self.assertEqual(list_res.json()["results"], [])

        save_res = client.post(
            "/api/applications/save",
            json={"job_title": ".NET Developer (Fresher)"},
        )
        self.assertEqual(save_res.status_code, 503)


if __name__ == "__main__":
    unittest.main()
