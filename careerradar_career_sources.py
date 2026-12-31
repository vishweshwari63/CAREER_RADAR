"""Collect registered career pages and persist deduplicated, live-checked jobs."""
import asyncio
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import logging
import re
from urllib.parse import urljoin, urlsplit, urldefrag

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select, or_
from backend.app.models.models import CompanySource, Company
from backend.app.scraper.ats_collection_engine import ATSCollectionEngine, SUPPORTED_ATS_PLATFORMS
from backend.app.scraper.ats_detector import detect_ats_platform
from backend.app.scraper.source_extractors import matches_city_filter, NO_VACANCY_RE
from backend.app.services.ats_persistence import persist_collected_jobs
from careerradar_probe_limits import host_limited, record_limit
from careerradar_board_discovery import linked_boards, canonical_board, fetch_ashby
from careerradar_retry_links import retry_restricted_links
from backend.app.scraper.spa_renderer import SpaBrowserSession, needs_spa_fallback

JOB_PATH = re.compile(r'/(?:jobs?(?:[-_]details?)?|positions?|vacanc(?:y|ies)|openings?|requisitions?)/[^/?#]+', re.I)
ROLE = re.compile(r'\b(engineer|developer|analyst|designer|manager|scientist|intern|trainee|architect|specialist|consultant|associate|lead|director|recruiter|administrator)\b', re.I)
DETAIL = re.compile(r'\b(responsibilities|requirements|qualifications|job description|about the role|what you will do|what you’ll do)\b', re.I)
APPLY = re.compile(r'\bapply(?: now| for this job| for this position)?\b', re.I)
CLOSED = re.compile(r'no longer accepting applications|position (?:has been|is) filled|job (?:is )?no longer available', re.I)
LISTING = re.compile(r'\b(?:open positions|open roles|current openings|job openings|search jobs|explore jobs|find a job|job listings|career opportunities|job opportunities|all jobs|vacancies|view jobs|view openings)\b', re.I)

def same_host(a, b):
    return (a or '').lower().removeprefix('www.') == (b or '').lower().removeprefix('www.')

def microdata_jobs(html, page_url, source):
    soup = BeautifulSoup(html or '', 'html.parser')
    items = []
    for node in soup.select('[itemtype*="schema.org/JobPosting"]'):
        def prop(name):
            el = node.select_one('[itemprop="' + name + '"]')
            return (el.get('content') or el.get('href') or el.get_text(' ', strip=True)) if el else None
        city = prop('addressLocality')
        items.append({'@type': 'JobPosting', 'title': prop('title'), 'url': prop('url') or page_url,
                      'description': prop('description'), 'validThrough': prop('validThrough'),
                      'jobLocation': {'address': {'addressLocality': city}} if city else []})
    if not items: return []
    encoded = json.dumps(items).replace('<', '\\u003c')
    return jsonld_jobs('<script type="application/ld+json">' + encoded + '</script>', page_url, source)

def job_detail_url(url):
    path = urlsplit(url).path
    return bool(JOB_PATH.search(path) or (re.search(r'career|job|position|vacanc|opening', path, re.I)
        and ROLE.search(path.rsplit('/', 1)[-1].replace('-', ' ').replace('_', ' '))))
log = logging.getLogger('careerradar.career_sources')

def postings(value):
    if isinstance(value, list):
        for item in value:
            yield from postings(item)
    elif isinstance(value, dict):
        types = value.get('@type') or []
        if isinstance(types, str): types = [types]
        if 'JobPosting' in types:
            yield value
        for key in ('@graph', 'itemListElement', 'item', 'mainEntity'):
            if key in value: yield from postings(value[key])

