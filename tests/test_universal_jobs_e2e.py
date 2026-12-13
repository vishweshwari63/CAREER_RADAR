from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base, SessionLocal, get_db
from backend.app.main import app
from backend.app.matching.job_classifier import (
    INDUSTRY_GROUPS,
    classify_job_universal,
    extract_experience_details,
    extract_salary,
)
from backend.app.matching.profile import save_candidate_profile
from backend.app.models.models import Company, Job, JobSkill, JobSource
from import_universal_jobs import run_universal_import


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "TEXT"


class UniversalClassificationUnitTests(unittest.TestCase):
    def test_20_industry_groups_supported_and_unknown_never_defaults_to_it(self) -> None:
        self.assertGreaterEqual(len(INDUSTRY_GROUPS), 20)

        unknown_job = classify_job_universal(
            {
                "job_title": "Associate",
                "description": "Join our growing team in Chennai.",
                "opportunity_type": "EMPLOYMENT",
            },
            company_industry="IT Services & Software",
        )
        self.assertEqual(unknown_job["industry"], "Unknown")
        self.assertNotIn("IT and Software", unknown_job["industries"])

    def test_it_company_non_it_roles_not_classified_as_it(self) -> None:
        hr_role = classify_job_universal(
            {
                "job_title": "HR Assistant",
                "description": "Manage onboarding, recruitment coordination, and employee relations.",
                "opportunity_type": "EMPLOYMENT",
            },
            company_industry="IT Services & Software",
        )
        self.assertEqual(hr_role["industry"], "HR and Recruitment")
        self.assertNotIn("IT and Software", hr_role["industries"])

        acc_role = classify_job_universal(
            {
                "job_title": "Account Assistant",
                "description": "Handle accounts payable, GST reconciliation, and general ledger.",
                "opportunity_type": "EMPLOYMENT",
            },
            company_industry="IT Services & Software",
        )
        self.assertEqual(acc_role["industry"], "Finance and Accounting")
        self.assertNotIn("IT and Software", acc_role["industries"])

        sales_intern = classify_job_universal(
            {
                "job_title": "Business Development Intern",
                "description": "Support B2B sales lead generation and client outreach.",
                "opportunity_type": "INTERNSHIP",
            },
            company_industry="IT Services & Software",
        )
        self.assertIn("Sales and Marketing", sales_intern["industries"])
        self.assertIn("Internships and Apprenticeships", sales_intern["industries"])

    def test_experience_normalization_months_ranges_and_unspecified(self) -> None:
        fresher = extract_experience_details("Experience: Fresher (0-1 Year)", "Software Developer (Fresher)")
        self.assertEqual(fresher["experience_min_months"], 0)
        self.assertEqual(fresher["experience_max_months"], 12)
        self.assertEqual(fresher["experience_level"], "FRESHER")
        self.assertIsNotNone(fresher["original_experience_text"])

        zero_two = extract_experience_details("0-2 years of experience in networking", "Junior NOC Engineer")
        self.assertEqual(zero_two["experience_min_months"], 0)
        self.assertEqual(zero_two["experience_max_months"], 24)
        self.assertEqual(zero_two["experience_level"], "ENTRY_LEVEL")

        mid = extract_experience_details("Required 3-5 years of experience in Java", "Java Developer")
        self.assertEqual(mid["experience_min_months"], 36)
        self.assertEqual(mid["experience_max_months"], 60)
        self.assertEqual(mid["experience_level"], "MID_LEVEL")

        senior_plus = extract_experience_details("Minimum 8+ years of architecture experience", "Principal Architect")
        self.assertEqual(senior_plus["experience_min_months"], 96)
        self.assertIsNone(senior_plus["experience_max_months"])
        self.assertEqual(senior_plus["experience_level"], "LEAD_PRINCIPAL")

        # Company history ("25 years of excellence") must NOT pollute unspecified experience
        unspec = extract_experience_details(
            "Celebrating 25 years of engineering excellence. Build next-gen systems.",
            "Solution Architect",
        )
        self.assertIsNone(unspec["experience_min_months"])
        self.assertIsNone(unspec["experience_max_months"])
        self.assertEqual(unspec["experience_level"], "NOT_SPECIFIED")

    def test_salary_extracted_only_when_disclosed(self) -> None:
        disclosed = extract_salary("Compensation: ₹4.5 - 6 LPA based on performance.")
        self.assertIsNotNone(disclosed["salary_text"])
        self.assertEqual(disclosed["salary_currency"], "INR")

        undisclosed = extract_salary("Competitive salary and great benefits.")
        self.assertIsNone(undisclosed["salary_text"])


