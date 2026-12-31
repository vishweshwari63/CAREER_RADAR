import unittest
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from fastapi import HTTPException

from backend.app.core.database import Base
from backend.app.models.models import Company, Job, VerificationHistory
from backend.app.models.application_preparation import ApplicationPreparation
from backend.app.matching.personal_scoring import ScoreWeights, score_job
from backend.app.services.personal_preparation import prepare
from backend.app.routers.personal_preparation import approve_preparation


@compiles(JSONB, 'sqlite')
def compile_jsonb(_type, _compiler, **_kwargs):
    return 'TEXT'


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.job = dict(title='Python Developer', skills=['Python'], eligibility='ELIGIBLE',
                        location='Chennai', experience_min_months=0, application_url='https://example.com/job/1')
        self.profile = dict(skills=['Python'], preferred_locations=['Chennai'], experience_months=0)

    def test_high_match_and_unknown_salary(self):
        result = score_job(self.job, self.profile)
        self.assertEqual(result['category'], 'High Match')
        self.assertEqual(result['total'], 95)
        self.assertIn('Salary comparison unavailable', result['notes'])

    def test_mandatory_and_risk_flags(self):
        for change in ({'eligibility': 'NOT_ELIGIBLE'}, {'expired': True}, {'duplicate': True},
                       {'description': 'Unpaid internship'}, {'description': 'Pay application fee'},
                       {'experience_min_months': 24}, {'application_url': None}):
            self.assertEqual(score_job({**self.job, **change}, self.profile)['category'], 'Excluded')

    def test_weights_and_salary(self):
        with self.assertRaises(ValueError): ScoreWeights(skills=10)
        result = score_job({**self.job, 'salary': '4 LPA'}, {**self.profile, 'expected_salary': '3 LPA'})
        self.assertEqual(result['points']['salary'], 5)


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        company = Company(name='Acme')
        self.db.add(company)
        self.db.flush()
        self.job = Job(record_id='CR-1', company_id=company.id, job_title='Python Developer',
            normalized_title='python developer', candidate_eligibility='ELIGIBLE', location='Chennai',
            experience_min_months=0, technologies=['Python'])
        self.db.add(self.job)
        self.db.add(VerificationHistory(target_type='JOB', target_id='CR-1', verification_status='VERIFIED',
            application_availability='DIRECT_APPLICATION_OPEN', resolved_application_url='https://example.com/job/1'))
        self.db.commit()
        self.profile = dict(full_name='Test Candidate', email='test@example.com', phone='123', skills=['Python'],
                            preferred_locations=['Chennai'], experience_months=0)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_pending_is_idempotent_and_cannot_be_approved(self):
        with patch('backend.app.services.personal_preparation.load_candidate_profile', return_value=self.profile):
            first = prepare(self.db, self.job)
            second = prepare(self.db, self.job)
            self.assertEqual(first.id, second.id)
            self.assertEqual(first.status, 'PREPARATION_PENDING')
            with self.assertRaises(HTTPException): approve_preparation(first.id, self.db)

    def test_approval_does_not_submit(self):
        with patch('backend.app.services.personal_preparation.load_candidate_profile', return_value=self.profile), \
             patch('backend.app.routers.personal_preparation.load_candidate_profile', return_value=self.profile), \
             patch('backend.app.services.personal_preparation.make_draft', return_value=('Draft', 'Letter', {}, [])):
            row = prepare(self.db, self.job)
            self.assertEqual(row.status, 'READY_FOR_REVIEW')
            self.assertEqual(approve_preparation(row.id, self.db)['status'], 'APPROVED')
            self.assertIsNotNone(row.approved_at)

    def test_unverified_job_not_prepared(self):
        self.job.is_expired = True
        self.db.commit()
        with patch('backend.app.services.personal_preparation.load_candidate_profile', return_value=self.profile):
            with self.assertRaises(ValueError): prepare(self.db, self.job)
