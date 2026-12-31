import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from backend.app.linkedin_intel import live_feed


def row(**kw):
    values = dict(id=1, user_status="NEW", source_url="https://www.linkedin.com/jobs/view/12345/",
                  application_url="https://jobs.lever.co/acme/12345678-abcd-1234-abcd-123456789abc",
                  job_title="Software Engineer", company_name="Acme", is_expired=False, deadline=None,
                  suspicious_flags=[], matched_company=None)
    return SimpleNamespace(**(values | kw))


class LiveFeedTests(unittest.IsolatedAsyncioTestCase):
    def test_dedup_preserves_saved_and_distinct_jobs(self):
        saved = row(id=2, user_status="SAVED")
        other = row(id=3, source_url="https://www.linkedin.com/jobs/view/54321/",
                    application_url="https://jobs.lever.co/acme/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        self.assertEqual({r.id for r in live_feed.deduplicate_rows([row(), saved, other])}, {2, 3})

    def test_dedup_prefers_complete_metadata_over_incomplete_higher_id(self):
        complete = row(id=2, user_status="NEW", company_name="Acme", job_title="Backend Engineer", location="Chennai")
        incomplete = row(id=3, user_status="NEW", company_name=None, job_title="Unspecified Software Role", location=None)
        self.assertEqual([r.id for r in live_feed.deduplicate_rows([complete, incomplete])], [2])

    async def test_live_page_requires_matching_title_and_open_listing(self):
        html = "<html><body><h1>Software Engineer</h1><p>Acme. Responsibilities and qualifications for this position. Apply now to join the engineering team.</p></body></html>"
        transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
        self.assertTrue(await live_feed.check_live_row(row(), transport))
        self.assertFalse(await live_feed.check_live_row(row(job_title="Accountant"), transport))
        closed = httpx.MockTransport(lambda request: httpx.Response(200, text=html + " This job is no longer accepting applications."))
        self.assertFalse(await live_feed.check_live_row(row(), closed))
        blocked = httpx.MockTransport(lambda request: httpx.Response(403))
        self.assertFalse(await live_feed.check_live_row(row(), blocked))

    def test_stale_cache_never_exposes_ids(self):
        with patch.object(live_feed, '_checked_at', datetime.now(timezone.utc) - timedelta(minutes=6)), \
             patch.object(live_feed, '_live_ids', {1}), patch.object(live_feed, '_error', False):
            state, ids = live_feed.feed_state()
            self.assertFalse(state['fresh'])
            self.assertEqual(ids, set())
