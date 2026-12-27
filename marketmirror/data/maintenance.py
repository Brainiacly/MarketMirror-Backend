# /marketmirror/data/maintenance.py
from pathlib import Path
import os, subprocess, shutil
from datetime import datetime,timezone
from marketmirror.core.config import ROOT
from marketmirror.data.providers import active_adapters,validate

from marketmirror.operations.backup_tools import backup

class DownloadCancelled(RuntimeError):
    pass


RECENT_HOURS=24


def recently_downloaded(repo,key,hours=RECENT_HOURS):
    """True when this source was downloaded successfully within the last `hours`, so a repeat click does not call the provider again."""
    from datetime import timedelta
    try:
        sources,_=repo.snapshot()
    except Exception:
        return False
    when=next((s.get('retrieved_at') for s in sources if s.get('key')==key),None)
    if not isinstance(when,datetime):return False
    return datetime.now(timezone.utc).replace(tzinfo=None)-when<timedelta(hours=hours)


def refresh(repo,providers=None,backup_fn=backup,progress=None,stop_requested=None,force=False,only=None):
    """Downloads, checks and loads each market source (or the ones in only). Sources downloaded in the last 24 hours are skipped unless force is set."""
    selected=[a for a in (providers if providers is not None else active_adapters()) if not only or a.key in only]
    for index,adapter in enumerate(selected,1):
        if stop_requested and stop_requested():raise DownloadCancelled('Download stopped safely; previously verified data retained')
        if progress is not None:progress(f'Source {index}/{len(selected)}')
        try:
            if not force and providers is None and recently_downloaded(repo,adapter.key):
                repo.event('skipped',f'{adapter.key}: downloaded in the last {RECENT_HOURS} hours; not requested again')
                if progress is not None:progress(f'SKIPPED {adapter.key}: downloaded in the last {RECENT_HOURS} hours (use Download now to force)')
                continue
            if progress is not None: progress(f"Checking {adapter.key}")
            raw=adapter.download(); rows=adapter.parse(raw); validate(rows,adapter.key,allow_gaps=True); record=adapter.record(raw)
            if stop_requested and stop_requested():raise DownloadCancelled("Download stopped safely before saving source")
            if progress is not None:
                import pandas as pd
                for region in sorted({r["region"] for r in rows}):
                    dates={r["month"] for r in rows if r["region"]==region}
                    missing=sorted(set(pd.period_range(min(dates),max(dates),freq="M").astype(str))-dates)
                    if missing:progress(f"Coverage {adapter.key} ({region}): {len(missing)} missing months — "+", ".join(missing))
            archive=ROOT/'runtime'/'raw'; archive.mkdir(parents=True,exist_ok=True); (archive/(record['sha256']+'.bin')).write_bytes(raw)
            sources,old=repo.snapshot(); previous=[r for r in old if r['source']==adapter.key]
            current={(r['region'],r['month']):r['value'] for r in rows}
            missing=[(r['region'],r['month']) for r in previous if (r['region'],r['month']) not in current]
            if missing:
                # Retain individually verified observations; source hash describes the latest raw file, not the merged series.
                if progress is not None:progress(f"PRESERVED {adapter.key}: {len(missing)} previously verified observations omitted by provider")
                rows=rows+[{'source':adapter.key,'region':r['region'],'month':r['month'],'value':r['value']} for r in previous if (r['region'],r['month']) not in current]
            revisions=sum(current[(r['region'],r['month'])]!=r['value'] for r in previous if (r['region'],r['month']) in current)
            if any(s['key']==adapter.key and s['sha256']==record['sha256'] for s in sources):
                repo.event('unchanged',f'{adapter.key}: checked; no new data')
                if hasattr(repo,'record_update'):repo.record_update(adapter.key,'unchanged','Checked; no new data',record.get('retrieved_at'),record['sha256'])
                if progress is not None: progress(f'UNCHANGED {adapter.key}')
                continue
            held=[]
            if revisions:
                limits=revision_limits(repo)
                suspicious=[r for r in previous if (r['region'],r['month']) in current and suspicious_revision(adapter.key,r['value'],current[(r['region'],r['month'])],limits)]
                if suspicious:
                    # FR-DATA-02: hold suspicious revisions for administrator review and keep the verified value in use; valid revisions in the same update load normally.
                    known=held_keys(repo,adapter.key);kept={(r['region'],r['month']):r['value'] for r in suspicious}
                    rows=[dict(row,value=kept[(row['region'],row['month'])]) if (row['region'],row['month']) in kept else row for row in rows]
                    held=[dict(source=adapter.key,region=r['region'],month=r['month'],old_value=r['value'],new_value=current[(r['region'],r['month'])]) for r in suspicious if (r['region'],r['month'],current[(r['region'],r['month'])]) not in known]
            # Every new value is checked against its range and the month before it; one that fails is held with the reason, never loaded.
            from marketmirror.data import guardrails
            had_values={(r['region'],r['month']):r['value'] for r in previous}
            fresh=[row for row in rows if (row['region'],row['month']) not in had_values]
            _,flagged=guardrails.screen(adapter.key,fresh,had_values)
            filled=[]
            if flagged and hasattr(repo,'engine'):
                rejected=backfill_keys(repo,adapter.key)
                skip={(r['region'],r['month']) for r,_ in flagged}
                rows=[row for row in rows if (row['region'],row['month']) not in skip]
                filled=[dict(source=adapter.key,region=r['region'],month=r['month'],value=r['value'],reason=why) for r,why in flagged if (r['region'],r['month'],r['value']) not in rejected]
            # A month filled in where the series had a gap waits in Held revisions instead of loading, unless the same value was rejected before.
            if previous and hasattr(repo,'engine'):
                span={}
                for r in previous:
                    lo,hi=span.get(r['region'],(r['month'],r['month']));span[r['region']]=(min(lo,r['month']),max(hi,r['month']))
                had={(r['region'],r['month']) for r in previous}
                gap=[row for row in rows if (row['region'],row['month']) not in had and row['region'] in span and span[row['region']][0]<row['month']<span[row['region']][1]]
                if gap:
                    rejected=backfill_keys(repo,adapter.key)
                    skip={(g['region'],g['month']) for g in gap}
                    rows=[row for row in rows if (row['region'],row['month']) not in skip]
                    filled+=[dict(source=adapter.key,region=g['region'],month=g['month'],value=g['value'],reason='Filled in a month that was missing') for g in gap if (g['region'],g['month'],g['value']) not in rejected]
            backup_fn(); repo.replace(record,rows); repo.event('loaded',f'{adapter.key}: downloaded, checked and loaded ({len(rows):,} observations)')
            if filled:
                hold_backfills(repo,filled)
                repo.event('review',f'{adapter.key}: {len(filled)} new values held for administrator review (filled-in months or failed checks)')
                if progress is not None:progress(f'REVIEW {adapter.key}: {len(filled)} new values held for administrator review')
            if held:
                hold(repo,held)
                repo.event('review',f'{adapter.key}: {len(held)} revisions exceed the revision limit and are held for administrator review; verified values retained')
                if progress is not None:progress(f'REVIEW {adapter.key}: {len(held)} revisions held for administrator review')
            if progress is not None: progress(f'LOADED {adapter.key}: {len(rows)} observations')
        except DownloadCancelled:
            raise
        except Exception as exc:
            detail=str(exc).replace('\r',' ').replace('\n',' ')[:300] or 'No additional details'
            repo.event('failed',f'{adapter.key}: {type(exc).__name__}: {detail}; retained verified data')
            if hasattr(repo,'record_update'):repo.record_update(adapter.key,'failed',f'{type(exc).__name__}: {detail}; earlier data kept')
            if progress is not None: progress(f'FAILED {adapter.key}: {type(exc).__name__}: {str(exc)[:250]}; retained verified data')




