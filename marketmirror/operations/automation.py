# /marketmirror/operations/automation.py
"""Persistent administrator policy and scheduler state, separate from training artifacts."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from marketmirror.database import settings_store

DEFAULTS = {'download': True, 'train': True, 'month_day': 20, 'refresh_hour': 0, 'test_weekday': 6, 'test_hour': 0}
STARTUP_DELAY = timedelta(minutes=15)
EMPTY_DATABASE_DELAY = timedelta(minutes=1)  # no market data yet: load soon after startup


def utcnow():
    return datetime.now(timezone.utc)


def load(repo, key):
    """A setting in the shape its page uses, read from its own columns."""
    with repo.engine.begin() as connection:
        return settings_store.load(connection, key) or {}


def save(repo, key, payload):
    with repo.engine.begin() as connection:
        settings_store.save(connection, key, payload)


ZONE = 'America/Los_Angeles'


def zone_of(name):
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(name or ZONE)
    except Exception:
        return ZoneInfo('UTC')


def policy(repo):
    """The schedule. Hours are in the site's time zone (time_zone), which the scheduler converts to UTC for each date, so a slot keeps its local hour across daylight saving changes."""
    saved=load(repo,'policy')
    return DEFAULTS | {'time_zone': ZONE} | {k:v for k,v in saved.items() if k in DEFAULTS or k=='time_zone'}


def local_slot(settings, current, day=None, hour=None):
    """current (UTC) seen in the site's time zone, moved to the given day and hour there."""
    local=current.astimezone(zone_of(settings.get('time_zone')))
    return local.replace(day=local.day if day is None else day,hour=settings['refresh_hour'] if hour is None else hour,minute=0,second=0,microsecond=0)


def save_policy(repo, data):
    value={'download':data.get('download')=='1','train':data.get('train')=='1'}
    for key,lo,hi in [('month_day',1,28),('refresh_hour',0,23),('test_weekday',0,6),('test_hour',0,23)]:
        try:n=int(data.get(key,DEFAULTS[key]))
        except (TypeError,ValueError):raise ValueError('Invalid maintenance schedule') from None
        if not lo<=n<=hi:raise ValueError(f'{key} must be {lo}–{hi}')
        value[key]=n
    value['time_zone']=data.get('time_zone') or policy(repo)['time_zone']
    from zoneinfo import ZoneInfo
    try:ZoneInfo(value['time_zone'])
    except Exception:raise ValueError('Choose a time zone from the list') from None
    save(repo,'policy',value);return value


def due_at(settings,state,ready_at):
    if not settings['download']:return None
    slot=local_slot(settings,utcnow(),settings['month_day'])
    checked=datetime.fromisoformat(state['checked_at']) if state.get('checked_at') else None
    if checked and checked.tzinfo is None:checked=checked.replace(tzinfo=timezone.utc)
    if checked and checked>=slot:
        slot=slot.replace(year=slot.year+(slot.month==12),month=slot.month%12+1)
    return max(slot.astimezone(timezone.utc),ready_at+STARTUP_DELAY)


def weekly_slot(settings,current):
    local=current.astimezone(zone_of(settings.get('time_zone')))
    slot=(local-timedelta(days=(local.weekday()-settings['test_weekday'])%7)).replace(hour=settings['test_hour'],minute=0,second=0,microsecond=0)
    return (slot if local>=slot else slot-timedelta(days=7)).astimezone(timezone.utc)

def fingerprint(repo, features):
    # Hash actual verified selected observations, not provider download timestamps. A provider may change its raw file without changing any training observations.
    _, rows = repo.snapshot()
    selected = sorted((r['source'], r['month'], r['value']) for r in rows if r['source'] in features)
    return hashlib.sha256(json.dumps(selected, separators=(',', ':')).encode()).hexdigest()
