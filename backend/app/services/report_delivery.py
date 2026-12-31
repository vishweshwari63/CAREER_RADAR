"""Deliver saved reports through the existing Gmail sender."""
import base64
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import SMTP
from io import BytesIO
import os
import re
from zoneinfo import ZoneInfo

import httpx
from openpyxl import load_workbook
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from backend.app.models.personal_report import PersonalReport
from backend.app.models.report_delivery import ReportDelivery
from backend.app.services.personal_reporting import reports_directory
from backend.app.matching.profile import load_candidate_profile
from backend.app.services.notification_service import send_gmail_message

XLSX_SUBTYPE = 'vnd.openxmlformats-officedocument.spreadsheetml.sheet'
SHEETS = {'Executive Summary', 'Recommended Jobs', 'Newly Discovered Jobs',
          'Application Tracker', 'Rejected or Filtered Jobs', 'Source Health'}
MAX_ATTEMPTS = 3


def report_recipient(override=None):
    from backend.app.services.agent_settings import load_settings
    value = (override if override is not None else load_settings().report_recipient or load_candidate_profile().get('email') or '').strip()
    return value if len(value) <= 254 and re.fullmatch(r'[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+', value) else None


def validated_attachment(report):
    directory = reports_directory()
    path = (directory / report.filename).resolve()
    if path.parent != directory or path.suffix.lower() != '.xlsx' or not path.is_file():
        raise ValueError('Report attachment is missing')
    if path.stat().st_size > 20 * 1024 * 1024:
        raise ValueError('Report attachment exceeds 20 MB')
    data = path.read_bytes()
    try:
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
        if not SHEETS.issubset(wb.sheetnames): raise ValueError('Incomplete workbook')
        metrics = dict((r[0], r[1]) for r in wb['Executive Summary'].iter_rows(min_row=2, values_only=True) if len(r) >= 2 and r[0])
        top = [(r[1], r[2]) for r in wb['Recommended Jobs'].iter_rows(min_row=2, max_row=6, values_only=True) if len(r) >= 3 and r[1]]
        failures = [str(r[0]) for r in wb['Source Health'].iter_rows(min_row=2, values_only=True)
                    if len(r) >= 4 and str(r[3]).upper() not in ('NO RECORDED FAILURES', 'SUCCESS', 'READY') and r[0]]
        wb.close()
    except Exception as exc:
        raise ValueError('Invalid report workbook') from exc
    return data, metrics, top, failures


def build_message(report, recipient):
    data, metrics, top, failures = validated_attachment(report)
    date = report_date(report)
    msg = EmailMessage(policy=SMTP)
    msg['To'] = recipient
    msg['Subject'] = f'{report.period} Personal Job Report - {date}'
    lines = [f'Personal job report for {date}', '',
        f"Total jobs discovered: {metrics.get('Total jobs discovered', 0)}",
        f"New jobs: {metrics.get('Newly discovered', 0)}",
        f"High-match opportunities: {metrics.get('High Match', 0)}",
        f"Awaiting review: {metrics.get('Awaiting review', 0)}", '', 'Top recommendations']
    lines.extend(f'- {title} at {company}' for title, company in top)
    if not top: lines.append('- No verified recommendations')
    lines.extend(['', 'Source issues: ' + (', '.join(failures) if failures else 'None recorded'),
                  '', 'The Excel report is attached.'])
    msg.set_content('\n'.join(lines))
    msg.add_attachment(data, maintype='application', subtype=XLSX_SUBTYPE, filename=report.filename)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode('ascii')


def event(status, detail=None):
    return {'at': datetime.now(timezone.utc).isoformat(), 'status': status, 'detail': detail}


def report_date(report):
    stamp = report.generated_at
    if stamp.tzinfo is None: stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(ZoneInfo('Asia/Kolkata')).date().isoformat()


