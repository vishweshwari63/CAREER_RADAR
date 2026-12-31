import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.routers.agent_settings import router
from backend.app.services.agent_settings import AgentSettings, load_settings
from backend.app.matching.personal_scoring import score_job
from backend.app.services.personal_preparation import daily_target
from backend.app.worker.personal_job_worker import interval_hours


class SettingsTests(unittest.TestCase):
    def test_settings_api_and_shared_configuration(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {
            'PERSONAL_AGENT_SETTINGS_FILE': str(Path(directory) / 'settings.json')
        }):
            app = FastAPI()
            app.include_router(router)
            client = TestClient(app)
            payload = {'daily_target': 7, 'discovery_interval_hours': 6, 'report_recipient': 'test@example.com',
                'weights': {'skills': 30, 'eligibility': 25, 'experience': 15, 'location': 15, 'role': 10, 'salary': 5}}
            self.assertEqual(client.put('/api/personal-agent/settings', json=payload).status_code, 200)
            self.assertEqual(client.get('/api/personal-agent/settings').json()['daily_target'], 7)
            self.assertEqual(daily_target(), 7)
            self.assertEqual(interval_hours(), 6)
            self.assertEqual(load_settings().report_recipient, 'test@example.com')
            self.assertEqual(client.put('/api/personal-agent/settings', json={**payload, 'daily_target': 0}).status_code, 422)
            bad = {**payload['weights'], 'skills': 1}
            self.assertEqual(client.put('/api/personal-agent/settings', json={**payload, 'weights': bad}).status_code, 422)