def jsonld_jobs(html, page_url, source):
    soup = BeautifulSoup(html or '', 'html.parser')
    result = []
    host = urlsplit(source.source_url).hostname
    for script in soup.select('script[type="application/ld+json"]'):
        try: data = json.loads(script.string or script.get_text())
        except (ValueError, TypeError): continue
        for item in postings(data):
            title = item.get('title')
            raw_url = item.get('url') or page_url
            if not isinstance(title, str) or not isinstance(raw_url, str): continue
            url = urldefrag(urljoin(page_url, raw_url))[0]
            u = urlsplit(url)
            if u.scheme != 'https' or not same_host(u.hostname, host) or not job_detail_url(url): continue
            expires = item.get('validThrough')
            if expires:
                try:
                    end = datetime.fromisoformat(str(expires).replace('Z', '+00:00'))
                    if end.tzinfo is None: end = end.replace(tzinfo=timezone.utc)
                    if end < datetime.now(timezone.utc): continue
                except ValueError: pass
            locations = item.get('jobLocation') or []
            if isinstance(locations, dict): locations = [locations]
            cities = []
            for loc in locations:
                if isinstance(loc, dict) and isinstance(loc.get('address'), dict):
                    city = loc['address'].get('addressLocality')
                    if city: cities.append(str(city))
            location = ', '.join(cities)
            allowed = [x.casefold() for x in [source.location_filter, *(source.location_aliases or [])] if x]
            if allowed and not any(x in location.casefold() for x in allowed): continue
            description = BeautifulSoup(str(item.get('description') or ''), 'html.parser').get_text(' ', strip=True)
            result.append({'job_title': title.strip(), 'description': description, 'location': location,
                           'job_url': url, 'application_url': url, 'posted_date': item.get('datePosted'),
                           'board_url': source.source_url, 'company_id': source.company_id, 'source_type': 'CAREER_PAGE'})
    return result

def html_detail_job(html, page_url, source):
    """Extract only a specific role page with a heading, details and an apply control."""
    if not job_detail_url(page_url): return []
    soup = BeautifulSoup(html or '', 'html.parser')
    heading = soup.find('h1')
    title = heading.get_text(' ', strip=True) if heading else ''
    main = soup.find('main') or soup.find('article') or soup.body
    if not main or not title or len(title) > 160 or not ROLE.search(title): return []
    text = main.get_text(' ', strip=True)
    if len(text) < 200 or not DETAIL.search(text) or not APPLY.search(text) or CLOSED.search(text): return []
    allowed = [x.casefold() for x in [source.location_filter, *(source.location_aliases or [])] if x]
    if allowed and not any(x in text.casefold() for x in allowed): return []
    controls = [a for a in main.select('a[href], button, input[type=submit]')
                if APPLY.search(a.get_text(' ', strip=True) or a.get('value') or '')]
    if not controls: return []
    return [{'job_title': title, 'description': text[:15000], 'location': source.location_filter or '',
             'job_url': page_url, 'application_url': page_url, 'board_url': source.source_url,
             'company_id': source.company_id, 'source_type': 'CAREER_PAGE'}]

