from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base
from backend.app.linkedin_intel.classifier import classify_linkedin_opportunity
from backend.app.linkedin_intel.extractor import extract_opportunity_fields
from backend.app.models.models import Company, LinkedInOpportunity
from scripts.audit_linkedin_backfill import run_linkedin_backfill_audit
from scripts.validate_linkedin_backfill import generate_validation_report


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "TEXT"


class LinkedInBackfillAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self.json_report = self.tmp / "audit.json"
        self.csv_report = self.tmp / "audit.csv"
        self.backup_file = self.tmp / "db_backup.dump"
        self.backup_file.write_text("-- verified backup snapshot --", encoding="utf-8")

        saved_ts = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        applied_ts = datetime(2026, 12, 2, 11, 0, tzinfo=timezone.utc)

        with self.Session() as db:
            db.add(
                Company(
                    id=1,
                    name="Trioangle Technologies",
                    city="Madurai",
                    website="https://www.trioangle.com/",
                    career_url="https://www.trioangle.com/careers",
                    verification_status="CAREER_PAGE_FOUND",
                )
            )
            db.add_all([
                # 1. Incomplete record from old logo anchor: Unspecified Software Role, missing company, tokenized URL, SAVED status
                LinkedInOpportunity(
                    id=1,
                    opportunity_uid="li:old-logo-1",
                    collection_source="GMAIL_ALERT",
                    gmail_message_id="msg-001",
                    source_url="https://www.linkedin.com/comm/jobs/view/4496115586/?trkEmail=logo&otpToken=SECRET_TOKEN",
                    raw_subject="Trioangle Technologies Digital Marketing Executive",
                    raw_text=(
                        "Trioangle Technologies Digital Marketing Executive\n"
                        "Company: Trioangle Technologies\n"
                        "Role: Digital Marketing Executive\n"
                        "Location: Madurai\n"
                        "Experience: 0-1 years\n"
                    ),
                    company_name=None,
                    job_title="Unspecified Software Role",
                    normalized_title="unspecified software role",
                    location=None,
                    experience_requirement=None,
                    classification="EXPERIENCED",
                    eligibility_match_score=35,
                    application_url="https://www.linkedin.com/comm/jobs/view/4496115586/?trkEmail=logo&otpToken=SECRET_TOKEN",
                    verification_status="NEEDS_VERIFICATION",
                    user_status="SAVED",
                    saved_at=saved_ts,
                ),
                # 2. Already verified & complete record whose verified fields + APPLIED status must be preserved
                LinkedInOpportunity(
                    id=2,
                    opportunity_uid="li:verified-2",
                    collection_source="GMAIL_ALERT",
                    gmail_message_id="msg-002",
                    source_url="https://www.linkedin.com/jobs/view/999888777/",
                    raw_subject="Verified Python Role",
                    raw_text="Python Developer opening in Chennai",
                    company_name="Verified Employer Corp",
                    matched_company_id=None,
                    job_title="Senior Python Backend Engineer",
                    normalized_title="senior python backend engineer",
                    location="Chennai",
                    experience_requirement="3-5 years",
                    graduation_year_eligibility="2023",
                    required_skills=["Python", "FastAPI"],
                    classification="EXPERIENCED",
                    eligibility_match_score=20,
                    employer_verified=True,
                    official_website_url="https://verified.example.com/",
                    career_page_url="https://verified.example.com/careers",
                    application_url="https://verified.example.com/careers/py-1",
                    application_link_status="ACTIVE",
                    verification_status="VERIFIED",
                    user_status="APPLIED",
                    saved_at=saved_ts,
                    applied_at=applied_ts,
                ),
                # 3. Corrupt "Jobs similar to | Role | at | Company" with location="at"
                LinkedInOpportunity(
                    id=3,
                    opportunity_uid="li:similar-3",
                    collection_source="GMAIL_ALERT",
                    gmail_message_id="msg-003",
                    source_url="https://www.linkedin.com/comm/jobs/view/4475143735/?trkEmail=xyz&otpToken=TOK",
                    raw_subject="New jobs similar to Forward Deployed Engineer (Full-Stack Dev) at Samuga",
                    raw_text=(
                        "New jobs similar to Forward Deployed Engineer (Full-Stack Dev) at Samuga\n"
                        "Jobs similar to | Forward Deployed Engineer (Full-Stack Dev) | at | Samuga\n"
                        "https://www.linkedin.com/comm/jobs/view/4475143735/"
                    ),
                    company_name="Forward Deployed Engineer (Full-Stack Dev)",
                    job_title="Jobs similar to Forward Deployed Engineer (Full-Stack Dev) at Samuga",
                    normalized_title="jobs similar to forward deployed engineer full stack dev at samuga",
                    location="at",
                    classification="EXPERIENCED",
                    eligibility_match_score=35,
                    application_url="https://www.linkedin.com/comm/jobs/view/4475143735/?trkEmail=xyz&otpToken=TOK",
                    verification_status="NEEDS_VERIFICATION",
                    user_status="NEW",
                ),
            ])
            db.commit()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()
        self.engine.dispose()

    def test_dry_run_writes_reports_without_modifying_database(self) -> None:
        with self.Session() as db:
            report = run_linkedin_backfill_audit(
                db=db,
                apply=False,
                json_report_path=self.json_report,
                csv_report_path=self.csv_report,
            )
            self.assertTrue(report["dry_run"])
            self.assertFalse(report["database_modified"])
            self.assertEqual(report["summary"]["total_records_examined"], 3)
            self.assertGreaterEqual(report["summary"]["records_with_improved_company_names"], 2)
            self.assertGreaterEqual(report["summary"]["records_with_improved_job_titles"], 2)
            self.assertGreaterEqual(report["summary"]["records_with_cleaned_urls"], 2)
            self.assertEqual(report["summary"]["records_updated_in_db"], 0)
            self.assertTrue(self.json_report.exists())
            self.assertTrue(self.csv_report.exists())

            # Verify DB untouched
            r1 = db.get(LinkedInOpportunity, 1)
            self.assertEqual(r1.job_title, "Unspecified Software Role")
            self.assertIsNone(r1.company_name)
            self.assertIn("otpToken", r1.source_url)

    def test_apply_requires_backup_confirmation(self) -> None:
        with self.Session() as db:
            with self.assertRaises(ValueError):
                run_linkedin_backfill_audit(
                    db=db,
                    apply=True,
                    confirm_backup=False,
                    backup_file=None,
                    json_report_path=self.json_report,
                    csv_report_path=self.csv_report,
                )

    def test_apply_enriches_preserves_verified_fields_and_is_idempotent(self) -> None:
        with self.Session() as db:
            rep1 = run_linkedin_backfill_audit(
                db=db,
                apply=True,
                confirm_backup=True,
                backup_file=self.backup_file,
                json_report_path=self.json_report,
                csv_report_path=self.csv_report,
            )
            db.commit()
            self.assertTrue(rep1["database_modified"])
            self.assertEqual(rep1["summary"]["records_updated_in_db"], 2)

            # Record 1 enriched while preserving UID, message_id, user_status, saved_at
            r1 = db.get(LinkedInOpportunity, 1)
            self.assertEqual(r1.opportunity_uid, "li:old-logo-1")
            self.assertEqual(r1.gmail_message_id, "msg-001")
            self.assertEqual(r1.user_status, "SAVED")
            self.assertIsNotNone(r1.saved_at)
            self.assertEqual(r1.company_name, "Trioangle Technologies")
            self.assertEqual(r1.job_title, "Digital Marketing Executive")
            self.assertEqual(r1.location, "Madurai")
            self.assertEqual(r1.experience_requirement, "0-1 years")
            self.assertEqual(r1.source_url, "https://www.linkedin.com/jobs/view/4496115586/")
            self.assertNotIn("otpToken", r1.application_url)
            self.assertEqual(r1.classification, "NOT_RELEVANT")

            # Record 2 verified fields & APPLIED status strictly preserved
            r2 = db.get(LinkedInOpportunity, 2)
            self.assertEqual(r2.opportunity_uid, "li:verified-2")
            self.assertEqual(r2.company_name, "Verified Employer Corp")
            self.assertEqual(r2.job_title, "Senior Python Backend Engineer")
            self.assertEqual(r2.location, "Chennai")
            self.assertEqual(r2.experience_requirement, "3-5 years")
            self.assertEqual(r2.required_skills, ["Python", "FastAPI"])
            self.assertEqual(r2.career_page_url, "https://verified.example.com/careers")
            self.assertEqual(r2.application_url, "https://verified.example.com/careers/py-1")
            self.assertEqual(r2.classification, "EXPERIENCED")
            self.assertEqual(r2.eligibility_match_score, 20)
            self.assertEqual(r2.verification_status, "VERIFIED")
            self.assertTrue(r2.employer_verified)
            self.assertEqual(r2.user_status, "APPLIED")
            self.assertIsNotNone(r2.applied_at)
            self.assertEqual(r2.graduation_year_eligibility, "2023")
            self.assertEqual(r2.validation_notes or [], [])
            rep1_by_id = {rec["id"]: rec for rec in rep1["records"]}
            self.assertFalse(rep1_by_id[2]["has_changes"])

            # Record 3 corrupt fields corrected & software role with unknown exp stays RELEVANT_UNSPECIFIED
            r3 = db.get(LinkedInOpportunity, 3)
            self.assertEqual(r3.opportunity_uid, "li:similar-3")
            self.assertEqual(r3.user_status, "NEW")
            self.assertEqual(r3.company_name, "Samuga")
            self.assertEqual(r3.job_title, "Forward Deployed Engineer (Full-Stack Dev)")
            self.assertEqual(r3.classification, "RELEVANT_UNSPECIFIED")
            self.assertIsNone(r3.location)  # "at" noise cleared

            # Total row count & identities unchanged (no deletes, no duplicates created)
            rows_after_1 = db.scalars(select(LinkedInOpportunity).order_by(LinkedInOpportunity.id)).all()
            self.assertEqual(len(rows_after_1), 3)
            self.assertEqual([(r.id, r.opportunity_uid) for r in rows_after_1], [
                (1, "li:old-logo-1"),
                (2, "li:verified-2"),
                (3, "li:similar-3"),
            ])

            # Second apply run must be 100% idempotent (0 updates)
            rep2 = run_linkedin_backfill_audit(
                db=db,
                apply=True,
                confirm_backup=True,
                backup_file=self.backup_file,
                json_report_path=self.json_report,
                csv_report_path=self.csv_report,
            )
            db.commit()
            self.assertFalse(rep2["database_modified"])
            self.assertEqual(rep2["summary"]["records_with_proposed_changes"], 0)
            self.assertEqual(rep2["summary"]["records_updated_in_db"], 0)

            # Verify statuses, IDs, UIDs, and verified fields still intact after second apply
            rows_after_2 = db.scalars(select(LinkedInOpportunity).order_by(LinkedInOpportunity.id)).all()
            self.assertEqual(len(rows_after_2), 3)
            self.assertEqual([(r.id, r.opportunity_uid, r.user_status) for r in rows_after_2], [
                (1, "li:old-logo-1", "SAVED"),
                (2, "li:verified-2", "APPLIED"),
                (3, "li:similar-3", "NEW"),
            ])

    def test_validation_regression_rules_and_duplicate_reporting(self) -> None:
        # 1. Software role with unknown experience remains relevant (RELEVANT_UNSPECIFIED)
        sw_ext = extract_opportunity_fields(
            raw_text="Company: Acme Soft\nRole: Backend Python Developer\nLocation: Chennai\nSkills: Python, SQL",
            post_url="https://www.linkedin.com/jobs/view/777111222/",
        )
        sw_cls = classify_linkedin_opportunity(sw_ext, raw_text="Backend Python Developer at Acme Soft")
        self.assertEqual(sw_cls["classification"], "RELEVANT_UNSPECIFIED")

        # 2. Non-technical roles (incl. Biomedical Engineer) stay NOT_RELEVANT without assuming IT
        bio_ext = extract_opportunity_fields(
            raw_text="Company: Achievers Spot\nRole: Opening for Biomedical Engineer and Biotechnology Engineer",
        )
        bio_cls = classify_linkedin_opportunity(bio_ext, raw_text="Opening for Biomedical Engineer and Biotechnology Engineer")
        self.assertEqual(bio_cls["classification"], "NOT_RELEVANT")

        # 3 & 4. Alert reminder & LinkedIn post URL rules
        rem_ext = extract_opportunity_fields(
            raw_subject="Vishweshwari, want to continue receiving job alerts for Development Intern in Madurai?",
            raw_text="Development Intern in Madurai\nKeep job alert on\nhttps://www.linkedin.com/comm/jobs/search-results/?keywords=development+intern",
        )
        self.assertTrue(rem_ext["is_alert_reminder"])
        self.assertIsNone(rem_ext["job_title"])
        self.assertIsNone(rem_ext["company_name"])
        self.assertIsNone(rem_ext["application_url"])

        post_ext = extract_opportunity_fields(
            raw_subject="MetLife Software Engineer - Application Link",
            raw_text="MetLife is hiring freshers Software Engineer.\nhttps://www.linkedin.com/posts/hiring-software-engineer-123",
            post_url="https://www.linkedin.com/posts/hiring-software-engineer-123",
        )
        self.assertEqual(post_ext["original_post_url"], "https://www.linkedin.com/posts/hiring-software-engineer-123")
        self.assertIsNone(post_ext["application_url"])
        self.assertIsNone(post_ext["career_page_url"])

        # 5 & 6. Missing salary does NOT trigger manual review; duplicates are reported without deleting
        with self.Session() as db:
            # Verify existing Record 2 (verified, experience set, NO salary) has needs_manual_review == False
            db.add_all([
                LinkedInOpportunity(
                    id=10,
                    opportunity_uid="li:rem-10",
                    collection_source="GMAIL_ALERT",
                    gmail_message_id="msg-rem",
                    source_url="https://www.linkedin.com/comm/jobs/search-results/?keywords=development+intern&otpToken=AAA",
                    raw_subject="Vishweshwari, want to continue receiving job alerts for Development Intern in Madurai?",
                    raw_text="Development Intern\nKeep job alert on",
                    company_name=None,
                    job_title="Vishweshwari, want to continue receiving job alerts for Development Intern in Madurai?",
                    normalized_title="reminder",
                    classification="INTERNSHIP",
                    verification_status="NEEDS_VERIFICATION",
                    user_status="NEW",
                ),
                LinkedInOpportunity(
                    id=11,
                    opportunity_uid="li:post-11",
                    collection_source="GMAIL_ALERT",
                    gmail_message_id="msg-post",
                    source_url="https://www.linkedin.com/posts/metlife-software-engineer-999",
                    raw_subject="MetLife Software Engineer - Application Link",
                    raw_text="MetLife is hiring freshers Software Engineer",
                    company_name=None,
                    job_title="https://www.linkedin.com/posts/metlife-software-engineer-999",
                    normalized_title="url",
                    experience_requirement="0-0 years",
                    application_url="https://f6hhvgpg.r.ap-south-1.awstrack.me/L0/https:%2F%2Fwww.linkedin.com%2Fposts%2Fmetlife-software-engineer-999/1/0109/sig=1",
                    career_page_url="https://f6hhvgpg.r.ap-south-1.awstrack.me/L0/https:%2F%2Fwww.linkedin.com%2Fposts%2Fmetlife-software-engineer-999/1/0109/sig=1",
                    classification="FRESHER",
                    verification_status="NEEDS_VERIFICATION",
                    user_status="NEW",
                ),
                # Duplicate LinkedIn job ID pair (4496115586 also exists on Record 1)
                LinkedInOpportunity(
                    id=12,
                    opportunity_uid="li:dup-12",
                    collection_source="GMAIL_ALERT",
                    gmail_message_id="msg-dup-12",
                    source_url="https://www.linkedin.com/jobs/view/4496115586/?trk=cta2",
                    raw_subject="Trioangle Technologies Digital Marketing Executive",
                    raw_text="Digital Marketing Executive at Trioangle Technologies",
                    company_name="Trioangle Technologies",
                    job_title="Digital Marketing Executive",
                    normalized_title="digital marketing executive",
                    application_url="https://www.linkedin.com/jobs/view/4496115586/?trk=cta2",
                    classification="NOT_RELEVANT",
                    verification_status="NEEDS_VERIFICATION",
                    user_status="SAVED",
                ),
            ])
            db.commit()

            audit = run_linkedin_backfill_audit(
                db=db,
                apply=False,
                json_report_path=self.json_report,
                csv_report_path=self.csv_report,
            )
            val_json = self.tmp / "validation.json"
            val_csv = self.tmp / "validation.csv"
            val = generate_validation_report(
                db=db,
                audit_payload=audit,
                validation_json_path=val_json,
                validation_csv_path=val_csv,
            )
            self.assertTrue(val_json.exists())
            self.assertTrue(val_csv.exists())

            by_id = {r["id"]: r for r in audit["records"]}
            # Record 2 has missing salary only -> must NOT require manual review
            self.assertFalse(by_id[2]["needs_manual_review"])
            self.assertEqual(by_id[2]["review_reasons"], [])

            # Record 10 reminder does NOT invent "Intern" or company
            self.assertIsNone(by_id[10]["proposed"]["company_name"])
            self.assertNotEqual(by_id[10]["proposed"]["job_title"], "Intern")
            self.assertIn("ALERT_EMAIL_NOT_A_JOB", by_id[10]["review_reasons"])

            # Record 11 LinkedIn post is not treated as official application_url or career_page_url
            self.assertIsNone(by_id[11]["proposed"]["application_url"])
            self.assertIn("UNVERIFIED_APPLICATION_URL", by_id[11]["review_reasons"])

            # Duplicate group reported cleanly & zero records deleted
            self.assertEqual(val["duplicate_audit"]["total_duplicate_groups"], 1)
            self.assertEqual(val["duplicate_audit"]["groups"][0]["linkedin_job_id"], "4496115586")
            self.assertEqual(val["duplicate_audit"]["groups"][0]["database_record_ids"], [1, 12])
            self.assertEqual(len(db.scalars(select(LinkedInOpportunity)).all()), 6)

    def test_verified_classification_preserved_and_url_noops_do_not_trigger_updates(self) -> None:
        from backend.app.linkedin_intel.pipeline import _enrich_existing_record

        with self.Session() as db:
            verified_row = LinkedInOpportunity(
                id=20,
                opportunity_uid="li:verified-manual-20",
                collection_source="MANUAL_URL",
                source_url="https://www.linkedin.com/jobs/view/555666777/",
                raw_subject="Software Role",
                raw_text="Software Developer opening in Bengaluru",
                company_name="Verified Labs",
                job_title="Graduate Software Engineer",
                normalized_title="graduate software engineer",
                location="Bengaluru",
                experience_requirement="0-1 years",
                required_skills=["Python"],
                classification="FRESHER",
                eligibility_match_score=95,
                employer_verified=True,
                official_website_url="https://verifiedlabs.example.com/",
                career_page_url="https://verifiedlabs.example.com/careers",
                application_url="https://verifiedlabs.example.com/careers/apply",
                application_link_status="ACTIVE",
                verification_status="VERIFIED",
                user_status="SAVED",
            )
            db.add(verified_row)
            db.commit()

            # Backfill audit must leave manually verified classification & fields untouched
            rep = run_linkedin_backfill_audit(
                db=db,
                apply=True,
                confirm_backup=True,
                backup_file=self.backup_file,
                json_report_path=self.json_report,
                csv_report_path=self.csv_report,
            )
            db.commit()
            rep_by_id = {rec["id"]: rec for rec in rep["records"]}
            self.assertFalse(rep_by_id[20]["has_changes"])
            reloaded = db.get(LinkedInOpportunity, 20)
            self.assertEqual(reloaded.classification, "FRESHER")
            self.assertEqual(reloaded.user_status, "SAVED")

            # Re-ingesting identical clean URLs via _enrich_existing_record must be a no-op
            extracted = {
                "original_post_url": "https://www.linkedin.com/jobs/view/555666777/",
                "career_page_url": "https://verifiedlabs.example.com/careers",
                "application_url": "https://verifiedlabs.example.com/careers/apply",
                "required_skills": ["Python"],
            }
            _enrich_existing_record(
                db,
                reloaded,
                extracted=extracted,
                classification_result={"classification": "RELEVANT_UNSPECIFIED", "eligibility_match_score": 45, "eligibility_reason": "x"},
                validation_result={"employer_verified": True, "application_link_status": "ACTIVE", "verification_status": "VERIFIED", "is_duplicate_of_existing": False},
                combined_text="Software Developer opening in Bengaluru",
                raw_subject="Software Role",
                gmail_message_id=None,
                combined_notes=[],
            )
            self.assertEqual(reloaded.validation_notes or [], [])
            self.assertEqual(reloaded.classification, "FRESHER")
            self.assertEqual(reloaded.opportunity_uid, "li:verified-manual-20")


if __name__ == "__main__":
    unittest.main()
