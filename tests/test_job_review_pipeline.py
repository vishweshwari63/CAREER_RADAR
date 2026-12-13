import unittest

from backend.app.discovery.job_review_pipeline import (
    _location_priority_rank,
    classify_review_category,
    evaluate_application_response,
    match_against_db,
)
from backend.app.models.models import Company, Job, JobSource


class ApplicationLinkValidationTests(unittest.TestCase):
    def test_detects_expired_listing_even_on_http_200(self):
        res = evaluate_application_response(
            "https://example.com/careers/dev",
            200,
            "https://example.com/careers/dev",
            "<html><body><h1>Software Engineer</h1><p>This job is no longer available and the position has been filled.</p></body></html>",
            "Software Engineer",
        )
        self.assertEqual(res["status"], "EXPIRED_OR_CLOSED")
        self.assertFalse(res["active"])

    def test_detects_unrelated_redirect_and_root_homepage(self):
        res_domain = evaluate_application_response(
            "https://example.com/careers/dev",
            200,
            "https://unrelated-site.org/hello",
            "<html><body><p>Welcome to unrelated site with lots of text about something else entirely.</p></body></html>",
            "Software Engineer",
        )
        self.assertEqual(res_domain["status"], "UNRELATED_REDIRECT")
        self.assertFalse(res_domain["active"])

        res_root = evaluate_application_response(
            "https://example.com/careers/dev",
            200,
            "https://example.com/",
            "<html><body><p>Welcome to Example Corp homepage.</p></body></html>",
            "Software Engineer",
        )
        self.assertEqual(res_root["status"], "UNRELATED_REDIRECT")
        self.assertFalse(res_root["active"])

    def test_accepts_active_job_or_ats_application_page(self):
        res = evaluate_application_response(
            "https://example.com/careers/dotnet-developer-fresher",
            200,
            "https://boards.greenhouse.io/example/jobs/123",
            "<html><body><h1>.NET Developer (Fresher)</h1><p>Responsibilities: Build APIs. Submit application below.</p><form><input name='email'/></form></body></html>",
            ".NET Developer (Fresher)",
        )
        self.assertEqual(res["status"], "VALID_ACTIVE")
        self.assertTrue(res["active"])


class JobReviewClassificationTests(unittest.TestCase):
    def test_classifies_fresher_intern_get_experienced_and_generic(self):
        active_link = {"status": "VALID_ACTIVE", "active": True, "reason": "OK"}

        cat_fresher, _ = classify_review_category(
            {"job_title": ".NET Developer (Fresher)", "company": "Acme Tech", "opportunity_type": "EMPLOYMENT"},
            {"eligibility": "FRESHER", "experience_min_years": 0, "experience_max_years": 1},
            active_link,
            None,
        )
        self.assertEqual(cat_fresher, "FRESHER_ELIGIBLE")

        cat_get, _ = classify_review_category(
            {"job_title": "Graduate Engineer Trainee", "company": "Acme Tech", "opportunity_type": "EMPLOYMENT"},
            {"eligibility": "UNKNOWN", "experience_min_years": 0, "experience_max_years": 1},
            active_link,
            None,
        )
        self.assertEqual(cat_get, "GRADUATE_ENGINEERING_TRAINEE")

        cat_intern, _ = classify_review_category(
            {"job_title": "Full Stack Intern", "company": "Acme Tech", "opportunity_type": "INTERNSHIP"},
            {"eligibility": "FRESHER", "experience_min_years": 0, "experience_max_years": 0},
            active_link,
            None,
        )
        self.assertEqual(cat_intern, "INTERNSHIP")

        cat_exp, _ = classify_review_category(
            {"job_title": "Java Engineer", "company": "Acme Tech", "opportunity_type": "EMPLOYMENT"},
            {"eligibility": "EXPERIENCED", "experience_min_years": 4, "experience_max_years": 7},
            active_link,
            None,
        )
        self.assertEqual(cat_exp, "EXPERIENCED")

        cat_generic, _ = classify_review_category(
            {"job_title": "Open Positions", "company": "Acme Tech", "opportunity_type": "UNKNOWN"},
            {"eligibility": "UNKNOWN"},
            active_link,
            None,
        )
        self.assertEqual(cat_generic, "REVIEW_REQUIRED")

    def test_db_dedup_matches_apply_suffix_and_company_title(self):
        comp = Company(id=2, name="Syncfusion Software Private Limited")
        job = Job(record_id="CR-00005", company_id=2, job_title=".NET Developer (Fresher)", normalized_title=".net developer (fresher)")
        db_index = {
            "comp_by_id": {2: comp},
            "comp_by_norm_name": {"syncfusion software private limited": comp},
            "job_by_id": {"CR-00005": job},
            "sources_by_job": {"CR-00005": [JobSource(job_id="CR-00005", source_url="https://www.syncfusion.com/careers/dotnet-developer-fresher/", canonical_url="https://www.syncfusion.com/careers/dotnet-developer-fresher")]},
            "by_canonical_url": {"https://www.syncfusion.com/careers/dotnet-developer-fresher": job},
            "by_company_norm_title": {(2, ".net developer (fresher)"): [job]},
        }
        matched, reason = match_against_db(
            {
                "record_id": "CR-hash123",
                "company_id": 2,
                "company": "Syncfusion Software Private Limited",
                "job_title": ".NET Developer (Fresher)",
                "normalized_title": ".net developer (fresher)",
                "canonical_url": "https://www.syncfusion.com/careers/dotnet-developer-fresher/apply",
            },
            db_index,
        )
        self.assertIs(matched, job)
        self.assertEqual(reason, "canonical_base_url")

    def test_priority_location_ranking(self):
        self.assertLess(_location_priority_rank("Chennai", "Siruseri, Chennai")[0], _location_priority_rank("Bangalore", "Bangalore")[0])
        self.assertLess(_location_priority_rank("Bangalore", "Bengaluru")[0], _location_priority_rank("Coimbatore", "Coimbatore")[0])
        self.assertLess(_location_priority_rank("Coimbatore", "Coimbatore")[0], _location_priority_rank("Madurai", "Madurai")[0])


if __name__ == "__main__":
    unittest.main()
