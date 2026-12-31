import asyncio
from datetime import datetime, timedelta, timezone
import unittest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from backend.app.models.worker_execution import WorkerExecution
from backend.app.worker.personal_job_worker import Slot, due_slots, execute_slot, recover_interrupted


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        WorkerExecution.__table__.create(self.engine)
        self.db = Session(self.engine)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_ist_boundaries_and_catchup(self):
        def report(hour, minute=0):
            # IST is UTC+05:30.
            stamp = datetime(2026, 12, 29, tzinfo=timezone.utc) + timedelta(hours=hour-5, minutes=minute-30)
            return [s.task for s in due_slots(stamp, 3) if s.task in ('Morning', 'Evening')]
        self.assertEqual(report(7, 59), [])
        self.assertEqual(report(8), ['Morning'])
        self.assertEqual(report(18, 59), ['Morning'])
        self.assertEqual(report(19), ['Evening'])

    def test_success_is_not_repeated(self):
        calls = []
        async def handler(db, task):
            calls.append(task)
            return {'count': 1}
        slot = Slot('test:1', 'discovery')
        self.assertEqual(asyncio.run(execute_slot(self.db, slot, handler)), 'SUCCESS')
        self.assertEqual(asyncio.run(execute_slot(self.db, slot, handler)), 'SUCCESS')
        self.assertEqual(len(calls), 1)

    def test_failure_and_restart_recovery(self):
        async def fail(db, task): raise RuntimeError('test')
        slot = Slot('test:2', 'discovery')
        now = datetime.now(timezone.utc)
        self.assertEqual(asyncio.run(execute_slot(self.db, slot, fail, now)), 'RETRY_PENDING')
        self.assertEqual(asyncio.run(execute_slot(self.db, slot, fail, now)), 'RETRY_PENDING')
        row = self.db.get(WorkerExecution, slot.key)
        row.status = 'RUNNING'
        self.db.commit()
        recover_interrupted(self.db, now)
        self.assertEqual(row.status, 'RETRY_PENDING')

    def test_partial_is_terminal(self):
        async def partial(db, task): return {'partial': True}
        slot = Slot('test:3', 'Morning')
        self.assertEqual(asyncio.run(execute_slot(self.db, slot, partial)), 'PARTIAL')
        self.assertEqual(asyncio.run(execute_slot(self.db, slot, partial)), 'PARTIAL')
        self.assertEqual(self.db.get(WorkerExecution, slot.key).attempts, 1)
