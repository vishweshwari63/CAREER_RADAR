from datetime import datetime, timezone, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from openpyxl import load_workbook

from backend.app.core.database import Base
from backend.app.models.models import Company, Job, JobApplication, VerificationHistory
from backend.app.models.application_preparation import ApplicationPreparation
from backend.app.models.personal_report import PersonalReport
from backend.app.services.personal_reporting import generate_report
from backend.app.worker.prepare_daily import prepare_daily


@compiles(JSONB, 'sqlite')
def compile_jsonb(_type, _compiler, **_kwargs):
    return 'TEXT'


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PERSONAL_REPORTS_DIR': self.temp.name,
            'PERSONAL_AGENT_SETTINGS_FILE': str(Path(self.temp.name) / 'settings.json'),
            'PERSONAL_DAILY_PREPARATION_TARGET': '10'})
        self.env.start()
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)

    def tearDown(self):
        self.db.close(); self.engine.dispose(); self.env.stop(); self.temp.cleanup()

    def test_morning_and_evening_empty_reports(self):
        morning = datetime(2026, 12, 29, 2, 30, tzinfo=timezone.utc)
        evening = morning + timedelta(hours=11)
        for period, stamp in [('Morning', morning), ('Evening', evening)]:
            row = generate_report(self.db, period, stamp)
            self.assertIn(period, row.filename)
            wb = load_workbook(Path(self.temp.name) / row.filename, read_only=True)
            self.assertEqual(len(wb.sheetnames), 6)
            self.assertEqual(wb['Recommended Jobs'].max_row, 1)
            wb.close()
        self.assertEqual(self.db.scalar(select(func.count()).select_from(PersonalReport)), 2)

    def test_more_than_target_prepares_ten_without_submitting(self):
        company = Company(name='Example')
        self.db.add(company); self.db.flush()
        for i in range(12):
            job_id = f'CR-{i:05}'
            self.db.add(Job(record_id=job_id, company_id=company.id, job_title='Python Developer',
                normalized_title='python developer', location='Chennai', candidate_eligibility='ELIGIBLE',
                experience_min_months=0, technologies=['Python']))
            self.db.add(VerificationHistory(target_type='JOB', target_id=job_id, verification_status='VERIFIED',
                application_availability='DIRECT_APPLICATION_OPEN', resolved_application_url=f'https://example.com/jobs/{i}'))
        self.db.commit()
        profile = {'full_name': 'Test Candidate', 'email': 'test@example.com', 'phone': '123',
            'skills': ['Python'], 'preferred_locations': ['Chennai'], 'experience_months': 0}
        with patch('backend.app.worker.prepare_daily.load_candidate_profile', return_value=profile), \
             patch('backend.app.services.personal_preparation.load_candidate_profile', return_value=profile), \
             patch('backend.app.services.personal_preparation.make_draft', return_value=('Draft', 'Letter', {}, [])):
            self.assertEqual(prepare_daily(self.db)['prepared'], 10)
            self.assertEqual(prepare_daily(self.db)['prepared'], 0)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(ApplicationPreparation)), 10)
        self.assertEqual(self.db.scalar(select(func.count()).select_from(JobApplication)), 0)
