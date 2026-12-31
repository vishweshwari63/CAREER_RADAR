import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.app.matching.profile import load_candidate_profile, save_candidate_profile
from backend.app.scraper.personal_sources import NaukriAdapter, IndeedAdapter, CompanyCareersAdapter


class PersonalAgentTests(unittest.TestCase):
    def test_profile_round_trip(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'profile.json'
            save_candidate_profile({'degree': 'B.E.', 'full_name': 'Test Candidate',
                'skill_details': [{'name': 'Python', 'proficiency': 'beginner'}]}, path)
            profile = load_candidate_profile(path)
            self.assertEqual(profile['full_name'], 'Test Candidate')
            self.assertEqual(profile['skill_details'][0]['proficiency'], 'beginner')

    def test_unconnected_source(self):
        result = asyncio.run(NaukriAdapter().collect())
        self.assertEqual(result['status'], 'AUTHORIZATION_REQUIRED')
        self.assertEqual(result['jobs'], [])

    def test_alert_failure_isolated(self):
        async def fail(query):
            raise RuntimeError('unavailable')
        async def succeed(query):
            return [{'title_hint': 'Developer'}]
        self.assertEqual(asyncio.run(NaukriAdapter(loader=fail, authorized_query='test').collect())['status'], 'FAILED')
        result = asyncio.run(IndeedAdapter(loader=succeed, authorized_query='test').collect())
        self.assertEqual(result['jobs'][0]['verification_status'], 'UNVERIFIED')

    def test_company_partial_failure(self):
        class Engine:
            async def collect_board(self, board, **kwargs):
                if board['id'] == 2:
                    raise RuntimeError('unavailable')
                return {'status': 'SUCCESS', 'jobs': [{'title': 'Developer'}]}
        result = asyncio.run(CompanyCareersAdapter().collect(Engine(), [{'id': 1}, {'id': 2}]))
        self.assertEqual(result['status'], 'PARTIAL')
        self.assertEqual(len(result['jobs']), 1)