async def custom_scan(client, source, browser=None, boards=None):
    url = source.source_url
    host = urlsplit(url).hostname
    if urlsplit(url).scheme != 'https' or not host:
        return 'NEEDS_REVIEW', [], 'Source must be a public HTTPS career page'
    if host == 'careers.aptean.com':
        jobs, seen = [], set()
        for page in range(1, 31):
            response = await client.get('https://careers.aptean.com/api/jobs', params={'page': page, 'limit': 100})
            if response.status_code == 429: record_limit(str(response.url), response.headers.get('Retry-After'))
            if response.status_code != 200:
                return ('PARTIAL' if jobs else 'EXTRACTION_FAILED'), jobs, f'Aptean API HTTP {response.status_code}'
            data = response.json()
            items = data.get('jobs') or []
            before = len(seen)
            for item in items:
                row = item.get('data') if isinstance(item, dict) else None
                if not isinstance(row, dict): continue
                job_url = row.get('canonical_url') or (row.get('meta_data') or {}).get('canonical_url')
                key = row.get('req_id') or job_url
                if not key or key in seen: continue
                seen.add(key)
                if not matches_city_filter(row.get('city'), city_filter=source.location_filter,
                                           location_aliases=source.location_aliases or []): continue
                if not row.get('title') or not (row.get('apply_url') or job_url): continue
                jobs.append({'job_title': row['title'], 'location': row.get('city'),
                    'description': BeautifulSoup(row.get('description') or '', 'html.parser').get_text(' ', strip=True),
                    'job_url': job_url, 'application_url': row.get('apply_url') or job_url,
                    'external_id': str(key), 'company_id': source.company_id, 'board_url': url, 'source_type': 'CAREER_PAGE'})
            total = data.get('totalCount')
            if not items or (isinstance(total, int) and len(seen) >= total) or (total is None and len(items) < 100):
                return ('ACTIVE' if jobs else 'NO_OPEN_ROLES'), jobs, None
            if len(seen) == before: break
            await asyncio.sleep(0.5)
        return 'PARTIAL', jobs, 'Aptean pagination did not complete'
    response = await client.get(url)
    if response.status_code == 429:
        record_limit(url, response.headers.get('Retry-After'))
        return 'RATE_LIMITED', [], 'HTTP 429'
    if response.status_code >= 400: return 'EXTRACTION_FAILED', [], f'HTTP {response.status_code}'
    if not same_host(urlsplit(str(response.url)).hostname, host) and not canonical_board(str(response.url)):
        return 'NEEDS_REVIEW', [], 'Career page redirected to another host'
    if boards is not None:
        boards.extend(b for b in linked_boards(response.text, str(response.url)) if b not in boards)
    if boards: return 'NEEDS_REVIEW', [], 'Linked public job board found'
    if not same_host(urlsplit(str(response.url)).hostname, host):
        return 'NEEDS_REVIEW', [], 'Career page redirected to another host'
    html = response.text
    soup = BeautifulSoup(html, 'html.parser')
    visible = soup.get_text(' ', strip=True)
    if re.search(r'just a moment|verify you are human|access denied|captcha', visible, re.I):
        return 'ACCESS_RESTRICTED', [], 'Access challenge on career page'
    if browser and ((needs_spa_fallback(html) and soup.select_one('script[src]')) or (soup.select_one('#root, #app, #__next, #__nuxt')
            and soup.select_one('script[src]') and not any(job_detail_url(urljoin(url, a.get('href','')))
                for a in soup.select('a[href]')))):
        rendered = await browser.render_page(url, expand_card_buttons=False)
        if rendered.get('status_code') == 429:
            record_limit(url)
            return 'RATE_LIMITED', [], 'Browser received HTTP 429'
        if rendered.get('ok') and same_host(urlsplit(rendered.get('final_url') or '').hostname, host):
            html = rendered['html']
            if boards is not None:
                boards.extend(b for b in linked_boards(html, rendered['final_url']) if b not in boards)
                if boards: return 'NEEDS_REVIEW', [], 'Linked public job board found'
    pages = [(html, str(response.url))]
    soup = BeautifulSoup(html, 'html.parser')
    listings = []
    for a in soup.select('a[href]'):
        label = a.get_text(' ', strip=True) or str(a.get('aria-label') or '')
        link = urldefrag(urljoin(str(response.url), a['href']))[0]
        u = urlsplit(link)
        if (LISTING.search(label) and u.scheme == 'https' and same_host(u.hostname, host)
                and link.rstrip('/') != str(response.url).rstrip('/') and link not in listings):
            listings.append(link)
    for link in listings[:3]:
        if host_limited(link): break
        try:
            listing = await client.get(link)
            if listing.status_code == 429:
                record_limit(link, listing.headers.get('Retry-After'))
                break
            if listing.status_code >= 400: continue
            final = str(listing.url)
            if not same_host(urlsplit(final).hostname, host) and not canonical_board(final): continue
            if boards is not None:
                boards.extend(b for b in linked_boards(listing.text, final) if b not in boards)
                if boards: return 'NEEDS_REVIEW', [], 'Linked public job board found'
            if same_host(urlsplit(final).hostname, host):
                pages.append((listing.text, final))
            await asyncio.sleep(0.3)
        except httpx.HTTPError: continue
    jobs = []
    for content, page_url in pages:
        jobs.extend(jsonld_jobs(content, page_url, source) + microdata_jobs(content, page_url, source))
    links = []
    for content, page_url in pages:
        for a in BeautifulSoup(content, 'html.parser').select('a[href]'):
            link = urldefrag(urljoin(page_url, a['href']))[0]
            u = urlsplit(link)
            if u.scheme == 'https' and same_host(u.hostname, host) and job_detail_url(link) and link not in links:
                links.append(link)
    failed = 0
    for link in links[:8]:
        if host_limited(link):
            failed += 1
            break
        try:
            detail = await client.get(link)
            if detail.status_code == 429: record_limit(link, detail.headers.get('Retry-After'))
            if detail.status_code >= 400 or not same_host(urlsplit(str(detail.url)).hostname, host):
                failed += 1
                continue
            extracted = jsonld_jobs(detail.text, str(detail.url), source) or microdata_jobs(detail.text, str(detail.url), source)
            jobs.extend(extracted or html_detail_job(detail.text, str(detail.url), source))
        except httpx.HTTPError: failed += 1
    jobs = list({j['application_url']: j for j in jobs}.values())
    if jobs:
        return ('PARTIAL' if failed or len(links) > 8 else 'ACTIVE'), jobs, ('Some linked pages were not checked' if failed or len(links) > 8 else None)
    if any(NO_VACANCY_RE.search(BeautifulSoup(content, 'html.parser').get_text(' ', strip=True)) for content, _ in pages):
        return 'NO_OPEN_ROLES', [], None
    return 'NEEDS_REVIEW', [], 'No structured job postings found in the checked pages'

