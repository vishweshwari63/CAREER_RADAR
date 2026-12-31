"""Prepare company email applications from public employer pages for review."""
import asyncio
import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import ipaddress
from pathlib import Path
import re
import socket
import sqlite3
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from backend.app.core.database import SessionLocal
from backend.app.matching.profile import load_candidate_profile
from backend.app.models.models import Job, JobApplication
from backend.app.services.personal_preparation import job_score, suitable
from backend.app.services.notification_service import send_gmail_message

ROOT = Path(__file__).resolve().parents[3]
BLOCKED = {'careers@hbspl.in'}  # Reported delivery failure.
EMAIL = re.compile(r'[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}', re.I)
APPLICATION = re.compile(r'\b(apply|application|resume|résumé|cv|hiring|recruitment|recruiting|talent)\b', re.I)
SOFTWARE_ROLE = re.compile(r'\b(software|full[ -]?stack|front[ -]?end|back[ -]?end|web|react|angular|python|java|javascript|typescript|node(?:\.js)?|spring)\b', re.I)
DEVELOPMENT = re.compile(r'\b(developer|development|engineer|engineering|programmer|trainee|intern)\b', re.I)


def target_role(title):
    return bool(SOFTWARE_ROLE.search(title or '') and DEVELOPMENT.search(title or ''))


def now():
    return datetime.now(timezone.utc)


@contextmanager
def store():
    path = ROOT / 'data' / 'company_outreach.sqlite3'
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.executescript('''
      CREATE TABLE IF NOT EXISTS drafts (
        id INTEGER PRIMARY KEY, job_id TEXT UNIQUE NOT NULL, company TEXT NOT NULL,
        title TEXT NOT NULL, job_url TEXT NOT NULL, recipient TEXT NOT NULL,
        contact_source TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'DRAFT', created_at TEXT NOT NULL,
        sent_at TEXT, thread_id TEXT, message_id TEXT, follow_subject TEXT,
        follow_body TEXT, follow_sent_at TEXT, error TEXT);
      CREATE TABLE IF NOT EXISTS checks (job_id TEXT PRIMARY KEY, checked_at TEXT NOT NULL, result TEXT);
      CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS blocked_contacts (address TEXT PRIMARY KEY, reason TEXT, at TEXT);
    ''')
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def domain(host):
    return (host or '').lower().removeprefix('www.')


def same_company(host, root):
    return bool(root and (host == root or host.endswith('.' + root)))


async def public_url(url, root):
    try:
        u = urlsplit(url)
        host = domain(u.hostname)
        if u.scheme != 'https' or u.username or u.password or u.port not in (None, 443) or not same_company(host, root):
            return False
        addresses = await asyncio.to_thread(socket.getaddrinfo, u.hostname, 443, type=socket.SOCK_STREAM)
        return bool(addresses and all(ipaddress.ip_address(item[4][0]).is_global for item in addresses))
    except (ValueError, OSError):
        return False


def extract_contacts(html, root):
    soup = BeautifulSoup(html, 'html.parser')
    for tag in soup(['script', 'style', 'nav', 'footer']):
        tag.decompose()
    found = set()
    for match in EMAIL.finditer(soup.get_text(' ', strip=True)):
        address = match.group().lower()
        context = soup.get_text(' ', strip=True)[max(0, match.start()-100):match.end()+100]
        if same_company(address.split('@')[1], root) and address not in BLOCKED and APPLICATION.search(context):
            found.add(address)
    for tag in soup.select('a[href^="mailto:"]'):
        address = tag.get('href', '')[7:].split('?')[0].strip().lower()
        context = tag.parent.get_text(' ', strip=True) if tag.parent else tag.get_text(' ', strip=True)
        if EMAIL.fullmatch(address) and same_company(address.split('@')[1], root) and address not in BLOCKED and APPLICATION.search(address.split('@')[0] + ' ' + context):
            found.add(address)
    return sorted(found, key=lambda a: (not bool(APPLICATION.search(a.split('@')[0])), a))


