import asyncio
import os
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import create_engine, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import Base, get_db
from backend.app.main import app
from backend.app.models.models import Company, Job, JobApplication, VerificationHistory
from backend.app.services.report_delivery import deliver_report
from backend.app.matching.profile import save_candidate_profile
from backend.app.worker.personal_job_worker import Slot, execute_slot


@compiles(JSONB, 'sqlite')
def compile_jsonb(_type, _compiler, **_kwargs):
    return 'TEXT'


def write_test_resume(path):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({
        NameObject('/F1'): writer._add_object(font)})})
    stream = DecodedStreamObject()
    stream.set_data(b'BT /F1 12 Tf 50 700 Td (Test Candidate Python Developer) Tj ET')
    page[NameObject('/Contents')] = writer._add_object(stream)
    writer.write(path)


class WorkflowIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'PERSONAL_REPORTS_DIR': str(root / 'reports'),
            'PERSONAL_AGENT_SETTINGS_FILE': str(root / 'settings.json'), 'PERSONAL_JOB_ALERTS_ENABLED': 'false'})
        self.env.start()
        self.profile_patch = patch('backend.app.matching.profile.PROFILE_FILE', root / 'profile.json')
        self.profile_patch.start()
        resume = root / 'resume.pdf'
        write_test_resume(resume)
        save_candidate_profile({'full_name': 'Test Candidate', 'email': 'test@example.com', 'phone': '1234567890',
            'skills': ['Python'], 'preferred_locations': ['Chennai'], 'experience_months': 0,
            'resume_paths': [str(resume)]})
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        with self.Session() as db:
            company = Company(name='Example Company')
            db.add(company); db.flush()
            for rid, expired in [('CR-1', False), ('CR-2', True)]:
                db.add(Job(record_id=rid, company_id=company.id, job_title='Python Developer',
                    normalized_title='python developer', location='Chennai', candidate_eligibility='ELIGIBLE',
                    experience_min_months=0, technologies=['Python'], is_expired=expired))
                db.add(VerificationHistory(target_type='JOB', target_id=rid, verification_status='VERIFIED',
                    application_availability='DIRECT_APPLICATION_OPEN', resolved_application_url=f'https://example.com/{rid}'))
            db.commit()
        def dependency():
            with self.Session() as db: yield db
        app.dependency_overrides[get_db] = dependency
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.pop(get_db, None)
        self.engine.dispose(); self.profile_patch.stop(); self.env.stop(); self.temp.cleanup()

    def test_profile_to_report_and_mock_delivery(self):
        c = self.client
        self.assertEqual(c.get('/api/profile').status_code, 200)
        self.assertEqual(c.patch('/api/personal-agent/profile-details', json={'cgpa': 8.3}).status_code, 200)
        recs = c.get('/api/personal-agent/recommendations').json()['results']
        self.assertEqual([r['job_id'] for r in recs], ['CR-1'])
        score = c.post('/api/personal-agent/jobs/CR-1/score', json={}).json()
        self.assertEqual(score['category'], 'High Match')
        self.assertEqual(c.post('/api/personal-agent/jobs/CR-2/prepare', json={}).status_code, 409)
        prep = c.post('/api/personal-agent/jobs/CR-1/prepare', json={})
        self.assertEqual(prep.status_code, 200)
        draft = prep.json()
        self.assertEqual(draft['status'], 'READY_FOR_REVIEW')
        self.assertIn('Test Candidate', draft['resume_draft'])
        self.assertEqual(c.patch(f"/api/personal-agent/preparations/{draft['id']}", json={'cover_letter': 'Edited letter'}).status_code, 200)
        approved = c.post(f"/api/personal-agent/preparations/{draft['id']}/approve")
        self.assertEqual(approved.json()['status'], 'APPROVED')
        report = c.post('/api/personal-agent/reports', json={'period': 'Morning'}).json()
        file = c.get(report['download_url'])
        self.assertEqual(file.status_code, 200)
        wb = load_workbook(BytesIO(file.content), read_only=True)
        self.assertEqual(wb['Recommended Jobs']['B2'].value, 'Python Developer')
        self.assertEqual(wb['Application Tracker']['H2'].value, 'APPROVED')
        wb.close()
        sender = AsyncMock(return_value={'id': 'mock-message'})
        async def fake_delivery(db, report_id, recipient=None):
            return await deliver_report(db, report_id, recipient, sender)
        with patch('backend.app.routers.report_delivery.deliver_report', fake_delivery):
            for _ in range(2):
                result = c.post(f"/api/personal-agent/reports/{report['id']}/deliver", json={'recipient': 'test@example.com'})
                self.assertEqual(result.json()['status'], 'SENT')
        self.assertEqual(sender.await_count, 1)
        self.assertEqual(c.get('/api/personal-agent/deliveries').json()['results'][0]['status'], 'SENT')
        self.assertEqual(c.get('/api/personal-agent/worker/health').json()['state'], 'NEVER_STARTED')
        with self.Session() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(JobApplication)), 0)

    def test_worker_execution_is_idempotent(self):
        calls = []
        async def handler(db, task):
            calls.append(task)
            return {'count': 1}
        with self.Session() as db:
            slot = Slot('integration:1', 'discovery')
            self.assertEqual(asyncio.run(execute_slot(db, slot, handler)), 'SUCCESS')
            self.assertEqual(asyncio.run(execute_slot(db, slot, handler)), 'SUCCESS')
        self.assertEqual(calls, ['discovery'])

    def test_worker_prepare_and_report_with_mock_gmail(self):
        from backend.app.worker.personal_job_worker import run_task
        sender = AsyncMock(return_value={'id': 'mock-worker-message'})
        async def fake_delivery(db, report_id, recipient=None):
            return await deliver_report(db, report_id, recipient, sender)
        with patch('backend.app.worker.personal_job_worker.SessionLocal', self.Session), \
             patch('backend.app.worker.personal_job_worker.deliver_report', fake_delivery):
            with self.Session() as db:
                prepared = asyncio.run(run_task(db, 'prepare'))
                self.assertEqual(prepared['prepared'], 1)
                morning = asyncio.run(run_task(db, 'Morning'))
                repeat = asyncio.run(run_task(db, 'Morning'))
                evening = asyncio.run(run_task(db, 'Evening'))
                self.assertEqual(morning['report_id'], repeat['report_id'])
                self.assertNotEqual(morning['report_id'], evening['report_id'])
                self.assertEqual(morning['delivery_status'], 'SENT')
                self.assertEqual(evening['delivery_status'], 'SENT')
                self.assertEqual(db.scalar(select(func.count()).select_from(JobApplication)), 0)
        self.assertEqual(sender.await_count, 2)