# Revisions larger than this share of the stored value (or 10 percentage points for stock returns) are suspicious and held for administrator review (FR-DATA-02).
REVISION_LIMIT = .5
STOCK_REVISION_LIMIT = .1
LIMITS_KEY = 'revision_limits'


def revision_limits(repo=None):
    """The hold limits an administrator set on Held revisions (FR-ADM-07), or the defaults: 50% of the old value, 10 points for stock returns."""
    limits = {'share': REVISION_LIMIT, 'stock_points': STOCK_REVISION_LIMIT}
    if repo is None:
        return limits
    try:
        from marketmirror.operations import automation
        saved = automation.load(repo, LIMITS_KEY) or {}
    except Exception:
        return limits
    for key in limits:
        value = saved.get(key)
        if isinstance(value, (int, float)) and value > 0:
            limits[key] = float(value)
    return limits


def save_revision_limits(repo, data):
    from marketmirror.operations import automation
    try:
        share = float(data.get('share_percent', REVISION_LIMIT * 100)) / 100
        points = float(data.get('stock_points', STOCK_REVISION_LIMIT * 100)) / 100
    except (TypeError, ValueError):
        raise ValueError('Hold limits must be numbers.') from None
    if not .01 <= share <= 5 or not .001 <= points <= 1:
        raise ValueError('Hold changes larger than 1% to 500% of the old value, and 0.1 to 100 points for stock returns.')
    automation.save(repo, LIMITS_KEY, {'share': round(share, 6), 'stock_points': round(points, 6)})
    return revision_limits(repo)