def blocked_addresses():
    with store() as db:
        return BLOCKED | {r[0] for r in db.execute('SELECT address FROM blocked_contacts')}


def mark_bounced(id):
    with store() as db:
        row = db.execute('SELECT recipient FROM drafts WHERE id=?', (id,)).fetchone()
        if not row:
            raise ValueError('Draft not found')
        db.execute('INSERT OR REPLACE INTO blocked_contacts VALUES (?,?,?)', (row['recipient'], 'Reported bounce', now().isoformat()))
        db.execute("UPDATE drafts SET status='BOUNCED', error='Address blocked after reported bounce' WHERE recipient=?", (row['recipient'],))


async def find_contact(company):
    root = domain(urlsplit(company.website or '').hostname)
    if not root or '.' not in root:
        return None
    blocked = blocked_addresses()
    urls = list(dict.fromkeys(u for u in (company.career_url, company.website) if u))
    async with httpx.AsyncClient(timeout=12, follow_redirects=False, headers={'User-Agent': 'CareerRadarContactFinder/1.0'}) as client:
        for initial in urls:
            url = initial
            for _ in range(4):
                if not await public_url(url, root):
                    break
                try:
                    async with client.stream('GET', url) as response:
                        if response.is_redirect:
                            url = urljoin(url, response.headers.get('location', ''))
                            continue
                        if response.status_code != 200 or 'text/html' not in response.headers.get('content-type', '').lower():
                            break
                        chunks, size = [], 0
                        async for chunk in response.aiter_bytes():
                            size += len(chunk)
                            if size > 1_500_000:
                                break
                            chunks.append(chunk)
                        contacts = [a for a in extract_contacts(b''.join(chunks).decode(response.encoding or 'utf-8', errors='replace'), root) if a not in blocked]
                        if contacts:
                            return contacts[0], url
                        break
                except (httpx.HTTPError, UnicodeError):
                    break
    return None


def message_text(profile, title, company, url, skills):
    name = profile.get('full_name') or ''
    skill_line = f" My relevant skills include {', '.join(skills[:5])}." if skills else ''
    return (f'Application for {title} at {company}',
            f'Dear Hiring Team,\n\nI would like to apply for the {title} position at {company}.{skill_line}\n\n'
            f'Job listing: {url}\n\nPlease find my resume attached. I would welcome the opportunity to discuss my application.\n\n'
            f'Kind regards,\n{name}\n{profile.get("email") or ""}\n{profile.get("phone") or ""}')


