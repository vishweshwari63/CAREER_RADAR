"""Discover public job boards explicitly linked by an employer career page."""
import re
from urllib.parse import urlsplit, urljoin, parse_qs
from bs4 import BeautifulSoup
from backend.app.scraper.workday_adapter import WorkdayAdapter

TOKEN = re.compile(r'^[A-Za-z0-9_-]+$')
BOARD_LABEL = re.compile(r'career|jobs?|openings?|positions?|vacanc|opportunit|apply|hiring|join', re.I)

def canonical_board(url):
    try:
        u = urlsplit(url or '')
        if u.scheme != 'https' or u.username or u.password or u.port not in (None, 443): return None
        host = (u.hostname or '').lower()
        parts = [p for p in u.path.split('/') if p]
        if host in ('boards.greenhouse.io', 'job-boards.greenhouse.io'):
            token = (parse_qs(u.query).get('for') or [None])[0] if parts[:1] == ['embed'] else (parts[0] if parts else None)
            if token and TOKEN.fullmatch(token): return 'Greenhouse', 'https://boards.greenhouse.io/' + token
        if host == 'jobs.lever.co' and parts and TOKEN.fullmatch(parts[0]):
            return 'Lever', 'https://jobs.lever.co/' + parts[0]
        if host == 'jobs.ashbyhq.com' and parts and TOKEN.fullmatch(parts[0]):
            return 'Ashby', 'https://jobs.ashbyhq.com/' + parts[0]
        if re.fullmatch(r'[a-z0-9-]+(?:\.wd\d+)?\.myworkdayjobs\.com', host):
            board = WorkdayAdapter().parse_board_url(url)
            if board and TOKEN.fullmatch(board['site']):
                return 'Workday', f"https://{host}/" + ((board['locale'] + '/') if board['locale'] else '') + board['site']
    except ValueError: pass
    return None

def linked_boards(html, page_url):
    found = []
    direct = canonical_board(page_url)
    if direct: found.append(direct)
    soup = BeautifulSoup(html or '', 'html.parser')
    for el in soup.select('a[href], iframe[src]'):
        if el.name == 'a' and not BOARD_LABEL.search(el.get_text(' ', strip=True) + ' ' + str(el.get('aria-label') or '')):
            continue
        value = el.get('href') or el.get('src')
        board = canonical_board(urljoin(page_url, value)) if value else None
        if board and board not in found: found.append(board)
    return found[:3]

async def fetch_ashby(client, company, url):
    board = canonical_board(url)
    if not board or board[0] != 'Ashby': return {'status': 'INVALID_BOARD_URL', 'jobs': []}
    token = urlsplit(board[1]).path.strip('/')
    response = await client.get('https://api.ashbyhq.com/posting-api/job-board/' + token,
                                params={'includeCompensation': 'false'})
    if response.status_code == 429: return {'status': 'RATE_LIMITED', 'jobs': []}
    if response.status_code >= 400: return {'status': 'HTTP_ERROR', 'jobs': []}
    jobs = []
    for item in response.json().get('jobs') or []:
        if item.get('isListed') is not True or not item.get('title') or not item.get('jobUrl'): continue
        if urlsplit(item['jobUrl']).hostname != 'jobs.ashbyhq.com': continue
        jobs.append({'company': company, 'job_title': item['title'], 'location': item.get('location'),
                     'description': item.get('descriptionPlain'), 'job_url': item['jobUrl'],
                     'application_url': item.get('applyUrl') or item['jobUrl'], 'posted_date': item.get('publishedAt'),
                     'employment_type': item.get('employmentType'), 'source_platform': 'Ashby'})
    return {'status': 'SUCCESS', 'jobs': jobs}
