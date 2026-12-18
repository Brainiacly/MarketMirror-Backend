# /marketmirror/operations/notices.py
"""Table 11 maintenance notices: shown to users at least three days before a planned interruption."""
from datetime import datetime, timedelta
from sqlalchemy import select, insert, update
from marketmirror.database.schema import maintenance_notices as table
from marketmirror.database.repository import now

LEAD_TIME = timedelta(days=3)
MAX_WINDOW = timedelta(hours=24)


def parse(value):
    """Accept an HTML datetime-local value in UTC (YYYY-MM-DDTHH:MM)."""
    try:
        return datetime.fromisoformat(str(value).strip()).replace(tzinfo=None, second=0, microsecond=0)
    except ValueError:
        raise ValueError('Enter the start and end as UTC date and time.') from None


def schedule(repo, starts_at, ends_at, message, username):
    starts, ends = parse(starts_at), parse(ends_at)
    message = ' '.join(str(message or '').split())
    if starts < now() + LEAD_TIME:
        raise ValueError('Schedule maintenance at least three days ahead so users see the notice in time.')
    if not starts < ends <= starts + MAX_WINDOW:
        raise ValueError('The maintenance window must end after it starts and last no more than 24 hours.')
    if not 1 <= len(message) <= 500:
        raise ValueError('Enter a notice of 1 to 500 characters.')
    with repo.engine.begin() as c:
        ident = c.execute(insert(table).values(starts_at=starts, ends_at=ends, message=message, created_at=now(), created_by=username)).inserted_primary_key[0]
    repo.event('admin', f'Maintenance notice scheduled for {starts:%Y-%m-%d %H:%M} UTC')
    return ident


def cancel(repo, ident):
    with repo.engine.begin() as c:
        changed = c.execute(update(table).where(table.c.id == ident, table.c.cancelled_at.is_(None)).values(cancelled_at=now())).rowcount
    if changed != 1:
        raise ValueError('That notice is already cancelled or does not exist.')
    repo.event('admin', 'Maintenance notice cancelled')


def upcoming(repo):
    """Notices that have not ended or been cancelled, soonest first."""
    if not hasattr(repo, 'engine'):
        return []
    rows = repo.rows(select(table).where(table.c.cancelled_at.is_(None), table.c.ends_at > now()).order_by(table.c.starts_at))
    return [dict(id=r['id'], starts_at=r['starts_at'].strftime('%Y-%m-%dT%H:%MZ'), ends_at=r['ends_at'].strftime('%Y-%m-%dT%H:%MZ'), message=r['message'], active=r['starts_at'] <= now()) for r in rows]
