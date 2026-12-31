import unittest
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from backend.app.core.database import Base
from backend.app.models.models import Company, Job
from backend.app.scraper.personal_discovery import configured_portals, preview_duplicates
from backend.app.services.ats_persistence import _find_existing_job


@compiles(JSONB, 'sqlite')
def compile_jsonb(_type, _compiler, **_kwargs):
    return 'TEXT'


class DiscoveryTests(unittest.TestCase):
    def test_preview_duplicates_and_different_locations(self):
        jobs = [dict(company='Acme', job_title='Developer', location='Chennai', job_url='https://example.com/jobs/1'),
                dict(company='Acme', job_title='Developer', location='Chennai', job_url='https://other.example/jobs/2'),
                dict(company='Acme', job_title='Developer', location='Madurai', job_url='https://example.com/jobs/3')]
        results = preview_duplicates(jobs)
        self.assertEqual([r['possible_duplicate'] for r in results], [False, True, False])
        self.assertTrue(all(r['verification_status'] == 'UNVERIFIED' for r in results))

    def test_alerts_disabled_by_default(self):
        with patch.dict('os.environ', {}, clear=True):
            self.assertTrue(all(a.health() == 'AUTHORIZATION_REQUIRED' for a in configured_portals()))

    def test_persistence_distinguishes_locations(self):
        engine = create_engine('sqlite://')
        try:
            Base.metadata.create_all(engine)
            with Session(engine) as db:
                company = Company(name='Acme')
                db.add(company)
                db.flush()
                db.add(Job(record_id='CR-1', company_id=company.id, job_title='Developer',
                           normalized_title='developer', location='Chennai'))
                db.commit()
                args = dict(company_id=company.id, normalized_title='developer', candidate_urls=[], external_id=None)
                self.assertIsNotNone(_find_existing_job(db, **args, location='Chennai'))
                self.assertIsNone(_find_existing_job(db, **args, location='Madurai'))
                self.assertIsNone(_find_existing_job(db, **args, location=None))
        finally:
            engine.dispose()
