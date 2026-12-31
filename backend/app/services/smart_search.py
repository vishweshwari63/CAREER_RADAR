"""Free discovery, bounded monitoring and a daily view of the job search."""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from backend.app.core.database import SessionLocal
from backend.app.matching.profile import load_candidate_profile
from backend.app.matching.search_preferences import location_match, preferences, role_matches
from backend.app.models.models import Company, CompanySource, Job, JobApplication, VerificationHistory, LinkedInOpportunity
from backend.app.services.personal_preparation import job_score
from backend.app.scraper.ats_collection_engine import ATSCollectionEngine
from backend.app.services.ats_persistence import COLLECTION_LOCK, persist_collected_jobs
from careerradar_board_discovery import canonical_board

ROOT = Path(__file__).resolve().parents[3]
PORTALS = {'Wellfound': 'wellfound.com', 'Naukri': 'naukri.com', 'Internshala': 'internshala.com'}


def utcnow():
    return datetime.now(timezone.utc)


@contextmanager
def state_db():
    path = ROOT / 'data' / 'smart_search.sqlite3'
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.executescript('''
      CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS scans (url TEXT PRIMARY KEY, at TEXT NOT NULL, status TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS hints (url TEXT PRIMARY KEY, source TEXT, company TEXT, title TEXT,
        location TEXT, found_at TEXT, status TEXT NOT NULL DEFAULT 'PENDING');
      CREATE TABLE IF NOT EXISTS alerts (source TEXT PRIMARY KEY, sender TEXT NOT NULL, enabled INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS companies (name TEXT PRIMARY KEY, found_at TEXT NOT NULL, source TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS company_candidates (website TEXT PRIMARY KEY, name TEXT, city TEXT,
        source TEXT, status TEXT NOT NULL DEFAULT 'PENDING', found_at TEXT);
    ''')
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_state(key):
    with state_db() as db:
        row = db.execute('SELECT value FROM state WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None


def set_state(key, value):
    with state_db() as db:
        db.execute('INSERT OR REPLACE INTO state VALUES (?,?)', (key, json.dumps(value)))


def due(key, hours):
    previous = get_state(key)
    return not previous or utcnow() - datetime.fromisoformat(previous['at']) >= timedelta(hours=hours)


def record_run(key, status, **details):
    set_state(key, {'at': utcnow().isoformat(), 'status': status, **details})


def put_hint(url, source, company, title, location):
    with state_db() as db:
        db.execute('INSERT OR IGNORE INTO hints (url,source,company,title,location,found_at) VALUES (?,?,?,?,?,?)',
                   (url, source, company, title, location, utcnow().isoformat()))


def alert_settings():
    with state_db() as db:
        return [dict(r) for r in db.execute('SELECT * FROM alerts ORDER BY source')]


def configure_alert(source, sender, enabled):
    if source not in PORTALS:
        raise ValueError('Unknown job portal')
    sender = sender.strip().lower()
    if enabled:
        match = re.fullmatch(r'[^\s@]+@([a-z0-9.-]+)', sender)
        domain = PORTALS[source]
        if not match or not (match[1] == domain or match[1].endswith('.' + domain)):
            raise ValueError('Enter the exact sender address on the portal domain')
    with state_db() as db:
        db.execute('INSERT OR REPLACE INTO alerts VALUES (?,?,?)', (source, sender, int(enabled)))


def company_key(name):
    text = re.sub(r'[^a-z0-9]', '', (name or '').lower())
    return re.sub(r'(privatelimited|pvtltd|limited|incorporated|inc|ltd|llc|corp)$', '', text)


def board_matches_company(board, name):
    platform, url = board
    u = urlsplit(url)
    token = u.hostname.split('.')[0] if platform == 'Workday' else u.path.strip('/').split('/')[0]
    return bool(company_key(name) and company_key(token) == company_key(name))


def register_board(db, board, company_name, evidence):
    """Only register a board when its tenant agrees with the named employer."""
    if not board or board[0] not in ('Greenhouse', 'Lever', 'Workday') or not board_matches_company(board, company_name):
        return False
    platform, url = board
    source = db.scalar(select(CompanySource).where(CompanySource.source_url == url))
    if source:
        return False
    company = next((c for c in db.scalars(select(Company)).all() if company_key(c.name) == company_key(company_name)), None)
    if not company:
        company = Company(name=company_name[:255], career_url=url, ats_platform=platform,
            verification_status='CAREER_PAGE_FOUND', monitoring_enabled=True)
        db.add(company)
        db.flush()
        with state_db() as state:
            state.execute('INSERT OR IGNORE INTO companies VALUES (?,?,?)', (company_name, utcnow().isoformat(), evidence))
    db.add(CompanySource(company_id=company.id, source_url=url, source_type='ATS_PORTAL',
        ats_platform=platform, monitoring_enabled=True, extraction_status='PENDING',
        location_aliases=[], metadata_json={'discovered_from': evidence, 'identity': 'tenant name match'}))
    db.commit()
    return True


CITY_BOXES = {'Bengaluru': (12.80, 77.45, 13.15, 77.80), 'Chennai': (12.90, 80.10, 13.25, 80.35),
              'Coimbatore': (10.90, 76.85, 11.15, 77.10), 'Hyderabad': (17.25, 78.25, 17.60, 78.65),
              'Pune': (18.40, 73.70, 18.70, 74.05)}


async def discover_openstreetmap():
    """Find local IT company websites from public OSM tags, at most weekly."""
    if not due('openstreetmap', 168):
        return
    count = 0
    async with httpx.AsyncClient(timeout=45, headers={'User-Agent': 'CareerRadar/1.0 local job discovery'}) as client:
        for city, box in CITY_BOXES.items():
            if not location_match(city):
                continue
            bbox = ','.join(str(n) for n in box)
            query = f'[out:json][timeout:30];nwr["office"="it"]["name"]["website"]({bbox});out tags 100;'
            response = await client.post('https://overpass-api.de/api/interpreter', data={'data': query})
            response.raise_for_status()
            for element in response.json().get('elements', []):
                tags = element.get('tags') or {}
                name, website = tags.get('name'), tags.get('website')
                try:
                    u = urlsplit(website or '')
                    if not name or u.scheme != 'https' or not u.hostname or u.username or u.password:
                        continue
                    evidence = f"https://www.openstreetmap.org/{element['type']}/{element['id']}"
                    with state_db() as state:
                        cur = state.execute('INSERT OR IGNORE INTO company_candidates VALUES (?,?,?,?,?,?)',
                            (website, name[:255], city, evidence, 'PENDING', utcnow().isoformat()))
                        count += cur.rowcount
                except ValueError:
                    continue
            await asyncio.sleep(3)
    record_run('openstreetmap', 'SUCCESS', candidates=count)


async def register_local_candidates():
    if not due('local_candidates', 6):
        return
    from backend.app.services.company_outreach import public_url
    from careerradar_board_discovery import linked_boards
    with state_db() as state:
        candidates = [dict(r) for r in state.execute("SELECT * FROM company_candidates WHERE status='PENDING' ORDER BY found_at LIMIT 4")]
    registered = 0
    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
        for candidate in candidates:
            website = candidate['website']
            root = (urlsplit(website).hostname or '').lower().removeprefix('www.')
            status = 'NEEDS_REVIEW'
            try:
                url = website
                html = ''
                for _ in range(4):
                    if not await public_url(url, root):
                        break
                    async with client.stream('GET', url) as response:
                        if response.is_redirect:
                            url = urljoin(url, response.headers.get('location', ''))
                            continue
                        if response.status_code != 200:
                            break
                        data = bytearray()
                        async for chunk in response.aiter_bytes():
                            data.extend(chunk)
                            if len(data) > 1_000_000:
                                break
                        html = bytes(data).decode(response.encoding or 'utf-8', errors='replace')
                        break
                soup = BeautifulSoup(html, 'html.parser')
                visible = company_key(soup.title.get_text(' ', strip=True) if soup.title else '')
                key = company_key(candidate['name'])
                if key and len(key) >= 4 and key in visible:
                    boards = [b for b in linked_boards(html, url) if board_matches_company(b, candidate['name'])]
                    careers = []
                    for anchor in soup.select('a[href]'):
                        link = urljoin(url, anchor['href'])
                        if len(careers) >= 3:
                            break
                        if re.search(r'career|jobs|vacancies|openings', anchor.get_text(' ', strip=True) + ' ' + urlsplit(link).path, re.I) and await public_url(link, root):
                            careers.append(link)
                    career = boards[0][1] if boards else None
                    if not career:
                        for link in careers:
                            async with client.stream('GET', link) as response:
                                if response.status_code == 200:
                                    career = link
                                    break
                    if career:
                        with SessionLocal() as db:
                            existing = next((c for c in db.scalars(select(Company)).all() if company_key(c.name) == key), None)
                            if not existing:
                                platform = boards[0][0] if boards else None
                                company = Company(name=candidate['name'], city=candidate['city'], website=website,
                                    career_url=career, ats_platform=platform, verification_status='CAREER_PAGE_FOUND', monitoring_enabled=True)
                                db.add(company)
                                db.flush()
                                db.add(CompanySource(company_id=company.id, source_url=career,
                                    source_type='ATS_PORTAL' if platform else 'CAREER_PAGE', ats_platform=platform,
                                    location_aliases=[], monitoring_enabled=True, extraction_status='PENDING',
                                    metadata_json={'discovered_from': candidate['source'], 'website': website}))
                                db.commit()
                                with state_db() as state:
                                    state.execute('INSERT OR IGNORE INTO companies VALUES (?,?,?)', (candidate['name'], utcnow().isoformat(), candidate['source']))
                                registered += 1
                            status = 'REGISTERED' if not existing else 'EXISTING'
            except (httpx.HTTPError, ValueError, OSError):
                pass
            with state_db() as state:
                state.execute('UPDATE company_candidates SET status=? WHERE website=?', (status, website))
    record_run('local_candidates', 'SUCCESS', checked=len(candidates), registered=registered)


async def discover_remotive():
    """Remotive is a discovery hint. Collect actual jobs from the employer's ATS."""
    if not due('remotive', 6):
        return
    async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
        response = await client.get('https://remotive.com/api/remote-jobs', params={'category': 'software-dev'})
        response.raise_for_status()
        items = response.json().get('jobs') or []
        for item in items:
            title, company = item.get('title') or '', item.get('company_name') or ''
            location, url = item.get('candidate_required_location') or '', item.get('url') or ''
            u = urlsplit(url)
            if role_matches(title) and location_match('Remote ' + location) > 0 and company and u.scheme == 'https' and u.hostname in ('remotive.com', 'www.remotive.com'):
                put_hint(url, 'Remotive', company, title, location)
        record_run('remotive', 'SUCCESS', received=len(items))


async def resolve_hints():
    with state_db() as state:
        hints = [dict(r) for r in state.execute("SELECT * FROM hints WHERE status='PENDING' AND company <> '' ORDER BY found_at LIMIT 8")]
    async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
        for hint in hints:
            if not hint['company']:
                continue  # Portal alerts remain available for review.
            boards = []
            direct = canonical_board(hint['url'])
            if direct:
                boards.append(direct)
            elif hint['source'] == 'Remotive' and urlsplit(hint['url']).hostname in ('remotive.com', 'www.remotive.com'):
                try:
                    response = await client.get(hint['url'])
                    if response.status_code == 200:
                        for a in BeautifulSoup(response.text, 'html.parser').select('a[href]'):
                            board = canonical_board(urljoin(hint['url'], a['href']))
                            if board and board not in boards:
                                boards.append(board)
                except httpx.HTTPError:
                    pass
            registered = False
            with SessionLocal() as db:
                for board in boards:
                    if board_matches_company(board, hint['company']):
                        register_board(db, board, hint['company'], hint['url'])
                        registered = True
            with state_db() as state:
                state.execute('UPDATE hints SET status=? WHERE url=?', ('REGISTERED' if registered else 'NEEDS_REVIEW', hint['url']))


async def discover_registered_careers():
    """Find official career pages for known companies that lack registered sources."""
    if not due('career_discovery', 6):
        return
    with state_db() as state:
        recent = {r['url'] for r in state.execute('SELECT url FROM scans WHERE at > ?', ((utcnow()-timedelta(days=14)).isoformat(),))}
    with SessionLocal() as db:
        companies = db.scalars(select(Company).where(Company.monitoring_enabled.is_(True), Company.website.is_not(None),
            ~Company.career_sources.any()).order_by(Company.id)).all()
        candidates = [c for c in companies if c.website not in recent and (location_match(c.city) or not c.city)][:4]
        from backend.app.scraper.career_finder import find_career_page
        async with httpx.AsyncClient(timeout=18, follow_redirects=True) as client:
            for company in candidates:
                status = 'FAILED'
                try:
                    result = await asyncio.wait_for(find_career_page(client, company.website), timeout=60)
                    url = result.get('career_url')
                    if result.get('career_page_found') and url and urlsplit(url).scheme == 'https':
                        company.career_url = url
                        company.ats_platform = result.get('ats_platform')
                        company.verification_status = 'CAREER_PAGE_FOUND'
                        db.add(CompanySource(company_id=company.id, source_url=url, source_type='CAREER_PAGE',
                            ats_platform=result.get('ats_platform'), monitoring_enabled=True, location_aliases=[],
                            extraction_status='PENDING', metadata_json={'discovered_from': company.website}))
                        db.commit()
                        status = 'REGISTERED'
                    else:
                        status = 'NEEDS_REVIEW'
                except (httpx.HTTPError, TimeoutError, ValueError):
                    db.rollback()
                with state_db() as state:
                    state.execute('INSERT OR REPLACE INTO scans VALUES (?,?,?)', (company.website, utcnow().isoformat(), status))
    record_run('career_discovery', 'SUCCESS', checked=len(candidates))


async def collect_alerts():
    """Read only the exact senders explicitly enabled in the source settings."""
    enabled = [a for a in alert_settings() if a['enabled']]
    if not enabled or not due('portal_alerts', 3):
        return
    from backend.app.linkedin_intel.collector import (_load_authorized_token_payload, refresh_gmail_access_token,
        extract_gmail_message_bodies, GMAIL_MESSAGES_ENDPOINT)
    token = _load_authorized_token_payload()
    if not token:
        record_run('portal_alerts', 'GMAIL_NOT_CONNECTED')
        return
    async with httpx.AsyncClient(timeout=20) as client:
        access = await refresh_gmail_access_token(client, token)
        headers = {'Authorization': 'Bearer ' + access}
        for alert in enabled:
            response = await client.get(GMAIL_MESSAGES_ENDPOINT, headers=headers,
                params={'q': f"from:{alert['sender']} newer_than:7d", 'maxResults': 15})
            response.raise_for_status()
            for ref in response.json().get('messages') or []:
                detail = await client.get(GMAIL_MESSAGES_ENDPOINT + '/' + ref['id'], headers=headers, params={'format': 'full'})
                detail.raise_for_status()
                payload = detail.json().get('payload') or {}
                plain, html = extract_gmail_message_bodies(payload)
                links = [a.get('href') for a in BeautifulSoup(html or '', 'html.parser').select('a[href]')]
                links += re.findall(r'https://[^\s<>"\']+', plain or '')
                for link in links:
                    u = urlsplit(link or '')
                    domain = PORTALS[alert['source']]
                    if u.scheme == 'https' and (u.hostname == domain or (u.hostname or '').endswith('.' + domain)):
                        if re.search(r'job|internship|career|opportunit', u.path, re.I):
                            put_hint(link, alert['source'], '', 'Alert link for review', '')
                    elif canonical_board(link):
                        put_hint(link, alert['source'], '', 'Employer board for review', '')
    record_run('portal_alerts', 'SUCCESS', sources=len(enabled))


async def collect_linkedin_alerts():
    """Reuse the existing Gmail alert worker's stored LinkedIn opportunities."""
    with SessionLocal() as db:
        items = db.scalars(select(LinkedInOpportunity).order_by(LinkedInOpportunity.created_at.desc()).limit(100)).all()
        for item in items:
            if not role_matches(item.job_title):
                continue
            url = item.application_url or item.career_page_url
            if url and canonical_board(url):
                put_hint(url, 'LinkedIn', item.company_name or '', item.job_title, item.location or '')
    record_run('linkedin_alerts', 'SUCCESS', received=len(items))


async def fast_scan():
    if not COLLECTION_LOCK.acquire(blocking=False):
        return
    try:
        from careerradar_probe_limits import host_limited
        with state_db() as state:
            previous = {r['url']: dict(r) for r in state.execute('SELECT * FROM scans')}
        with SessionLocal() as db:
            engine = ATSCollectionEngine()
            boards = []
            for source in engine.load_boards(db):
                board = canonical_board(source['board_url'])
                if board and board[0] in ('Greenhouse', 'Lever', 'Workday') and source.get('company_id'):
                    last = previous.get(board[1])
                    delay = timedelta(hours=6) if last and last['status'] not in ('SUCCESS', 'ACTIVE', 'NO_OPEN_ROLES') else timedelta(minutes=15)
                    if not host_limited(board[1]) and (not last or utcnow() - datetime.fromisoformat(last['at']) >= delay):
                        boards.append((last['at'] if last else '', source, board))
            boards.sort(key=lambda x: x[0])
            seen, checked, saved = set(), 0, 0
            for _, source, board in boards:
                if board[1] in seen:
                    continue
                seen.add(board[1])
                try:
                    result = await asyncio.wait_for(engine.collect_board({'company': source['company'], 'company_id': source['company_id'],
                        'ats_platform': board[0], 'board_url': board[1]}, resolve_embedded_url=False), timeout=45)
                except TimeoutError:
                    result = {'status': 'TIMEOUT', 'jobs': []}
                jobs = [j for j in result.get('jobs', []) if role_matches(j.get('job_title')) and location_match(j.get('location'))]
                if jobs:
                    summary = await persist_collected_jobs(db, jobs, scan_type='SMART_BOARD_SCAN', verify_live_urls=False,
                        queue_notifications=False, record_scan_history=False)
                    saved += summary.get('new_jobs_saved', 0)
                with state_db() as state:
                    state.execute('INSERT OR REPLACE INTO scans VALUES (?,?,?)', (board[1], utcnow().isoformat(), result.get('status', 'UNKNOWN')))
                checked += 1
                if checked >= 5:
                    break
                await asyncio.sleep(1)
            record_run('fast_scan', 'SUCCESS', checked=checked, new_jobs=saved)
    finally:
        COLLECTION_LOCK.release()


async def verify_matches():
    from backend.app.verification.service import verify_job_record
    from backend.app.services.notification_service import queue_job_notification
    from backend.app.services.agent_settings import load_settings
    profile = load_candidate_profile()
    recipient = load_settings().report_recipient or profile.get('email')
    with state_db() as state:
        previous = {r['url']: r['at'] for r in state.execute("SELECT * FROM scans WHERE url LIKE 'job:%'")}
    with SessionLocal() as db:
        jobs = db.scalars(select(Job).where(Job.is_expired.is_(False), Job.is_duplicate.is_(False),
            Job.candidate_eligibility == 'ELIGIBLE').options(selectinload(Job.company), selectinload(Job.skills))
            .order_by(Job.first_discovered_at.desc())).all()
        candidates = [j for j in jobs if role_matches(j.job_title) and location_match(j.location)
                      and (not previous.get('job:' + j.record_id) or
                           utcnow() - datetime.fromisoformat(previous['job:' + j.record_id]) >= timedelta(days=1))]
        checked, verified = 0, 0
        for job in candidates[:5]:
            result = await verify_job_record(db, job, live_check=True, persist=True)
            checked += 1
            with state_db() as state:
                state.execute('INSERT OR REPLACE INTO scans VALUES (?,?,?)', ('job:' + job.record_id, utcnow().isoformat(), result['verification_status']))
            if result['verification_status'] == 'VERIFIED' and not job.is_duplicate:
                verified += 1
                score = job_score(db, job, profile)
                if score['category'] == 'High Match' and recipient:
                    queue_job_notification(db, job, recipient_email=recipient)
                    db.commit()
        record_run('verification', 'SUCCESS', checked=checked, verified=verified)


async def smart_cycle():
    for key, action in [('fast_scan', fast_scan), ('verification', verify_matches), ('remotive', discover_remotive),
                        ('openstreetmap', discover_openstreetmap), ('local_candidates', register_local_candidates),
                        ('linkedin_alerts', collect_linkedin_alerts), ('resolve', resolve_hints),
                        ('careers', discover_registered_careers), ('alerts', collect_alerts)]:
        try:
            await action()
        except Exception as exc:
            record_run(key + '_error', type(exc).__name__)
            if key in ('remotive', 'careers', 'alerts'):
                record_run({'careers': 'career_discovery', 'alerts': 'portal_alerts'}.get(key, key), 'FAILED')
            if key == 'linkedin_alerts':
                record_run(key, 'FAILED')
            if key in ('openstreetmap', 'local_candidates'):
                record_run(key, 'FAILED')


def dashboard():
    cutoff = utcnow() - timedelta(days=1)
    profile = load_candidate_profile()
    with SessionLocal() as db:
        recent = db.scalars(select(Job).where(Job.is_expired.is_(False), Job.is_duplicate.is_(False))
            .options(selectinload(Job.company), selectinload(Job.skills)).order_by(Job.first_discovered_at.desc()).limit(1000)).all()
        verified = db.scalar(select(func.count(func.distinct(VerificationHistory.target_id))).where(
            VerificationHistory.target_type == 'JOB', VerificationHistory.verification_status == 'VERIFIED',
            VerificationHistory.application_availability == 'DIRECT_APPLICATION_OPEN', VerificationHistory.checked_at >= cutoff)) or 0
        counts = dict(db.execute(select(JobApplication.status, func.count()).group_by(JobApplication.status)).all())
        best = []
        for job in recent:
            if not role_matches(job.job_title) or job.candidate_eligibility != 'ELIGIBLE':
                continue
            score = job_score(db, job, profile)
            if score['verified'] and location_match(job.location):
                best.append({'job_id': job.record_id, 'title': job.job_title, 'company': job.company.name,
                    'location': job.location, 'score': score['total'], 'url': score.get('application_url')})
        new_jobs = db.scalar(select(func.count()).select_from(Job).where(Job.is_duplicate.is_(False), Job.first_discovered_at >= cutoff)) or 0
    with state_db() as state:
        companies = state.execute('SELECT count(*) FROM companies WHERE found_at >= ?', (cutoff.isoformat(),)).fetchone()[0]
        hints = [dict(r) for r in state.execute("SELECT * FROM hints WHERE status='NEEDS_REVIEW' OR (company='' AND status='PENDING') ORDER BY found_at DESC LIMIT 30")]
        local = [dict(r) for r in state.execute("SELECT * FROM company_candidates WHERE status='NEEDS_REVIEW' ORDER BY found_at DESC LIMIT 20")]
    from backend.app.services.company_outreach import list_drafts
    followups = sum(bool(d.get('follow_body') and not d.get('follow_sent_at') and d['status'] == 'SENT') for d in list_drafts())
    return {'new_companies_24h': companies, 'new_jobs_24h': new_jobs, 'verified_in_24h': verified,
        'applications': counts, 'best_matches': sorted(best, key=lambda r: r['score'], reverse=True)[:10],
        'followups_due': followups, 'source_runs': {key: get_state(key) for key in ('remotive', 'openstreetmap', 'local_candidates', 'career_discovery', 'fast_scan', 'verification', 'linkedin_alerts', 'portal_alerts')},
        'alert_settings': alert_settings(), 'review_hints': hints, 'local_candidates': local, 'preferences': preferences()}
