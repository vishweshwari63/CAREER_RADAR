"""Shared software search preferences and location matching."""
from functools import lru_cache
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[3]
PATH = ROOT / 'data' / 'job_search_preferences.json'
DEFAULT_ROLES = ['Junior Software Engineer', 'Associate Software Engineer', 'Graduate Engineer Trainee',
    'Junior Full Stack Developer', 'React Developer', 'Python Developer', 'Java Developer',
    'Backend Developer', 'Frontend Developer', 'Software Developer Intern', 'Software Developer',
    'Software Engineer', 'Full Stack Engineer']
DEFAULT_CITIES = ['Bengaluru', 'Chennai', 'Coimbatore', 'Hyderabad', 'Pune', 'Remote India']
ALIASES = {'bengaluru': ('bengaluru', 'bangalore', 'bengaluru urban'), 'hyderabad': ('hyderabad', 'secunderabad'),
           'chennai': ('chennai', 'madras'), 'coimbatore': ('coimbatore', 'kovai'), 'pune': ('pune', 'pimpri')}
SENIOR = re.compile(r'\b(senior|sr\.?|staff|principal|lead|architect|manager|director|head|iii|iv)\b', re.I)


@lru_cache(maxsize=2)
def _preferences(stamp):
    try:
        data = json.loads(PATH.read_text(encoding='utf-8')) if PATH.exists() else {}
    except (ValueError, OSError):
        data = {}
    return {'roles': data.get('roles') or DEFAULT_ROLES, 'locations': data.get('locations') or DEFAULT_CITIES}


def preferences():
    try:
        stamp = PATH.stat().st_mtime_ns
    except OSError:
        stamp = 0
    return _preferences(stamp)


def save_preferences(roles, locations):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=PATH.parent, delete=False) as stream:
        temp = Path(stream.name)
        json.dump({'roles': roles, 'locations': locations}, stream, indent=2)
    try:
        temp.replace(PATH)
    finally:
        temp.unlink(missing_ok=True)
    _preferences.cache_clear()
    return preferences()


def words(value):
    return ' '.join(re.findall(r'[a-z0-9]+', (value or '').lower().replace('full-stack', 'full stack')
                              .replace('front-end', 'frontend').replace('back-end', 'backend')))


def role_matches(title):
    if SENIOR.search(title or ''):
        return False
    normalized = ' ' + words(title) + ' '
    for role in preferences()['roles']:
        if words(role) == 'graduate engineer trainee':
            if ' graduate engineer trainee ' in normalized:
                return True
            continue
        phrase = re.sub(r'\b(junior|associate|graduate|intern|trainee)\b', '', words(role))
        phrase = ' '.join(phrase.split())
        if phrase and (' ' + phrase + ' ') in normalized:
            return True
    return False


def location_match(location):
    text = (location or '').casefold()
    if not text:
        return 0.0
    for city in preferences()['locations']:
        key = city.casefold().strip()
        if key.startswith('remote'):
            if 'remote' in text and any(s in text for s in ('india', 'worldwide', 'anywhere', 'global')):
                return 1.0
            if text.strip() in ('remote', 'remote work', 'remote - flexible'):
                return 0.5  # Geographic eligibility needs confirmation.
        elif any(alias in text for alias in ALIASES.get(key, (key,))):
            return 1.0
    return 0.0