async def prepare_outreach(limit=5):
    profile = load_candidate_profile()
    if not profile.get('full_name') or not profile.get('email'):
        return {'prepared': 0, 'reason': 'Complete your candidate profile first'}
    cutoff = (now() - timedelta(days=7)).isoformat()
    with store() as queue, SessionLocal() as db:
        checked = {r['job_id'] for r in queue.execute('SELECT job_id FROM checks WHERE checked_at > ?', (cutoff,))}
        existing_rows = queue.execute('SELECT job_id, company, title FROM drafts').fetchall()
        existing = {r['job_id'] for r in existing_rows}
        identities = {(r['company'].casefold(), r['title'].casefold()) for r in existing_rows}
        jobs = db.scalars(select(Job).where(Job.is_expired.is_(False), Job.is_duplicate.is_(False),
            Job.candidate_eligibility == 'ELIGIBLE').options(selectinload(Job.company), selectinload(Job.skills))
            .order_by(Job.first_discovered_at.desc()).limit(300)).all()
        candidates = []
        for job in jobs:
            if not target_role(job.job_title):
                continue
            if job.record_id in checked or job.record_id in existing or not job.company or not job.company.website:
                continue
            if (job.company.name.casefold(), job.job_title.casefold()) in identities:
                continue
            applied = db.scalar(select(JobApplication.id).where(JobApplication.record_id == job.record_id,
                JobApplication.status.in_(['APPLIED', 'INTERVIEW', 'OFFER', 'REJECTED'])).limit(1))
            if applied:
                continue
            score = job_score(db, job, profile)
            if (score.get('eligibility') == 'ELIGIBLE' and score.get('category') in ('High Match', 'Possible Match')
                    and (score.get('application_url') or job.source_url)):
                candidates.append((job, score))
                identities.add((job.company.name.casefold(), job.job_title.casefold()))
            if len(candidates) >= min(max(limit, 1), 10):
                break
        prepared = 0
        for job, score in candidates:
            if not score.get('verified'):
                from backend.app.verification.service import verify_job_record
                result = await verify_job_record(db, job, live_check=True, persist=True)
                score = job_score(db, job, profile)
                if not suitable(score) or job.is_duplicate:
                    queue.execute('INSERT OR REPLACE INTO checks VALUES (?, ?, ?)', (job.record_id, now().isoformat(), 'LINK_UNVERIFIED'))
                    queue.commit()
                    continue
            contact = await find_contact(job.company)
            queue.execute('INSERT OR REPLACE INTO checks VALUES (?, ?, ?)', (job.record_id, now().isoformat(), 'FOUND' if contact else 'NO_PUBLIC_CONTACT'))
            if not contact:
                queue.commit()
                continue
            recipient, source = contact
            subject, body = message_text(profile, job.job_title, job.company.name, score['application_url'], score.get('matched_skills') or [])
            cursor = queue.execute('''INSERT OR IGNORE INTO drafts
              (job_id, company, title, job_url, recipient, contact_source, subject, body, created_at)
              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''', (job.record_id, job.company.name, job.job_title,
              score['application_url'], recipient, source, subject, body, now().isoformat()))
            prepared += cursor.rowcount
            queue.commit()
        return {'prepared': prepared, 'checked': len(candidates)}


def add_due_followups():
    cutoff = (now() - timedelta(days=7)).isoformat()
    with store() as db:
        rows = db.execute("SELECT * FROM drafts WHERE status = 'SENT' AND sent_at <= ? AND follow_body IS NULL", (cutoff,)).fetchall()
        for row in rows:
            name = load_candidate_profile().get('full_name') or ''
            body = (f"Dear Hiring Team,\n\nI am following up on my application for {row['title']} at {row['company']}. "
                    f"I remain interested in the opportunity and would appreciate any update.\n\nKind regards,\n{name}")
            db.execute('UPDATE drafts SET follow_subject=?, follow_body=? WHERE id=?', ('Re: ' + row['subject'], body, row['id']))


def list_drafts():
    add_due_followups()
    with store() as db:
        return [dict(r) for r in db.execute('SELECT * FROM drafts ORDER BY id DESC')]


def auto_enabled():
    with store() as db:
        row = db.execute("SELECT value FROM settings WHERE key='auto_send'").fetchone()
        return bool(row and row['value'] == 'true')


def set_auto_enabled(enabled):
    with store() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES ('auto_send', ?)", ('true' if enabled else 'false',))


async def scheduled_outreach():
    await prepare_outreach()
    add_due_followups()
    if not auto_enabled():
        return
    # Limit automatic messages to five per UTC day, including follow-ups.
    today = now().date().isoformat()
    with store() as db:
        sent = db.execute('SELECT count(*) FROM drafts WHERE sent_at LIKE ?', (today + '%',)).fetchone()[0]
        sent += db.execute('SELECT count(*) FROM drafts WHERE follow_sent_at LIKE ?', (today + '%',)).fetchone()[0]
        pending = [(r['id'], False) for r in db.execute("SELECT id FROM drafts WHERE status='DRAFT' ORDER BY id")]
        pending += [(r['id'], True) for r in db.execute("SELECT id FROM drafts WHERE status='SENT' AND follow_body IS NOT NULL AND follow_sent_at IS NULL ORDER BY id")]
    for id, follow in pending:
        if sent >= 5 or not auto_enabled():
            break
        try:
            with store() as db:
                recipient = db.execute('SELECT recipient FROM drafts WHERE id=?', (id,)).fetchone()[0]
            if not re.fullmatch(r'(hr|careers|career|jobs|hiring|recruitment|recruiting|talent|apply|applications)([._-][a-z0-9]+)?', recipient.split('@')[0], re.I):
                continue
            await send_draft(id, follow, automatic=True)
            sent += 1
        except Exception:
            # Unverified links, changed threads and uncertain sends need review.
            continue