def suspicious_revision(key, old, new, limits=None):
    limits = limits or revision_limits()
    return abs(new - old) > max(abs(old) * limits['share'], limits['stock_points'] if key == 'stock' else 0)


def _held_query():
    """Held revisions in the shape the pages use: {'id', 'source', 'region', 'month', 'old_value', 'new_value', 'detected_at', 'status', ...}."""
    from sqlalchemy import select
    from marketmirror.database.design import observation_revisions as rev, market_series as ms, admins
    from marketmirror.database.read import CITY, LOCAL
    from sqlalchemy import case, literal
    return (select(rev.c.revision_id.label('id'), ms.c.code.label('source'), case((ms.c.code.in_(LOCAL), literal(CITY)), else_=literal('US')).label('region'),
                   rev.c.month, rev.c.old_value, rev.c.new_value, rev.c.detected_at, rev.c.outcome.label('status'), rev.c.decided_at,
                   admins.c.username.label('decided_by'))
            .join(ms, ms.c.series_id == rev.c.series_id).outerjoin(admins, admins.c.admin_id == rev.c.decided_by))


def held_keys(repo, source):
    """Pending or previously rejected revisions are not held again for the same value."""
    if not hasattr(repo, 'engine'):
        return set()
    q = _held_query().subquery()
    from sqlalchemy import select
    rows = repo.rows(select(q).where(q.c.source == source, q.c.status.in_(('pending', 'rejected'))))
    return {(r['region'], r['month'], r['new_value']) for r in rows}


def hold(repo, records):
    """Hold suspicious revisions for review. The verified value stays in the observation until an administrator accepts the new one."""
    from sqlalchemy import select, insert, func
    from marketmirror.database.design import observation_revisions as rev, market_series as ms, data_updates as du, observations as obs
    from marketmirror.database.repository import now
    with repo.engine.begin() as c:
        rows = []
        for r in records:
            sid = c.execute(select(ms.c.series_id).where(ms.c.code == r['source'])).scalar_one()
            update_id = c.execute(select(func.max(du.c.update_id)).where(du.c.source_id == r['source'], du.c.result == 'loaded')).scalar_one_or_none()
            if update_id is None or c.execute(select(obs.c.month).where(obs.c.series_id == sid, obs.c.month == r['month'])).first() is None:
                continue
            rows.append(dict(series_id=sid, month=r['month'], update_id=update_id, old_value=r['old_value'], new_value=r['new_value'],
                             detected_at=now(), outcome='pending'))
        if rows:
            c.execute(insert(rev), rows)


def _backfill_query():
    """Held filled-in months in the same shape as revisions; their ids are negative so one Accept/Reject form serves both."""
    from sqlalchemy import select, case, literal
    from marketmirror.database.design import held_backfills as hb, market_series as ms
    from marketmirror.database.read import CITY, LOCAL
    return (select((-hb.c.backfill_id).label('id'), ms.c.code.label('source'), case((ms.c.code.in_(LOCAL), literal(CITY)), else_=literal('US')).label('region'),
                   hb.c.month, hb.c.value.label('new_value'), hb.c.detected_at, hb.c.outcome.label('status'), hb.c.update_id, hb.c.series_id, hb.c.reason)
            .join(ms, ms.c.series_id == hb.c.series_id))


def backfill_keys(repo, source):
    """Filled-in months already waiting or rejected are not held again for the same value."""
    from sqlalchemy import select
    q = _backfill_query().subquery()
    return {(r['region'], r['month'], r['new_value']) for r in repo.rows(select(q).where(q.c.source == source, q.c.status.in_(('pending', 'rejected'))))}


