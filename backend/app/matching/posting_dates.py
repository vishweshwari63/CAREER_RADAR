"""Normalize dates supplied by an employer feed without inventing missing dates."""
from datetime import datetime, timedelta, timezone
from contextlib import closing
from functools import lru_cache
from pathlib import Path
import re
import sqlite3
import logging

DATE_STORE = Path(__file__).resolve().parents[3] / 'data' / 'job_posting_dates.sqlite3'


def normalize_posted_date(value, observed_at=None):
    if value is None or value == '':
        return None
    now = observed_at or datetime.now(timezone.utc)
    raw = str(value).strip()
    try:
        if raw.isdigit() and len(raw) in (10, 13):
            date = datetime.fromtimestamp(int(raw) / (1000 if len(raw) == 13 else 1), timezone.utc)
        else:
            date = datetime.fromisoformat(raw.replace('Z', '+00:00'))
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
        return date.astimezone(timezone.utc).isoformat() if date <= now + timedelta(days=1) else None
    except (ValueError, OverflowError, OSError):
        pass
    text = raw.lower()
    if re.search(r'\b(today|just posted)\b', text):
        return now.isoformat()
    if 'yesterday' in text:
        return (now - timedelta(days=1)).isoformat()
    match = re.search(r'\b(\d+)(\+)?\s+(day|week|month)s?\s+ago\b', text)
    if match:
        amount = int(match[1]) + bool(match[2])
        factor = {'day': 1, 'week': 7, 'month': 30}[match[3]]
        return (now - timedelta(days=min(amount * factor, 3650))).isoformat()
    return None


def save_posted_dates(pairs):
    rows = [(key, date) for key, value in pairs.items() if (date := normalize_posted_date(value))]
    if not rows:
        return
    DATE_STORE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(DATE_STORE, timeout=10)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS dates (job_id TEXT PRIMARY KEY, posted_at TEXT NOT NULL)')
            # Relative dates are anchored to the first time the source reported them.
            db.executemany('INSERT OR IGNORE INTO dates VALUES (?,?)', rows)
    except sqlite3.Error:
        logging.getLogger(__name__).warning('Could not save posting dates')


@lru_cache(maxsize=2)
def _dates(stamp):
    if not stamp:
        return {}
    with closing(sqlite3.connect(f'{DATE_STORE.as_uri()}?mode=ro', uri=True)) as db:
        return dict(db.execute('SELECT job_id, posted_at FROM dates'))


def get_posted_date(job_id):
    try:
        stamp = DATE_STORE.stat().st_mtime_ns
    except OSError:
        stamp = 0
    return _dates(stamp).get(job_id)
