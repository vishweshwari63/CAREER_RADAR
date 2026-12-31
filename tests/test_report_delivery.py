import asyncio
import base64
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from backend.app.core.database import Base
from backend.app.models.report_delivery import ReportDelivery
from backend.app.services.personal_reporting import generate_report
from backend.app.services.report_delivery import deliver_report, build_message, retry_due_reports

@compiles(JSONB, 'sqlite')
def compile_jsonb(_type, _compiler, **_kwargs):
    return 'TEXT'


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.env = patch.dict('os.environ', {'PERSONAL_REPORTS_DIR': self.temp.name})
        self.env.start()
        self.profile = patch('backend.app.services.personal_reporting.load_candidate_profile', return_value={})
        self.profile.start()
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.report = generate_report(self.db, 'Morning')

    def tearDown(self):
        self.db.close()
        self.engine.dispose()
        self.profile.stop()
        self.env.stop()
        self.temp.cleanup()

    def test_attachment_and_duplicate_prevention(self):
        raw = build_message(self.report, 'test@example.com')
        message = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw))
        attachment = next(message.iter_attachments())
        self.assertEqual(attachment.get_filename(), self.report.filename)
        self.assertTrue(attachment.get_payload(decode=True).startswith(b'PK'))
        sender = AsyncMock(return_value={'id': 'test-id'})
        first = asyncio.run(deliver_report(self.db, self.report.id, 'test@example.com', sender))
        second_report = generate_report(self.db, 'Morning')
        second = asyncio.run(deliver_report(self.db, second_report.id, 'test@example.com', sender))
        self.assertEqual(first.status, 'SENT')
        self.assertEqual(first.id, second.id)
        self.assertEqual(sender.await_count, 1)

    def test_rate_limit_retry(self):
        response = httpx.Response(429, request=httpx.Request('POST', 'https://example.com'))
        sender = AsyncMock(side_effect=[httpx.HTTPStatusError('rate limited', request=response.request, response=response), {'id': 'retry-id'}])
        row = asyncio.run(deliver_report(self.db, self.report.id, 'test@example.com', sender))
        self.assertEqual(row.status, 'RETRY_PENDING')
        row.next_retry_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        self.db.commit()
        result = asyncio.run(retry_due_reports(self.db, sender))
        self.assertEqual(result[0]['status'], 'SENT')
        self.assertEqual(sender.await_count, 2)

    def test_authorization_and_uncertain_outcome(self):
        sender = AsyncMock(side_effect=PermissionError())
        row = asyncio.run(deliver_report(self.db, self.report.id, 'test@example.com', sender))
        self.assertEqual(row.status, 'NEEDS_AUTH')
        sender = AsyncMock(side_effect=TimeoutError())
        row = asyncio.run(deliver_report(self.db, self.report.id, 'test@example.com', sender))
        self.assertEqual(row.status, 'UNKNOWN')
        asyncio.run(deliver_report(self.db, self.report.id, 'test@example.com', sender))
        self.assertEqual(sender.await_count, 1)

    def test_missing_attachment_does_not_send(self):
        (Path(self.temp.name) / self.report.filename).unlink()
        sender = AsyncMock()
        row = asyncio.run(deliver_report(self.db, self.report.id, 'test@example.com', sender))
        self.assertEqual(row.status, 'FAILED')
        sender.assert_not_awaited()