def edit_draft(id, subject, body, followup=False):
    with store() as db:
        row = db.execute('SELECT * FROM drafts WHERE id=?', (id,)).fetchone()
        if not row:
            raise ValueError('Draft not found')
        if followup:
            if row['status'] != 'SENT' or not row['follow_body'] or row['follow_sent_at']:
                raise ValueError('Follow up is not available')
            db.execute('UPDATE drafts SET follow_subject=?, follow_body=? WHERE id=?', (subject, body, id))
        else:
            if row['status'] != 'DRAFT':
                raise ValueError('Application email is no longer editable')
            db.execute('UPDATE drafts SET subject=?, body=? WHERE id=?', (subject, body, id))


async def send_draft(id, followup=False, automatic=False):
    from backend.app.linkedin_intel.collector import _load_authorized_token_payload, refresh_gmail_access_token
    profile = load_candidate_profile()
    with store() as db:
        row = db.execute('SELECT * FROM drafts WHERE id=?', (id,)).fetchone()
        if not row or row['recipient'] in blocked_addresses():
            raise ValueError('Draft or recipient unavailable')
        if not target_role(row['title']):
            raise ValueError('This role does not match the software development search')
        if automatic and not auto_enabled():
            raise ValueError('Automatic sending is disabled')
        if automatic:
            with SessionLocal() as session:
                job = session.get(Job, row['job_id'])
                contact = await find_contact(job.company) if job and job.company else None
                if not contact or contact[0] != row['recipient']:
                    raise ValueError('Published contact could not be confirmed')
        if followup and (row['status'] != 'SENT' or not row['follow_body'] or row['follow_sent_at']):
            raise ValueError('Follow up is not ready')
        if not followup and row['status'] != 'DRAFT':
            raise ValueError('Application is already sent or requires review')
        if not followup:
            from types import SimpleNamespace
            from backend.app.linkedin_intel.live_feed import check_live_row
            with SessionLocal() as session:
                job = session.get(Job, row['job_id'])
                if not job or job.is_expired or job.is_duplicate:
                    raise ValueError('Job is no longer available')
                score = job_score(session, job, profile)
                if not suitable(score) or score.get('application_url') != row['job_url']:
                    raise ValueError('Job verification changed; review the listing')
                prior = session.scalar(select(JobApplication.id).where(
                    JobApplication.status.in_(['APPLIED', 'INTERVIEW', 'OFFER', 'REJECTED', 'SUBMITTING', 'SUBMISSION_UNKNOWN']),
                    (JobApplication.record_id == job.record_id) | (JobApplication.application_url == row['job_url']) |
                    ((JobApplication.company_id == job.company_id) & (JobApplication.job_title == job.job_title))
                ).limit(1))
                if prior:
                    raise ValueError('An application already exists for this role')
                live = SimpleNamespace(source_url=job.source_url, application_url=row['job_url'],
                    job_title=job.job_title, is_expired=job.is_expired, deadline=None,
                    suspicious_flags=[], matched_company=job.company)
                if not await asyncio.wait_for(check_live_row(live), timeout=20):
                    raise ValueError('Job link could not be verified now')
        msg = EmailMessage()
        msg['To'] = row['recipient']
        msg['From'] = profile.get('email') or ''
        msg['Subject'] = row['follow_subject'] if followup else row['subject']
        msg.set_content(row['follow_body'] if followup else row['body'])
        thread_id = None
        if followup:
            if not row['thread_id']:
                raise ValueError('Gmail thread unavailable; review manually')
            token = _load_authorized_token_payload()
            if not token:
                raise ValueError('Connect Gmail first')
            async with httpx.AsyncClient(timeout=20) as client:
                access = await refresh_gmail_access_token(client, token)
                res = await client.get('https://gmail.googleapis.com/gmail/v1/users/me/threads/' + row['thread_id'],
                    headers={'Authorization': 'Bearer ' + access}, params={'format': 'metadata'})
                res.raise_for_status()
                messages = res.json().get('messages', [])
                if len(messages) != 1:
                    for message in messages:
                        sender = next((h.get('value', '') for h in message.get('payload', {}).get('headers', []) if h.get('name', '').lower() == 'from'), '')
                        if re.search(r'mailer-daemon|postmaster', sender, re.I):
                            mark_bounced(id)
                            raise ValueError('Delivery failure detected; address blocked')
                    raise ValueError('Thread has changed; review replies in Gmail before following up')
                headers = {h['name'].lower(): h['value'] for h in messages[0].get('payload', {}).get('headers', [])}
                if not headers.get('message-id'):
                    raise ValueError('Original message ID unavailable')
                msg['In-Reply-To'] = headers['message-id']
                msg['References'] = headers['message-id']
                thread_id = row['thread_id']
        else:
            resume = next((Path(p) for p in profile.get('resume_paths') or [] if Path(p).is_file() and Path(p).suffix.lower() == '.pdf'), None)
            if not resume:
                raise ValueError('Saved resume PDF not found')
            msg.add_attachment(resume.read_bytes(), maintype='application', subtype='pdf', filename=resume.name)
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        if automatic and not auto_enabled():
            raise ValueError('Automatic sending is disabled')
        # Commit before sending so an uncertain response cannot trigger a duplicate send.
        claimed = db.execute("UPDATE drafts SET status=? WHERE id=? AND status=? AND follow_sent_at IS NULL",
            ('FOLLOW_SENDING' if followup else 'SENDING', id, 'SENT' if followup else 'DRAFT'))
        if claimed.rowcount != 1:
            raise ValueError('This email is already being processed')
        db.commit()
        tracker_payload = None
        if not followup:
            from backend.app.routers.applications import ApplicationActionRequest, _upsert_application
            tracker_payload = ApplicationActionRequest(record_id=row['job_id'], company_id=job.company_id, company_name=row['company'],
                job_title=row['title'], application_url=row['job_url'], job_url=row['job_url'],
                notes='Company application email')
            try:
                with SessionLocal() as session:
                    _upsert_application(session, tracker_payload, 'SUBMITTING')
            except Exception:
                db.execute("UPDATE drafts SET status='DRAFT', error=? WHERE id=?", ('Could not reserve application in tracker', id))
                db.commit()
                raise
        try:
            result = await send_gmail_message(raw_b64_message=raw, thread_id=thread_id) if thread_id else await send_gmail_message(raw_b64_message=raw)
        except Exception:
            db.execute("UPDATE drafts SET status='SEND_UNKNOWN', error=? WHERE id=?", ('Check Gmail Sent before retrying', id))
            db.commit()
            if tracker_payload:
                with SessionLocal() as session:
                    _upsert_application(session, tracker_payload, 'SUBMISSION_UNKNOWN')
            raise
        if followup:
            db.execute("UPDATE drafts SET status='SENT', follow_sent_at=?, error=NULL WHERE id=?", (now().isoformat(), id))
        else:
            db.execute("UPDATE drafts SET status='SENT', sent_at=?, thread_id=?, message_id=?, error=NULL WHERE id=?",
                (now().isoformat(), result.get('threadId'), result.get('id'), id))
            db.commit()
            with SessionLocal() as session:
                _upsert_application(session, tracker_payload, 'APPLIED')
        return {'sent': True}