class UniversalJobsApiAndImportE2ETests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, autoflush=False, autocommit=False)

        with self.Session() as db:
            c1 = Company(id=1, name="Syncfusion Software", city="Chennai", website="https://www.syncfusion.com")
            c2 = Company(id=2, name="Apex Manufacturing", city="Coimbatore", website="https://www.apexmfg.in")
            c3 = Company(id=3, name="CarePlus Health", city="Bengaluru", website="https://www.careplushealth.in")
            c4 = Company(id=4, name="Civic Public Works", city="Madurai", website="https://www.civicworks.gov.in")
            db.add_all([c1, c2, c3, c4])

            now = datetime.now(timezone.utc)
            jobs = [
                Job(
                    record_id="CR-00001",
                    company_id=1,
                    job_title=".NET Developer (Fresher)",
                    normalized_title="net developer fresher",
                    description="Fresher 0-1 Year B.E. / B.Tech. C# .NET SQL",
                    opportunity_type="EMPLOYMENT",
                    employment_type="FULL_TIME",
                    eligibility_status="FRESHER_ELIGIBLE",
                    candidate_eligibility="ELIGIBLE",
                    publication_status="VERIFIED_ACTIVE",
                    review_status="APPROVED",
                    location="Chennai",
                    area="OMR corridor",
                    experience_min_months=0,
                    experience_max_months=12,
                    experience_level="FRESHER",
                    original_experience_text="0-1 Year",
                    industry="IT and Software",
                    industries=["IT and Software"],
                    job_function="Software Engineering",
                    required_qualifications=["BE", "B.Tech"],
                    graduation_years=["2026 graduates"],
                    salary_text="₹4.5 LPA",
                    technologies=["C#", ".NET", "SQL"],
                    first_discovered_at=now,
                ),
                Job(
                    record_id="CR-00002",
                    company_id=2,
                    job_title="Graduate Engineer Trainee - Mechanical",
                    normalized_title="graduate engineer trainee mechanical",
                    description="Graduate Engineer Trainee 0-1 years AutoCAD SolidWorks",
                    opportunity_type="GRADUATE_TRAINEE",
                    employment_type="TRAINEE",
                    eligibility_status="FRESHER_ELIGIBLE",
                    candidate_eligibility="POTENTIALLY_ELIGIBLE",
                    publication_status="VERIFIED_ACTIVE",
                    review_status="APPROVED",
                    location="Coimbatore",
                    area="Peelamedu",
                    experience_min_months=0,
                    experience_max_months=12,
                    experience_level="FRESHER",
                    original_experience_text="0-1 years",
                    industry="Engineering",
                    industries=["Engineering", "Manufacturing"],
                    job_function="Engineering",
                    required_qualifications=["BE"],
                    graduation_years=["2026 graduates"],
                    technologies=["AutoCAD", "SolidWorks"],
                    first_discovered_at=now,
                ),
                Job(
                    record_id="CR-00003",
                    company_id=1,
                    job_title="Senior Cloud Architect",
                    normalized_title="senior cloud architect",
                    description="8+ years experience in AWS Kubernetes microservices",
                    opportunity_type="EMPLOYMENT",
                    employment_type="FULL_TIME",
                    eligibility_status="NOT_FRESHER_ELIGIBLE",
                    candidate_eligibility="NOT_ELIGIBLE",
                    publication_status="VERIFIED_ACTIVE",
                    review_status="APPROVED",
                    location="Chennai",
                    experience_min_months=96,
                    experience_max_months=None,
                    experience_level="LEAD_PRINCIPAL",
                    original_experience_text="8+ years",
                    industry="IT and Software",
                    industries=["IT and Software"],
                    job_function="Cloud, DevOps & Systems",
                    technologies=["AWS", "Kubernetes"],
                    first_discovered_at=now,
                ),
                Job(
                    record_id="CR-00004",
                    company_id=3,
                    job_title="Clinical Research Associate",
                    normalized_title="clinical research associate",
                    description="3-5 years clinical trials and pharmacovigilance experience. B.Pharm or M.Pharm.",
                    opportunity_type="EMPLOYMENT",
                    employment_type="FULL_TIME",
                    eligibility_status="NOT_FRESHER_ELIGIBLE",
                    candidate_eligibility="NOT_ELIGIBLE",
                    publication_status="VERIFIED_ACTIVE",
                    review_status="APPROVED",
                    location="Bengaluru",
                    experience_min_months=36,
                    experience_max_months=60,
                    experience_level="MID_LEVEL",
                    original_experience_text="3-5 years",
                    industry="Healthcare",
                    industries=["Healthcare"],
                    job_function="Healthcare & Clinical",
                    required_qualifications=["B.Pharm", "M.Pharm"],
                    technologies=["Clinical Research"],
                    first_discovered_at=now,
                ),
                Job(
                    record_id="CR-00005",
                    company_id=4,
                    job_title="Government Accounts Officer",
                    normalized_title="government accounts officer",
                    description="Public sector accounting & GST auditing role. B.Com / CA.",
                    opportunity_type="EMPLOYMENT",
                    employment_type="FULL_TIME",
                    eligibility_status="UNKNOWN",
                    candidate_eligibility="NOT_ELIGIBLE",
                    publication_status="VERIFIED_ACTIVE",
                    review_status="APPROVED",
                    location="Madurai",
                    experience_min_months=None,
                    experience_max_months=None,
                    experience_level="NOT_SPECIFIED",
                    original_experience_text=None,
                    industry="Finance and Accounting",
                    industries=["Finance and Accounting", "Government and Public Sector"],
                    job_function="Finance & Accounting",
                    required_qualifications=["B.Com", "CA"],
                    technologies=["GST", "Auditing"],
                    first_discovered_at=now,
                ),
                Job(
                    record_id="CR-00006",
                    company_id=1,
                    job_title="Python Backend Intern (Expired)",
                    normalized_title="python backend intern expired",
                    description="Internship 0-6 months Python FastAPI",
                    opportunity_type="INTERNSHIP",
                    employment_type="INTERNSHIP",
                    eligibility_status="INTERNSHIP",
                    candidate_eligibility="ELIGIBLE",
                    publication_status="EXPIRED",
                    review_status="EXPIRED",
                    is_expired=True,
                    location="Chennai",
                    experience_min_months=0,
                    experience_max_months=6,
                    experience_level="INTERNSHIP",
                    original_experience_text="0-6 months",
                    industry="IT and Software",
                    industries=["IT and Software", "Internships and Apprenticeships"],
                    first_discovered_at=now,
                ),
                Job(
                    record_id="CR-00007",
                    company_id=1,
                    job_title=".NET Developer (Fresher) Duplicate",
                    normalized_title="net developer fresher",
                    description="Duplicate copy",
                    opportunity_type="EMPLOYMENT",
                    employment_type="FULL_TIME",
                    is_duplicate=True,
                    duplicate_of="CR-00001",
                    publication_status="VERIFIED_ACTIVE",
                    first_discovered_at=now,
                ),
            ]
            db.add_all(jobs)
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

    def test_fresher_first_feed_all_jobs_expired_duplicates_and_combined_filters(self) -> None:
        client = self._client()

        # 1. Default Fresher-First feed prioritizes Fresher/GET first and excludes expired & duplicates
        ff_res = client.get("/api/jobs", params={"feed_mode": "fresher_first"}).json()
        ff_ids = [j["record_id"] for j in ff_res["results"]]
        self.assertEqual(ff_res["total"], 5)
        self.assertNotIn("CR-00006", ff_ids)  # Expired not presented as active
        self.assertNotIn("CR-00007", ff_ids)  # Duplicate not repeatedly displayed
        self.assertIn(ff_ids[0], {"CR-00001", "CR-00002"})  # Fresher / GET at top

        # 2. All Jobs returns experienced & non-IT roles too (never hidden)
        all_res = client.get("/api/jobs", params={"feed_mode": "all"}).json()
        all_ids = {j["record_id"] for j in all_res["results"]}
        self.assertEqual(all_ids, {"CR-00001", "CR-00002", "CR-00003", "CR-00004", "CR-00005"})

        # 3. Experienced roles remain searchable
        exp_search = client.get("/api/jobs", params={"search": "Architect", "experience_level": "8_PLUS_YEARS"}).json()
        self.assertEqual([j["record_id"] for j in exp_search["results"]], ["CR-00003"])

        # 4. Unknown experience is NOT returned under FRESHER filter
        fresher_only = client.get("/api/jobs", params={"experience_level": "FRESHER"}).json()
        self.assertNotIn("CR-00005", [j["record_id"] for j in fresher_only["results"]])

        # 5. Category views & combinable filters (Industry + Experience + Location + Degree + Employment Type)
        hc_res = client.get("/api/jobs", params={
            "category_view": "healthcare",
            "experience_level": "3_5_YEARS",
            "city": "Bengaluru",
            "degree": "B.Pharm",
            "employment_type": "FULL_TIME",
        }).json()
        self.assertEqual([j["record_id"] for j in hc_res["results"]], ["CR-00004"])

        gov_res = client.get("/api/jobs", params={"category_view": "government"}).json()
        self.assertEqual([j["record_id"] for j in gov_res["results"]], ["CR-00005"])

        non_it_res = client.get("/api/jobs", params={"category_view": "non_it"}).json()
        self.assertEqual({j["record_id"] for j in non_it_res["results"]}, {"CR-00002", "CR-00004", "CR-00005"})

        # 6. Salary filter & graduation year filter
        sal_res = client.get("/api/jobs", params={"has_salary": "true", "graduation_year": "2026"}).json()
        self.assertEqual([j["record_id"] for j in sal_res["results"]], ["CR-00001"])

        # 7. Expired jobs accessible only when explicitly requested
        exp_pub = client.get("/api/jobs", params={"publication_status": "EXPIRED"}).json()
        self.assertEqual([j["record_id"] for j in exp_pub["results"]], ["CR-00006"])

        # 8. Sources transparency endpoint
        src_res = client.get("/api/sources").json()
        self.assertIn("transparency", src_res)
        self.assertIn("unsupported_or_unpopulated_industries", src_res["transparency"])

        # 9. Configurable candidate profile updates eligibility independently of job storage
        with tempfile.TemporaryDirectory() as tmp:
            tmp_profile = Path(tmp) / "candidate_profile.json"
            with patch("backend.app.matching.profile.PROFILE_FILE", tmp_profile):
                upd = client.put("/api/profile", json={
                    "graduation_year": 2026,
                    "degree": "B.Pharm",
                    "branch": "Pharmacy",
                    "experience_years": 4,
                    "skills": ["Clinical Research"],
                    "preferred_locations": ["Bengaluru"],
                })
                self.assertEqual(upd.status_code, 200)
                self.assertGreaterEqual(upd.json()["recomputed_jobs"], 5)

                hc_after = client.get("/api/jobs/CR-00004").json()
                self.assertEqual(hc_after["candidate_eligibility"], "ELIGIBLE")
                # Existing stored job count unchanged regardless of eligibility
                all_after = client.get("/api/jobs", params={"feed_mode": "all"}).json()
                self.assertEqual(all_after["total"], 5)

    def test_universal_importer_stores_experienced_and_non_it_without_dropping(self) -> None:
        with self.Session() as db, tempfile.TemporaryDirectory() as tmp:
            audit_path = Path(tmp) / "audit.json"
            review_path = Path(tmp) / "review.json"
            audit_path.write_text(json.dumps([
                {
                    "company_id": 2,
                    "company": "Apex Manufacturing",
                    "source_url": "https://www.apexmfg.in/careers/production-supervisor",
                    "application_url": "https://www.apexmfg.in/careers/production-supervisor",
                    "job_title": "Production Supervisor",
                    "source_type": "HTML",
                    "extraction_status": "success",
                    "description": "Minimum 4-6 years experience in CNC shop floor manufacturing and Lean Six Sigma.",
                    "is_expired": False,
                },
                {
                    "company_id": 3,
                    "company": "CarePlus Health",
                    "source_url": "https://www.careplushealth.in/careers/staff-nurse",
                    "application_url": "https://www.careplushealth.in/careers/staff-nurse",
                    "job_title": "Staff Nurse",
                    "source_type": "HTML",
                    "extraction_status": "success",
                    "description": "Hospital patient care role. 1-3 years clinical nursing experience required.",
                    "is_expired": False,
                },
            ]), encoding="utf-8")
            review_path.write_text(json.dumps({"jobs": []}), encoding="utf-8")

            rep = run_universal_import(
                db=db,
                audit_jobs_path=audit_path,
                review_report_path=review_path,
                dry_run=False,
            )
            db.commit()
            self.assertEqual(len(rep["inserted"]), 2)
            industries = {r["industry"] for r in rep["inserted"]}
            self.assertIn("Manufacturing", industries)
            self.assertIn("Healthcare", industries)
            # Stored even though 2026 B.E. CSE candidate is NOT_ELIGIBLE!
            self.assertTrue(all(r["candidate_eligibility"] == "NOT_ELIGIBLE" for r in rep["inserted"]))


