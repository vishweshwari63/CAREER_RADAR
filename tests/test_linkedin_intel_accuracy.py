from __future__ import annotations

import unittest

from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base
from backend.app.linkedin_intel.classifier import classify_linkedin_opportunity
from backend.app.linkedin_intel.collector import parse_email_notification
from backend.app.linkedin_intel.extractor import (
    clean_extracted_url,
    classify_urls,
    extract_opportunity_fields,
    parse_email_subject,
)
from backend.app.linkedin_intel.pipeline import ingest_email_notification_text, ingest_single_candidate
from backend.app.models.models import Company, LinkedInOpportunity


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "TEXT"


class LinkedInExtractionAccuracyTests(unittest.IsolatedAsyncioTestCase):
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
                    name="Trioangle Technologies",
                    city="Madurai",
                    website="https://www.trioangle.com/",
                    career_url="https://www.trioangle.com/careers",
                    verification_status="CAREER_PAGE_FOUND",
                )
            )
            db.commit()

    def tearDown(self) -> None:
        self.engine.dispose()

    def test_01_single_job_html_email(self) -> None:
        html = """
        <html><body>
          <table><tr><td>
            <a href="https://www.linkedin.com/comm/jobs/view/4496119319/?trkEmail=abc&otpToken=secret">
              Associate Software Engineer
            </a>
            <div>TalentRabbit · Chennai (Hybrid)</div>
            <div>0-1 years experience · 2026 batch B.E. CSE</div>
          </td></tr></table>
        </body></html>
        """
        items = parse_email_notification(
            subject="Associate Software Engineer at TalentRabbit",
            html_body=html,
            gmail_message_id="msg-single-1",
            received_date="2026-12-06",
        )
        self.assertEqual(len(items), 1)
        fields = extract_opportunity_fields(
            raw_text=items[0]["raw_text"],
            post_url=items[0]["post_url"],
            title_hint=items[0]["title_hint"],
            company_hint=items[0]["company_hint"],
            location_hint=items[0]["location_hint"],
            raw_subject=items[0]["raw_subject"],
        )
        self.assertEqual(fields["job_title"], "Associate Software Engineer")
        self.assertEqual(fields["company_name"], "TalentRabbit")
        self.assertIn("Chennai", fields["location"])
        self.assertEqual(fields["original_post_url"], "https://www.linkedin.com/jobs/view/4496119319/")
        self.assertEqual(fields["extraction_quality"]["score"], 6)

    def test_02_multiple_job_html_email_with_logo_and_cta_buttons(self) -> None:
        # Mirrors real LinkedIn digest emails with logo anchor + body anchor + Apply button per card
        html = """
        <html><body>
          <table class="card">
            <tr>
              <td><a href="https://www.linkedin.com/comm/jobs/view/4496115586/?trkEmail=logo_0&otpToken=tok1"><img alt="Trioangle Technologies"/></a></td>
              <td>
                <a href="https://www.linkedin.com/comm/jobs/view/4496115586/?trkEmail=body_0&otpToken=tok1">Digital Marketing Executive</a>
                <div>Trioangle Technologies · Madurai</div>
                <a href="https://www.linkedin.com/comm/jobs/view/4496115586/?trkEmail=btn_0&otpToken=tok1">Apply Now</a>
              </td>
            </tr>
          </table>
          <table class="card">
            <tr>
              <td><a href="https://www.linkedin.com/comm/jobs/view/4497534882/?trkEmail=logo_1&otpToken=tok2"><img alt="Toppan Merrill"/></a></td>
              <td>
                <a href="https://www.linkedin.com/comm/jobs/view/4497534882/?trkEmail=body_1&otpToken=tok2">Full Stack Java Developer</a>
                <div>Toppan Merrill · Chennai (Hybrid)</div>
                <a href="https://www.linkedin.com/comm/jobs/view/4497534882/?trkEmail=btn_1&otpToken=tok2">View Job</a>
              </td>
            </tr>
          </table>
          <a href="https://www.linkedin.com/comm/jobs/search-results/?keywords=java">See more jobs</a>
          <a href="https://www.linkedin.com/psettings/email">Unsubscribe</a>
        </body></html>
        """
        items = parse_email_notification(
            subject="Toppan Merrill is hiring: Full Stack Java Developer",
            html_body=html,
            gmail_message_id="msg-multi-1",
        )
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["title_hint"], "Digital Marketing Executive")
        self.assertEqual(items[0]["company_hint"], "Trioangle Technologies")
        self.assertEqual(items[0]["location_hint"], "Madurai")
        self.assertEqual(items[1]["title_hint"], "Full Stack Java Developer")
        self.assertEqual(items[1]["company_hint"], "Toppan Merrill")
        self.assertEqual(items[1]["location_hint"], "Chennai (Hybrid)")

    def test_03_plain_text_multi_job_email(self) -> None:
        plain = """
        Role: Backend Python Engineer
        Company: CloudScale Labs
        Location: Bengaluru
        Experience: 0-1 years
        Apply: https://jobs.lever.co/cloudscale/py-1?utm_source=email
        ---
        Role: HR Recruiter
        Company: PeopleFirst Corp
        Location: Pune
        Experience: 1-2 years
        Apply: https://peoplefirst.example.com/careers/hr-recruiter?trk=abc
        """
        items = parse_email_notification(
            subject="New Job Matches",
            plain_text=plain,
            gmail_message_id="msg-plain-1",
        )
        self.assertEqual(len(items), 2)
        f1 = extract_opportunity_fields(raw_text=items[0]["raw_text"], application_url_hint=items[0]["application_url_hint"])
        f2 = extract_opportunity_fields(raw_text=items[1]["raw_text"], application_url_hint=items[1]["application_url_hint"])
        self.assertEqual(f1["job_title"], "Backend Python Engineer")
        self.assertEqual(f1["company_name"], "CloudScale Labs")
        self.assertEqual(f2["job_title"], "HR Recruiter")
        self.assertEqual(f2["company_name"], "PeopleFirst Corp")

    def test_04_company_and_title_subject_separation(self) -> None:
        s1 = parse_email_subject("Trioangle Technologies Digital Marketing Executive")
        self.assertEqual(s1["company"], "Trioangle Technologies")
        self.assertEqual(s1["job_title"], "Digital Marketing Executive")

        s2 = parse_email_subject("Software Engineer – Zoho – Chennai")
        self.assertEqual(s2["job_title"], "Software Engineer")
        self.assertEqual(s2["company"], "Zoho")
        self.assertEqual(s2["location"], "Chennai")

        s3 = parse_email_subject("EdgeZen Labs is hiring a Sales Business Development Executive")
        self.assertEqual(s3["company"], "EdgeZen Labs")
        self.assertEqual(s3["job_title"], "Sales Business Development Executive")

        s4 = parse_email_subject("You may be a fit for HTC Global Services’ Java Full stack Developer role - 3 company alumni")
        self.assertEqual(s4["company"], "HTC Global Services")
        self.assertEqual(s4["job_title"], "Java Full stack Developer")

    def test_05_missing_company_name_stays_none(self) -> None:
        fields = extract_opportunity_fields(
            raw_text="Role: QA Automation Engineer\nLocation: Chennai\nExperience: 0-1 years",
        )
        self.assertIsNone(fields["company_name"])
        self.assertEqual(fields["job_title"], "QA Automation Engineer")

    def test_06_missing_job_title_never_becomes_unspecified_software_role(self) -> None:
        fields = extract_opportunity_fields(
            raw_text="Looking for talented individuals in Coimbatore.",
            raw_subject="Vishweshwari, want to continue receiving job alerts for Development Intern?",
        )
        self.assertIsNone(fields["job_title"])
        self.assertNotEqual(fields["job_title"], "Unspecified Software Role")

    def test_07_generic_apply_now_anchor_never_used_as_title(self) -> None:
        html = """
        <div class="job-card">
          <h3>Junior Frontend Developer</h3>
          <p>PixelCraft Tech · Bengaluru</p>
          <a href="https://www.linkedin.com/jobs/view/555111222/?trk=cta">Apply Now</a>
        </div>
        """
        items = parse_email_notification(subject="Job Alert", html_body=html)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title_hint"], "Junior Frontend Developer")
        self.assertNotEqual(items[0]["title_hint"].lower(), "apply now")

    def test_08_multiple_locations_extracted(self) -> None:
        fields = extract_opportunity_fields(
            raw_text="Role: Software Developer\nHiring across Chennai, Bangalore, Pune, and Remote (Hybrid option).",
        )
        self.assertIn("Chennai", fields["location"])
        self.assertIn("Bengaluru", fields["location"])
        self.assertIn("Pune", fields["location"])
        self.assertIn("Remote", fields["location"])

    def test_09_experience_extraction_variations(self) -> None:
        cases = [
            ("Freshers can apply for this opening", 0, 0),
            ("Experience: 0 years", 0, 0),
            ("0–1 years of experience in Java", 0, 1),
            ("1–2 years of experience required", 1, 2),
            ("Minimum 2+ years of backend experience", 2, None),
            ("No experience required for this trainee role", 0, 0),
            ("Open for experienced candidates only", None, None),
        ]
        for text, exp_min, exp_max in cases:
            f = extract_opportunity_fields(raw_text=f"Role: Developer\n{text}")
            self.assertIsNotNone(f["experience_requirement"], f"Missing exp requirement for: {text}")
            self.assertEqual(f["experience_min_years"], exp_min, f"Min years mismatch for: {text}")
            self.assertEqual(f["experience_max_years"], exp_max, f"Max years mismatch for: {text}")

    def test_10_graduation_year_extraction_variations(self) -> None:
        f1 = extract_opportunity_fields(raw_text="Role: Trainee\n2026 batch eligible")
        self.assertEqual(f1["extracted_graduation_years"], [2026])

        f2 = extract_opportunity_fields(raw_text="Role: Developer\n2025/2026 graduates may apply")
        self.assertEqual(f2["extracted_graduation_years"], [2025, 2026])

        f3 = extract_opportunity_fields(raw_text="Role: Analyst\nOpen to 2023–2026 batches and 2026 graduates")
        self.assertEqual(f3["extracted_graduation_years"], [2023, 2024, 2025, 2026])

        f4 = extract_opportunity_fields(raw_text="Role: Executive\nEligibility: Any graduate")
        self.assertEqual(f4["graduation_year_eligibility"], "Any graduate")

    def test_11_salary_and_stipend_extraction(self) -> None:
        cases = [
            ("Salary: 3–5 LPA", "3–5 LPA"),
            ("Package: ₹25,000 per month", "₹25,000 per month"),
            ("Compensation: 5 LPA", "5 LPA"),
            ("Competitive salary offered", "Competitive salary"),
            ("This is an unpaid internship", "unpaid internship"),
            ("Stipend of ₹15,000 per month", "₹15,000 per month"),
        ]
        for snippet, expected_part in cases:
            f = extract_opportunity_fields(raw_text=f"Role: Intern\n{snippet}")
            self.assertIsNotNone(f["salary"], f"Missing salary for: {snippet}")
            self.assertIn(expected_part.lower(), f["salary"].lower())

    def test_12_linkedin_tracking_token_removal_and_url_classification(self) -> None:
        raw = (
            "https://www.linkedin.com/comm/jobs/view/4496115586/"
            "?trkEmail=eml-123&eId=abc&otpToken=SECRET_OTP&midToken=MID&lipi=LIPI#main"
        )
        cleaned = clean_extracted_url(raw)
        self.assertEqual(cleaned, "https://www.linkedin.com/jobs/view/4496115586/")
        self.assertNotIn("otpToken", cleaned)
        self.assertNotIn("trkEmail", cleaned)

        wrapped = (
            "https://f6hhvgpg.r.ap-south-1.awstrack.me/L0/"
            "https:%2F%2Fwww.linkedin.com%2Fposts%2Facme-hiring-123%3Futm_source%3Dmail/1/010901a/sig=1"
        )
        self.assertEqual(clean_extracted_url(wrapped), "https://www.linkedin.com/posts/acme-hiring-123")

        grouped = classify_urls([
            "https://www.linkedin.com/jobs/view/123456/",
            "https://boards.greenhouse.io/acme/jobs/789",
            "https://www.zoho.com/careers/software-dev",
            "https://medium.com/some-tech-blog",
        ])
        self.assertEqual(len(grouped["linkedin_urls"]), 1)
        self.assertEqual(len(grouped["ats_urls"]), 1)
        self.assertEqual(len(grouped["official_career_urls"]), 1)
        self.assertEqual(len(grouped["other_urls"]), 1)

    async def test_13_14_15_duplicate_detection_enrichment_and_preservation(self) -> None:
        with self.Session() as db:
            # Initial incomplete record with tokenized URL, missing company/location/experience, SAVED by user
            rec1, created1 = await ingest_single_candidate(
                db,
                collection_source="GMAIL_ALERT",
                post_url="https://www.linkedin.com/comm/jobs/view/4496115586/?trkEmail=logo&otpToken=tok1",
                raw_text="Digital Marketing Executive",
                gmail_message_id="msg-orig",
            )
            self.assertTrue(created1)
            rec1.user_status = "SAVED"
            db.commit()
            orig_id = rec1.id
            orig_uid = rec1.opportunity_uid

            # Re-ingest richer card for the SAME LinkedIn job ID
            rec2, created2 = await ingest_single_candidate(
                db,
                collection_source="GMAIL_ALERT",
                post_url="https://www.linkedin.com/jobs/view/4496115586/?trk=alert",
                raw_text=(
                    "Company: Trioangle Technologies\n"
                    "Role: Digital Marketing Executive\n"
                    "Location: Madurai\n"
                    "Experience: 0-1 years\n"
                    "Apply: https://www.trioangle.com/careers/digital-marketing"
                ),
                gmail_message_id="msg-newer",
            )
            self.assertFalse(created2)
            self.assertEqual(rec2.id, orig_id)
            self.assertEqual(rec2.opportunity_uid, orig_uid)
            self.assertEqual(rec2.user_status, "SAVED")
            self.assertEqual(rec2.gmail_message_id, "msg-orig")  # Preserved original Gmail message ID
            self.assertEqual(rec2.company_name, "Trioangle Technologies")  # Enriched
            self.assertEqual(rec2.location, "Madurai")  # Enriched
            self.assertEqual(rec2.experience_requirement, "0-1 years")  # Enriched
            self.assertEqual(rec2.application_url, "https://www.trioangle.com/careers/digital-marketing")
            self.assertEqual(len(db.scalars(select(LinkedInOpportunity)).all()), 1)

    async def test_16_non_technical_job_retained_and_not_assumed_it(self) -> None:
        with self.Session() as db:
            rec, created = await ingest_single_candidate(
                db,
                collection_source="EMAIL_TEXT",
                raw_subject="Trioangle Technologies Digital Marketing Executive",
                raw_text=(
                    "Company: Trioangle Technologies\n"
                    "Role: Digital Marketing Executive\n"
                    "Location: Madurai\n"
                    "Experience: 0-1 years\n"
                    "Skills: SEO, Google Ads\n"
                ),
            )
            self.assertTrue(created)
            self.assertEqual(rec.job_title, "Digital Marketing Executive")
            self.assertEqual(rec.classification, "NOT_RELEVANT")
            self.assertEqual(len(db.scalars(select(LinkedInOpportunity)).all()), 1)

    def test_17_18_19_20_classification_rules(self) -> None:
        # 17. Internship
        intern_f = extract_opportunity_fields(
            raw_text="Role: Summer Software Intern\nInternship opening for 2026 batch Python & React students",
        )
        intern_c = classify_linkedin_opportunity(intern_f, raw_text="Summer internship program")
        self.assertEqual(intern_c["classification"], "INTERNSHIP")

        # 18. Graduate trainee + ensure lowercase "get" does NOT falsely trigger GRADUATE_TRAINEE
        get_f = extract_opportunity_fields(
            raw_text="Role: Graduate Engineer Trainee\n2026 B.E. CSE batch",
        )
        get_c = classify_linkedin_opportunity(get_f, raw_text="Graduate Engineer Trainee")
        self.assertEqual(get_c["classification"], "GRADUATE_TRAINEE")

        prose_get_f = extract_opportunity_fields(
            raw_text="Role: Senior Cloud Architect\nApply today to get started with 6+ years AWS experience.",
        )
        prose_get_c = classify_linkedin_opportunity(
            prose_get_f,
            raw_text="Apply today to get started with 6+ years AWS experience.",
        )
        self.assertEqual(prose_get_c["classification"], "EXPERIENCED")

        # 19. Experienced
        exp_f = extract_opportunity_fields(
            raw_text="Role: Java Developer\nRequires 3+ years of Spring Boot experience.",
        )
        exp_c = classify_linkedin_opportunity(exp_f, raw_text="Requires 3+ years of Spring Boot experience.")
        self.assertEqual(exp_c["classification"], "EXPERIENCED")

        # 20. Unknown experience: NEVER FRESHER and NEVER EXPERIENCED
        unk_f = extract_opportunity_fields(
            raw_text="Role: Software Engineer\nCompany: Acme Tech\nLocation: Chennai\nSkills: Python, SQL",
        )
        self.assertIsNone(unk_f["experience_requirement"])
        unk_c = classify_linkedin_opportunity(unk_f, raw_text="Software Engineer at Acme Tech in Chennai")
        self.assertNotEqual(unk_c["classification"], "FRESHER")
        self.assertNotEqual(unk_c["classification"], "EXPERIENCED")


if __name__ == "__main__":
    unittest.main()
