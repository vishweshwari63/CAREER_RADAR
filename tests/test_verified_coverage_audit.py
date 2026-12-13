from __future__ import annotations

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
from backend.app.discovery.verified_coverage_audit import (
    AUDIT_433_OUTPUT_FILE,
    PORTAL_AUDIT_OUTPUT_FILE,
    SAFE_PREVIEW_OUTPUT_FILE,
    validate_employer_identity,
)
from backend.app.models.models import Company, Job
from import_verified_jobs import run_verified_coverage_import


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "TEXT"


class VerifiedCoverageAuditTests(unittest.TestCase):
    def test_employer_identity_validation_rules(self) -> None:
        comp = Company(
            id=10,
            name="Example Tech Pvt Ltd",
            website="https://www.exampletech.in/",
            career_url="https://www.exampletech.in/careers",
        )
        ok_same, _ = validate_employer_identity(comp, "https://careers.exampletech.in/jobs/1")
        self.assertTrue(ok_same)

        ok_ats, _ = validate_employer_identity(comp, "https://boards.greenhouse.io/exampletech/jobs/1")
        self.assertTrue(ok_ats)

        ok_mailto, _ = validate_employer_identity(comp, "mailto:jobs@exampletech.in?subject=Apply")
        self.assertTrue(ok_mailto)

        bad_dom, _ = validate_employer_identity(comp, "https://unrelated-spam-site.com/apply")
        self.assertFalse(bad_dom)

    def test_generated_433_audit_and_safe_preview_files_are_consistent(self) -> None:
        self.assertTrue(AUDIT_433_OUTPUT_FILE.exists())
        self.assertTrue(SAFE_PREVIEW_OUTPUT_FILE.exists())
        self.assertTrue(PORTAL_AUDIT_OUTPUT_FILE.exists())

        audit = json.loads(AUDIT_433_OUTPUT_FILE.read_text(encoding="utf-8"))
        preview = json.loads(SAFE_PREVIEW_OUTPUT_FILE.read_text(encoding="utf-8"))

        self.assertEqual(audit["total_audited"], 433)
        self.assertFalse(audit["database_modified"])
        self.assertFalse(preview["database_modified"])
        self.assertTrue(preview["dry_run"])

        # All 8 categories partition all 433 raw records cleanly
        self.assertEqual(sum(audit["category_counts"].values()), 433)
        # Safe preview contains zero manual-review, expired, duplicate, or invalid items
        preview_cats = {x["category"] for x in preview["verified_new_jobs_ready_for_import"]}
        self.assertTrue(preview_cats.issubset({"FRESHER", "INTERNSHIP", "GRADUATE_TRAINEE", "EXPERIENCED"}))

    def test_verified_importer_rejects_unverified_and_preserves_existing(self) -> None:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

        with Session() as db:
            db.add(Company(id=1, name="Acme Soft", website="https://acmesoft.com", career_url="https://acmesoft.com/careers"))
            db.add(Job(record_id="CR-00056", company_id=1, job_title="Existing Role", normalized_title="existing role"))
            db.commit()

            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp) / "preview.json"
                p.write_text(
                    json.dumps({
                        "verified_new_jobs_ready_for_import": [
                            {
                                "company_id": 1,
                                "company": "Acme Soft",
                                "job_title": "Python Fresher",
                                "category": "FRESHER",
                                "employer_verified": True,
                                "application_link_status": "VALID_ACTIVE",
                                "original_job_url": "https://acmesoft.com/careers/py",
                                "application_url": "https://acmesoft.com/careers/py",
                                "required_skills": ["Python"],
                            },
                            {
                                "company_id": 1,
                                "company": "Acme Soft",
                                "job_title": "Suspicious Unverified Role",
                                "category": "NEEDS_MANUAL_REVIEW",
                                "employer_verified": False,
                                "application_link_status": "UNVERIFIED",
                            },
                        ]
                    }),
                    encoding="utf-8",
                )
                rep = run_verified_coverage_import(db=db, preview_path=p, audit_jobs_path=None, dry_run=False)
                db.commit()
                self.assertEqual(len(rep["inserted"]), 1)
                self.assertEqual(rep["inserted"][0]["record_id"], "CR-00057")
                self.assertEqual(len(rep["skipped_unverified"]), 1)
                self.assertIsNotNone(db.get(Job, "CR-00056"))
                self.assertEqual(len(db.scalars(select(Job)).all()), 2)

        engine.dispose()


if __name__ == "__main__":
    unittest.main()