class LivePostgresUniversalSmokeTests(unittest.TestCase):
    """Verify real ingested PostgreSQL records across IT, non-IT, and all experience levels."""

    def test_live_postgres_has_real_it_non_it_and_multi_experience_jobs(self) -> None:
        with SessionLocal() as db:
            jobs = db.scalars(select(Job).where(Job.is_duplicate.is_(False))).all()
            self.assertGreaterEqual(len(jobs), 200)

            exp_levels = {j.experience_level for j in jobs}
            self.assertTrue({"FRESHER", "ENTRY_LEVEL", "INTERNSHIP", "JUNIOR_MID", "MID_LEVEL", "SENIOR", "LEAD_PRINCIPAL", "NOT_SPECIFIED"}.issubset(exp_levels))

            industries = {j.industry for j in jobs}
            self.assertIn("IT and Software", industries)
            self.assertIn("Sales and Marketing", industries)
            self.assertIn("Finance and Accounting", industries)
            self.assertIn("HR and Recruitment", industries)
            self.assertIn("Electronics and Embedded Systems", industries)
            self.assertIn("Healthcare", industries)
            self.assertIn("Business and Operations", industries)

        client = TestClient(app)
        ff = client.get("/api/jobs", params={"feed_mode": "fresher_first", "limit": 20}).json()
        self.assertGreater(ff["total"], 0)
        self.assertTrue(all(not j["is_expired"] for j in ff["results"]))

        all_res = client.get("/api/jobs", params={"feed_mode": "all", "limit": 20}).json()
        self.assertGreaterEqual(all_res["total"], 200)

        non_it = client.get("/api/jobs", params={"category_view": "non_it", "limit": 20}).json()
        self.assertGreater(non_it["total"], 50)
        self.assertTrue(all(j["industry"] != "IT and Software" for j in non_it["results"]))


if __name__ == "__main__":
    unittest.main()