async def scan_career_sources(db, retry_review=False, render_spa=True):
    now = datetime.now(timezone.utc)
    due = (CompanySource.extraction_status == 'NEEDS_REVIEW') if retry_review else or_(
        CompanySource.next_scheduled_scan.is_(None), CompanySource.next_scheduled_scan <= now)
    sources = db.scalars(select(CompanySource).where(CompanySource.monitoring_enabled.is_(True), due)).all()
    companies = {c.id: c for c in db.scalars(select(Company))}
    engine = ATSCollectionEngine()
    sem = asyncio.Semaphore(5)
    host_locks = {}
    async with (SpaBrowserSession(max_concurrent_pages=2, navigation_timeout_ms=15000, content_wait_ms=5000) as browser,
            httpx.AsyncClient(timeout=15, follow_redirects=True,
            headers={'User-Agent': 'CareerRadar/1.0 (public career-page monitoring)'}) as client):
        linked_updates = {}
        async def collect_board(src, platform, url):
            company = companies[src.company_id].name
            if platform == 'Ashby':
                return await fetch_ashby(client, company, url)
            board = {'company_id': src.company_id, 'company': company, 'ats_platform': platform, 'board_url': url}
            return await engine.collect_board(board, resolve_embedded_url=True)
        async def collect(src):
            async with sem:
                host = urlsplit(src.source_url).hostname
                lock = host_locks.setdefault(host, asyncio.Lock())
                async with lock:
                    try:
                        if host_limited(src.source_url): return src, 'RATE_LIMITED', [], 'Host rate limit cooldown'
                        direct = canonical_board(src.source_url)
                        if direct and direct[0] == 'Ashby':
                            r = await collect_board(src, *direct)
                            jobs = r.get('jobs') or []
                            for j in jobs:
                                j['company_id'] = src.company_id
                                j['board_url'] = direct[1]
                            if r['status'] == 'RATE_LIMITED': record_limit(direct[1])
                            return src, ('ACTIVE' if jobs else 'NO_OPEN_ROLES') if r['status'] == 'SUCCESS' else r['status'], jobs, None if r['status'] == 'SUCCESS' else r['status']
                        platform = src.ats_platform if src.ats_platform in SUPPORTED_ATS_PLATFORMS else detect_ats_platform(url=src.source_url)
                        if platform in SUPPORTED_ATS_PLATFORMS:
                            board = {'company_id': src.company_id, 'company': companies[src.company_id].name,
                                     'ats_platform': platform, 'board_url': src.source_url}
                            r = await engine.collect_board(board, resolve_embedded_url=True)
                            if r.get('status') == 'RATE_LIMITED':
                                record_limit(r.get('board_url') or src.source_url)
                            jobs = r.get('jobs') or []
                            for j in jobs: j['company_id'] = src.company_id
                            status = ('ACTIVE' if jobs else 'NO_OPEN_ROLES') if r['status'] == 'SUCCESS' else ('PARTIAL' if jobs else r['status'])
                            return src, status, jobs, None if status in ('ACTIVE','NO_OPEN_ROLES') else ('HTTP ' + str(r.get('http_status')) if r.get('http_status') else r['status'])
                        boards = []
                        status, jobs, reason = await custom_scan(client, src, browser=browser if render_spa else None, boards=boards)
                        for board_platform, board_url in boards:
                            if host_limited(board_url): continue
                            r = await collect_board(src, board_platform, board_url)
                            board_jobs = r.get('jobs') or []
                            if r.get('status') == 'RATE_LIMITED': record_limit(r.get('board_url') or board_url)
                            if r.get('status') != 'SUCCESS' or not board_jobs: continue
                            for j in board_jobs:
                                j['company_id'] = src.company_id
                                j['board_url'] = board_url
                            jobs.extend(board_jobs)
                            linked_updates.setdefault(src.id, []).append((board_platform, board_url, len(board_jobs)))
                        if jobs and boards:
                            status = 'ACTIVE' if len(linked_updates.get(src.id, [])) == len(boards) else 'PARTIAL'
                            reason = None if status == 'ACTIVE' else 'Some linked boards could not be collected'
                        return src, status, jobs, reason
                    except Exception as exc:
                        return src, 'EXTRACTION_FAILED', [], type(exc).__name__
                    finally:
                        await asyncio.sleep(0.25)
        statuses, total_jobs, new_jobs, duplicates = Counter(), 0, 0, 0
        for start in range(0, len(sources), 20):
            results = await asyncio.gather(*(collect(src) for src in sources[start:start+20]))
            jobs = [j for _, _, items, _ in results for j in items]
            # Do not infer closures from partial, filtered, or paginated source scans.
            saved = await persist_collected_jobs(db, jobs, board_results=None, scan_type='CAREER_PAGE_COLLECTION',
                verify_live_urls=True, queue_notifications=False) if jobs else {}
            total_jobs += len(jobs)
            new_jobs += saved.get('new_jobs_saved', 0)
            duplicates += saved.get('duplicates_skipped', 0)
            for src, status, items, reason in results:
                src.extraction_status = status
                src.last_discovered_job_count = len(items)
                src.failure_reason = reason
                src.next_scheduled_scan = now + timedelta(hours=3)
                if status in ('ACTIVE', 'NO_OPEN_ROLES'): src.last_successful_scan = now
                statuses[status] += 1
                for platform, url, count in linked_updates.get(src.id, []):
                    existing = db.scalar(select(CompanySource.id).where(CompanySource.company_id == src.company_id,
                        CompanySource.source_url == url))
                    if not existing:
                        db.add(CompanySource(company_id=src.company_id, source_url=url, source_type='ATS_BOARD',
                            ats_platform=platform, extraction_status='ACTIVE', last_discovered_job_count=count,
                            last_successful_scan=now, next_scheduled_scan=now+timedelta(hours=3), monitoring_enabled=True,
                            metadata_json={'discovered_from_source_id': src.id}))
                        db.flush()
            db.commit()
            log.info('Career sources scanned %s/%s, jobs %s, new %s', min(start+20, len(sources)), len(sources), total_jobs, new_jobs)
    retried = await retry_restricted_links(db) if not retry_review else {}
    return {'boards': len(sources), 'jobs': total_jobs, 'new_jobs': new_jobs, 'duplicates': duplicates, 'link_retries': retried,
            'statuses': dict(statuses), 'partial': any(s not in ('ACTIVE','NO_OPEN_ROLES') for s in statuses)}
