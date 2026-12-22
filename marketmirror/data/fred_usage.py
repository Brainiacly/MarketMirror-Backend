# /marketmirror/data/fred_usage.py
"""Counts FRED requests per day so the Data updates page can show how hard the key is being used."""
import json
from datetime import datetime, timezone

from marketmirror.core.config import ROOT

DAILY_NOTICE = 500


def path():
    return ROOT / 'runtime' / 'quality' / 'fred-usage.json'


def today():
    return datetime.now(timezone.utc).date().isoformat()


def load():
    try:
        data = json.loads(path().read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def count(n=1):
    data = load()
    day = today()
    data = {k: v for k, v in data.items() if k >= day[:8]} if data else {}
    data[day] = int(data.get(day, 0)) + n
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix('.tmp')
    tmp.write_text(json.dumps(data), encoding='utf-8')
    tmp.replace(target)
    return data[day]


def used_today():
    return int(load().get(today(), 0))


def summary():
    used = used_today()
    note = ' That is a lot for one day; avoid repeated downloads.' if used >= DAILY_NOTICE else ''
    return f'FRED requests today: {used}.{note}'