def serialize_delivery(row):
    return {'id': row.id, 'report_id': row.report_id, 'recipient': row.recipient, 'status': row.status,
            'attempts': row.attempts, 'message_id': row.message_id, 'error': row.error,
            'next_retry_at': row.next_retry_at, 'updated_at': row.updated_at, 'events': row.events}


async def deliver_report(db, report_id, recipient=None, sender=send_gmail_message):
    report = db.get(PersonalReport, report_id)
    if not report: raise LookupError('Report not found')
    address = report_recipient(recipient)
    key = f'{report_date(report)}:{report.period}' if report.period in ('Morning', 'Evening') else f'manual:{report.id}'
    row = db.scalar(select(ReportDelivery).where(ReportDelivery.delivery_key == key))
    if row and row.report_id != report_id:
        return row
    if row and row.status in ('SENT', 'SENDING', 'UNKNOWN', 'FAILED'):
        return row
    now = datetime.now(timezone.utc)
    if row and row.status == 'RETRY_PENDING' and row.next_retry_at and row.next_retry_at.replace(tzinfo=row.next_retry_at.tzinfo or timezone.utc) > now:
        return row
    if row and row.recipient and row.attempts and address != row.recipient:
        address = row.recipient
    if not row:
        row = ReportDelivery(report_id=report_id, delivery_key=key, recipient=address, status='PENDING', attempts=0, events=[])
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return db.scalar(select(ReportDelivery).where(ReportDelivery.delivery_key == key))
        db.refresh(row)
    if not address:
        row.status, row.error = 'NOT_CONFIGURED', 'Report recipient is not configured or invalid'
        row.events = [*(row.events or []), event(row.status, row.error)]
        row.updated_at = now
        db.commit()
        return row
    # Claim the attempt before sending. An interrupted send remains SENDING for manual reconciliation.
    claim = db.execute(update(ReportDelivery).where(ReportDelivery.id == row.id,
        ReportDelivery.status.in_(['PENDING', 'NOT_CONFIGURED', 'NEEDS_AUTH', 'RETRY_PENDING']),
        ReportDelivery.attempts < MAX_ATTEMPTS).values(status='SENDING', recipient=address,
            attempts=ReportDelivery.attempts + 1, updated_at=now, next_retry_at=None))
    db.commit()
    if not claim.rowcount:
        db.refresh(row)
        return row
    db.refresh(row)
    status, error, message_id, retry = 'UNKNOWN', None, None, None
    try:
        raw = build_message(report, address)
    except (ValueError, OSError) as exc:
        status, error = 'FAILED', 'Report attachment could not be validated'
    else:
        try:
            result = await sender(raw_b64_message=raw)
            message_id = result.get('id')
            status = 'SENT' if message_id else 'UNKNOWN'
            if not message_id: error = 'Gmail did not return a message ID; verify before retrying'
        except PermissionError:
            status, error = 'NEEDS_AUTH', 'Gmail authorization is required'
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code == 429 and row.attempts < MAX_ATTEMPTS:
                status, error = 'RETRY_PENDING', 'Gmail rate limit reached'
                retry = now + timedelta(minutes=15 * row.attempts)
            elif 400 <= code < 500:
                status, error = 'FAILED', f'Gmail rejected the message (HTTP {code})'
            else:
                status, error = 'UNKNOWN', 'Gmail outcome uncertain; verify before retrying'
        except Exception:
            status, error = 'UNKNOWN', 'Delivery outcome uncertain; verify before retrying'
    row.status, row.error, row.message_id, row.next_retry_at = status, error, message_id, retry
    row.updated_at = datetime.now(timezone.utc)
    row.events = [*(row.events or []), event(status, error)]
    db.commit()
    return row


async def retry_due_reports(db, sender=send_gmail_message):
    ids = db.scalars(select(ReportDelivery.report_id).where(ReportDelivery.status == 'RETRY_PENDING',
        ReportDelivery.next_retry_at <= datetime.now(timezone.utc))).all()
    return [serialize_delivery(await deliver_report(db, report_id, sender=sender)) for report_id in ids]