def hold_backfills(repo, records):
    from sqlalchemy import select, insert, func
    from marketmirror.database.design import held_backfills as hb, market_series as ms, data_updates as du
    from marketmirror.database.repository import now
    with repo.engine.begin() as c:
        rows = []
        for r in records:
            sid = c.execute(select(ms.c.series_id).where(ms.c.code == r['source'])).scalar_one()
            update_id = c.execute(select(func.max(du.c.update_id)).where(du.c.source_id == r['source'], du.c.result == 'loaded')).scalar_one_or_none()
            rows.append(dict(series_id=sid, month=r['month'], value=float(r['value']), update_id=update_id, detected_at=now(), outcome='pending', reason=str(r.get('reason', ''))[:250]))
        if rows:
            c.execute(insert(hb), rows)


def pending_revisions(repo):
    """Everything waiting in Held revisions: large changes to past values (old_value set) and filled-in months (old_value None)."""
    from sqlalchemy import select
    q = _held_query().subquery()
    changes = repo.rows(select(q).where(q.c.status == 'pending').order_by(q.c.source, q.c.month))
    f = _backfill_query().subquery()
    filled = [dict(r, old_value=None, kind='filled') for r in repo.rows(select(f).where(f.c.status == 'pending').order_by(f.c.source, f.c.month))]
    return [dict(r, kind='revision') for r in changes] + filled


def decide(repo, ident, accept, username, backup_fn=None):
    """FR-ADM-06: accepting updates the observation and keeps its previous value in the revision; rejecting keeps the verified observation."""
    from sqlalchemy import select, update, insert
    from marketmirror.database.design import observation_revisions as rev, observations, admins, held_backfills as hb
    from marketmirror.database.repository import now
    if accept:
        (backup_fn or backup)()
    if ident < 0:
        # A filled-in month: Accept adds it to the data; Reject leaves the gap (filled in by estimate) and the same value is not held again.
        with repo.engine.begin() as c:
            found = c.execute(select(hb).where(hb.c.backfill_id == -ident, hb.c.outcome == 'pending').with_for_update()).mappings().first()
            if found is None:
                raise ValueError('That held month was already decided or does not exist.')
            by = c.execute(select(admins.c.admin_id).where(admins.c.username == username)).scalar_one_or_none()
            if accept and c.execute(select(observations.c.month).where(observations.c.series_id == found['series_id'], observations.c.month == found['month'])).first() is None:
                from sqlalchemy import func
                from marketmirror.database.design import data_updates as du, market_series as ms
                code = c.execute(select(ms.c.code).where(ms.c.series_id == found['series_id'])).scalar_one()
                update_id = found['update_id'] or c.execute(select(func.max(du.c.update_id)).where(du.c.source_id == code)).scalar_one()
                c.execute(insert(observations).values(series_id=found['series_id'], month=found['month'], value=found['value'], update_id=update_id))
            c.execute(update(hb).where(hb.c.backfill_id == -ident).values(outcome='accepted' if accept else 'rejected', decided_at=now(), decided_by=by))
        repo.event('admin', f"Filled-in month {found['month']} {'accepted' if accept else 'rejected'}" + ('; prepare data again to publish it' if accept else ''))
        return dict(found)
    with repo.engine.begin() as c:
        q = _held_query().subquery()
        row = c.execute(select(q).where(q.c.id == ident, q.c.status == 'pending')).mappings().first()
        if row is None:
            raise ValueError('That held revision was already decided or does not exist.')
        found = c.execute(select(rev).where(rev.c.revision_id == ident).with_for_update()).mappings().first()
        by = c.execute(select(admins.c.admin_id).where(admins.c.username == username)).scalar_one_or_none()
        if accept:
            current = c.execute(select(observations.c.value).where(observations.c.series_id == found['series_id'], observations.c.month == found['month'])).scalar_one()
            c.execute(update(observations).where(observations.c.series_id == found['series_id'], observations.c.month == found['month'])
                      .values(value=found['new_value'], update_id=found['update_id']))
            c.execute(update(rev).where(rev.c.revision_id == ident).values(old_value=current))
        c.execute(update(rev).where(rev.c.revision_id == ident).values(outcome='accepted' if accept else 'rejected', decided_at=now(), decided_by=by))
    repo.event('admin', f"Held revision {row['source']} {row['month']} {'accepted' if accept else 'rejected'}" + ('; prepare data again to publish it' if accept else ''))
    return dict(row)
