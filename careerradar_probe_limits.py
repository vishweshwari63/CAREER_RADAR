"""Respect HTTP rate limits across link probes in the current process."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import time
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

_until = {}
_file = Path(__file__).resolve().parent / 'data' / 'career_probe_cooldowns.json'

def _load():
    try:
        data = json.loads(_file.read_text(encoding='utf-8'))
        return {k: float(v) for k, v in data.items() if float(v) > time.time()}
    except (OSError, ValueError, TypeError): return {}

def host_limited(url):
    host = urlsplit(url or '').hostname
    return max(_until.get(host, 0), _load().get(host, 0)) > time.time()

def record_limit(url, retry_after=None):
    host = urlsplit(url or '').hostname
    if not host: return
    delay = 900.0
    if retry_after:
        try: delay = max(1.0, float(retry_after))
        except (ValueError, TypeError):
            try: delay = max(1.0, (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError): pass
    limits = _load()
    limits[host] = max(limits.get(host, 0), _until.get(host, 0), time.time() + delay)
    _until.update(limits)
    _file.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=_file.parent, delete=False) as stream:
        tmp = Path(stream.name)
        json.dump(limits, stream)
    try: tmp.replace(_file)
    finally: tmp.unlink(missing_ok=True)
