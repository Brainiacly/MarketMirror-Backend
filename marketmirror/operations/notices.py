# /marketmirror/operations/notices.py
"""Table 11 maintenance notices: shown to users at least three days before a planned interruption."""
from datetime import datetime, timedelta
from sqlalchemy import select, insert, update
from marketmirror.database.design import maintenance_notices as table, admins
from marketmirror.database.repository import now

LEAD_TIME = timedelta(days=3)
MAX_WINDOW = timedelta(hours=24)


def zone(repo):
    from marketmirror.operations import automation
    return automation.zone_of(automation.policy(repo).get('time_zone') if hasattr(repo, 'engine') else None)


def parse(value, tz=None):
    """An HTML datetime-local value (YYYY-MM-DDTHH:MM) in the site's time zone, returned as naive UTC."""
    from datetime import timezone as _tz
    try:
        moment = datetime.fromisoformat(str(value).strip()).replace(second=0, microsecond=0)
    except ValueError:
        raise ValueError('Enter the start and end as a date and time.') from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=tz or _tz.utc)
    return moment.astimezone(_tz.utc).replace(tzinfo=None)


def schedule(repo, starts_at, ends_at, message, username):
    tz = zone(repo)
    starts, ends = parse(starts_at, tz), parse(ends_at, tz)
    message = ' '.join(str(message or '').split())
    if starts < now() + LEAD_TIME:
        raise ValueError('Schedule maintenance at least three days ahead so users see the notice in time.')
    if not starts < ends <= starts + MAX_WINDOW:
        raise ValueError('The maintenance window must end after it starts and last no more than 24 hours.')
    if not 1 <= len(message) <= 500:
        raise ValueError('Enter a notice of 1 to 500 characters.')
    with repo.engine.begin() as c:
        by = c.execute(select(admins.c.admin_id).where(admins.c.username == username)).scalar_one_or_none()
        ident = c.execute(insert(table).values(starts_at=starts, ends_at=ends, message=message, created_at=now(), created_by=by)).inserted_primary_key[0]
    repo.event('admin', f'Maintenance notice scheduled for {starts:%Y-%m-%d %H:%M} UTC ({starts_at} {tz.key})')
    return ident


def cancel(repo, ident):
    with repo.engine.begin() as c:
        changed = c.execute(update(table).where(table.c.notice_id == ident, table.c.cancelled_at.is_(None)).values(cancelled_at=now())).rowcount
    if changed != 1:
        raise ValueError('That notice is already cancelled or does not exist.')
    repo.event('admin', 'Maintenance notice cancelled')


def upcoming(repo):
    """Notices that have not ended or been cancelled, soonest first."""
    if not hasattr(repo, 'engine'):
        return []
    rows = repo.rows(select(table).where(table.c.cancelled_at.is_(None), table.c.ends_at > now()).order_by(table.c.starts_at))
    return [dict(id=r['notice_id'], starts_at=r['starts_at'].strftime('%Y-%m-%dT%H:%MZ'), ends_at=r['ends_at'].strftime('%Y-%m-%dT%H:%MZ'), message=r['message'], active=r['starts_at'] <= now()) for r in rows]
