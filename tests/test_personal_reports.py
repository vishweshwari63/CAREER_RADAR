import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from backend.app.core.database import Base
from backend.app.models.models import Company, Job, VerificationHistory
from backend.app.models.application_preparation import ApplicationPreparation
from backend.app.models.personal_report import PersonalReport
from backend.app.services.personal_reporting import generate_report, build_workbook

@compiles(JSONB, 'sqlite')
def compile_jsonb(_type, _compiler, **_kwargs):
    return 'TEXT'


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.temp = TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PERSONAL_REPORTS_DIR': self.temp.name})
        self.env.start()
        self.profile = patch('backend.app.services.personal_reporting.load_candidate_profile',
            return_value={'skills': ['Python'], 'preferred_locations': ['Chennai'], 'experience_months': 0})
        self.profile.start()

    def tearDown(self):
        self.profile.stop()
        self.env.stop()
        self.db.close()
        self.engine.dispose()
        self.temp.cleanup()

    def test_empty_report_and_retention(self):
        now = datetime.now(timezone.utc)
        first = generate_report(self.db, 'Morning', now)
        second = generate_report(self.db, 'Morning', now + timedelta(minutes=1))
        self.assertNotEqual(first.filename, second.filename)
        self.assertTrue((Path(self.temp.name) / first.filename).is_file())
        wb = load_workbook(Path(self.temp.name) / second.filename)
        self.assertEqual(wb.sheetnames, ['Executive Summary', 'Recommended Jobs', 'Newly Discovered Jobs',
            'Application Tracker', 'Rejected or Filtered Jobs', 'Source Health'])
        self.assertEqual(wb['Recommended Jobs'].freeze_panes, 'A2')
        wb.close()

    def test_recommendations_links_and_cutoff(self):
        now = datetime.now(timezone.utc)
        company = Company(name='=Untrusted text')
        self.db.add(company)
        self.db.flush()
        self.db.add(Job(record_id='CR-1', company_id=company.id, job_title='Python Developer',
            normalized_title='python developer', candidate_eligibility='ELIGIBLE', location='Chennai',
            experience_min_months=0, technologies=['Python'], first_discovered_at=now - timedelta(hours=1)))
        self.db.add(VerificationHistory(target_type='JOB', target_id='CR-1', verification_status='VERIFIED',
            application_availability='DIRECT_APPLICATION_OPEN', resolved_application_url='https://example.com/job/1'))
        self.db.commit()
        wb = build_workbook(self.db, now, now - timedelta(hours=2))
        rec = wb['Recommended Jobs']
        self.assertEqual(rec['C2'].data_type, 's')
        self.assertEqual(rec['O2'].hyperlink.target, 'https://example.com/job/1')
        self.assertEqual(wb['Newly Discovered Jobs'].max_row, 2)
        self.assertTrue(rec.conditional_formatting)
        wb.close()
        wb = build_workbook(self.db, now, now - timedelta(minutes=30))
        self.assertEqual(wb['Newly Discovered Jobs'].max_row, 1)
        wb.close()

    def test_missing_source_table(self):
        from sqlalchemy import text
        self.db.execute(text('DROP TABLE company_sources'))
        wb = build_workbook(self.db, datetime.now(timezone.utc), None)
        self.assertEqual(wb['Source Health']['D2'].value, 'UNAVAILABLE')
        wb.close()
