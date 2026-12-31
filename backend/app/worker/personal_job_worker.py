"""Standalone CareerRadar worker. Run with --tick for an external scheduler."""
import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import os
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from backend.app.core.database import engine, SessionLocal
from backend.app.models.worker_execution import WorkerExecution, WorkerHeartbeat
from backend.app.models.personal_report import PersonalReport
from backend.app.services.personal_reporting import generate_report
from backend.app.services.report_delivery import deliver_report, retry_due_reports

IST = ZoneInfo('Asia/Kolkata')
LOCK_KEY = 72819364021
MAX_ATTEMPTS = 3
log = logging.getLogger('careerradar.personal_worker')


def utcnow():
    return datetime.now(timezone.utc)


def interval_hours():
    from backend.app.services.agent_settings import load_settings
    return load_settings().discovery_interval_hours


@dataclass(frozen=True)
class Slot:
    key: str
    task: str


def due_slots(now, hours=3):
    if now.tzinfo is None: raise ValueError('Timezone-aware timestamp required')
    local = now.astimezone(IST)
    if not 1 <= hours <= 24: raise ValueError('Invalid discovery interval')
    day = local.date().isoformat()
    hour = (local.hour // hours) * hours
    slots = [Slot(f'discovery:{day}:{hour:02}', 'discovery'), Slot(f'prepare:{day}:{hour:02}', 'prepare')]
    period = 'Evening' if local.hour >= 19 else 'Morning' if local.hour >= 8 else None
    if period:
        slots.append(Slot(f'report:{day}:{period}', period))
    return slots


def as_utc(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def recover_interrupted(db, now):
    for row in db.scalars(select(WorkerExecution).where(WorkerExecution.status == 'RUNNING')):
        row.status = 'RETRY_PENDING' if row.attempts < MAX_ATTEMPTS else 'FAILED'
        row.next_retry_at = now if row.status == 'RETRY_PENDING' else None
        row.details = {'reason': 'Previous worker stopped during execution'}
    db.commit()


async def execute_slot(db, slot, handler, now=None):
    now = now or utcnow()
    row = db.get(WorkerExecution, slot.key)
    if row and (row.status in ('SUCCESS', 'PARTIAL', 'FAILED', 'RUNNING') or
                (row.next_retry_at and as_utc(row.next_retry_at) > now)):
        return row.status
    if row is None:
        row = WorkerExecution(slot_key=slot.key, task=slot.task, attempts=0, details={})
        db.add(row)
    row.status, row.started_at, row.completed_at, row.next_retry_at = 'RUNNING', now, None, None
    row.attempts += 1
    db.commit()
    try:
        details = await handler(db, slot.task)
        row.status = 'PARTIAL' if details.get('partial') else 'SUCCESS'
        row.details = details
        row.completed_at = utcnow()
    except Exception as exc:
        db.rollback()
        row = db.get(WorkerExecution, slot.key)
        row.status = 'RETRY_PENDING' if row.attempts < MAX_ATTEMPTS else 'FAILED'
        row.next_retry_at = now + timedelta(minutes=5 * row.attempts) if row.status == 'RETRY_PENDING' else None
        row.details = {'error_type': type(exc).__name__}
        row.completed_at = utcnow()
        log.warning('Task %s failed with %s', slot.key, type(exc).__name__)
    db.commit()
    return row.status


async def run_task(db, task):
    if task == 'discovery':
        from careerradar_career_sources import scan_career_sources
        return await scan_career_sources(db)
    if task == 'prepare':
        from backend.app.worker.prepare_daily import prepare_daily
        def prepare_with_session():
            with SessionLocal() as session:
                return prepare_daily(session)
        return await asyncio.to_thread(prepare_with_session)
    if task in ('Morning', 'Evening'):
        local = utcnow().astimezone(IST)
        start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        report = db.scalar(select(PersonalReport).where(PersonalReport.period == task,
            PersonalReport.generated_at >= start, PersonalReport.generated_at < start + timedelta(days=1))
            .order_by(PersonalReport.generated_at).limit(1))
        if not report:
            report = generate_report(db, task)
        delivery = await deliver_report(db, report.id)
        return {'report_id': report.id, 'delivery_status': delivery.status,
                'partial': delivery.status not in ('SENT', 'RETRY_PENDING')}
    raise ValueError('Unknown task')


def acquire_lock():
    if engine.dialect.name != 'postgresql': raise RuntimeError('Worker requires PostgreSQL')
    conn = engine.connect()
    try:
        acquired, pid = conn.execute(text('SELECT pg_try_advisory_lock(:key), pg_backend_pid()'), {'key': LOCK_KEY}).one()
        conn.commit()
        if not acquired:
            conn.close()
            return None, None
        return conn, pid
    except Exception:
        conn.invalidate()
        conn.close()
        raise


def check_lock_connection(conn, pid):
    current = conn.execute(text('SELECT pg_backend_pid()')).scalar_one()
    conn.commit()
    if current != pid: raise RuntimeError('Worker lock connection was lost')


def heartbeat(db, started, state):
    row = db.get(WorkerHeartbeat, 'personal')
    if not row:
        row = WorkerHeartbeat(name='personal', started_at=started, last_seen_at=utcnow(), state=state)
        db.add(row)
    else:
        row.started_at, row.last_seen_at, row.state = started, utcnow(), state
    db.commit()


async def run_worker(once=False):
    conn, pid = acquire_lock()
    if conn is None:
        log.info('Another personal worker is running')
        return 1
    started, stop = utcnow(), asyncio.Event()
    async def pulse():
        while not stop.is_set():
            try:
                check_lock_connection(conn, pid)
                with SessionLocal() as db: heartbeat(db, started, 'RUNNING')
            except Exception:
                stop.set()
                return
            try: await asyncio.wait_for(stop.wait(), timeout=30)
            except asyncio.TimeoutError: pass
    pulse_task = None
    collection_task = None
    try:
        with SessionLocal() as db: recover_interrupted(db, utcnow())
        pulse_task = asyncio.create_task(pulse())
        async def run_collection_slots(slots):
            for slot in slots:
                if stop.is_set(): return
                check_lock_connection(conn, pid)
                with SessionLocal() as db: await execute_slot(db, slot, run_task)

        collection_task = None
        while not stop.is_set():
            slots = due_slots(utcnow(), interval_hours())
            collection_slots = [s for s in slots if s.task in ('discovery', 'prepare')]
            report_slots = [s for s in slots if s.task in ('Morning', 'Evening')]
            if once:
                await run_collection_slots(collection_slots)
            elif collection_task is not None and collection_task.done():
                try: collection_task.result()
                except Exception as exc: log.warning('Collection task stopped with %s', type(exc).__name__)
                collection_task = None
            for slot in report_slots:
                if stop.is_set(): break
                check_lock_connection(conn, pid)
                with SessionLocal() as db: await execute_slot(db, slot, run_task)
            if not stop.is_set():
                check_lock_connection(conn, pid)
                with SessionLocal() as db: await retry_due_reports(db)
            if once: break
            if collection_task is None:
                collection_task = asyncio.create_task(run_collection_slots(collection_slots))
            try: await asyncio.wait_for(stop.wait(), timeout=30)
            except asyncio.TimeoutError: pass
        return 1 if stop.is_set() else 0
    finally:
        stop.set()
        if pulse_task: await pulse_task
        if collection_task and not collection_task.done():
            try: await collection_task
            except Exception as exc: log.warning("Collection shutdown: %s", type(exc).__name__)
        try:
            check_lock_connection(conn, pid)
            with SessionLocal() as db: heartbeat(db, started, 'STOPPED')
            conn.execute(text('SELECT pg_advisory_unlock(:key)'), {'key': LOCK_KEY})
            conn.commit()
        except Exception:
            log.warning('Worker lock connection ended before shutdown')
        finally:
            conn.invalidate()
            conn.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--tick', action='store_true', help='Run currently due work once')
    parser.add_argument('--plan', action='store_true', help='Print due slots without running work')
    args = parser.parse_args()
    if args.plan:
        for slot in due_slots(utcnow(), interval_hours()): print(slot.key)
        return 0
    logging.basicConfig(level=logging.INFO)
    try: return asyncio.run(run_worker(once=args.tick))
    except KeyboardInterrupt: return 0


if __name__ == '__main__':
    raise SystemExit(main())
