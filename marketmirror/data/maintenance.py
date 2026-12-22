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


def refresh(repo,providers=None,backup_fn=backup,progress=None,stop_requested=None,force=False):
    """Downloads, checks and loads each market source. Sources downloaded in the last 24 hours are skipped unless force is set."""
    selected=list(providers if providers is not None else active_adapters())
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
                if progress is not None: progress(f'UNCHANGED {adapter.key}')
                continue
            held=[]
            if revisions:
                suspicious=[r for r in previous if (r['region'],r['month']) in current and suspicious_revision(adapter.key,r['value'],current[(r['region'],r['month'])])]
                if suspicious:
                    # FR-DATA-02: hold suspicious revisions for administrator review and keep the verified value in use; valid revisions in the same update load normally.
                    known=held_keys(repo,adapter.key);kept={(r['region'],r['month']):r['value'] for r in suspicious}
                    rows=[dict(row,value=kept[(row['region'],row['month'])]) if (row['region'],row['month']) in kept else row for row in rows]
                    held=[dict(source=adapter.key,region=r['region'],month=r['month'],old_value=r['value'],new_value=current[(r['region'],r['month'])]) for r in suspicious if (r['region'],r['month'],current[(r['region'],r['month'])]) not in known]
            backup_fn(); repo.replace(record,rows); repo.event('loaded',f'{adapter.key}: downloaded, checked and loaded ({len(rows):,} observations)')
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
            if progress is not None: progress(f'FAILED {adapter.key}: {type(exc).__name__}: {str(exc)[:250]}; retained verified data')




# Revisions larger than this share of the stored value (or 10 percentage points for stock returns) are suspicious and held for administrator review (FR-DATA-02).
REVISION_LIMIT = .5
STOCK_REVISION_LIMIT = .1


def suspicious_revision(key, old, new):
    return abs(new - old) > max(abs(old) * REVISION_LIMIT, STOCK_REVISION_LIMIT if key == 'stock' else 0)


def held_keys(repo, source):
    """Pending or previously rejected revisions are not held again for the same value."""
    if not hasattr(repo, 'engine'):
        return set()
    from sqlalchemy import select
    from marketmirror.database.schema import held_revisions as table
    rows = repo.rows(select(table.c.region, table.c.month, table.c.new_value).where(table.c.source == source, table.c.status.in_(('pending', 'rejected'))))
    return {(r['region'], r['month'], r['new_value']) for r in rows}


def hold(repo, records):
    from sqlalchemy import insert
    from marketmirror.database.schema import held_revisions as table
    from marketmirror.database.repository import now
    with repo.engine.begin() as c:
        c.execute(insert(table), [dict(r, detected_at=now(), status='pending') for r in records])


def pending_revisions(repo):
    from sqlalchemy import select
    from marketmirror.database.schema import held_revisions as table
    return repo.rows(select(table).where(table.c.status == 'pending').order_by(table.c.source, table.c.month))


def decide(repo, ident, accept, username, backup_fn=None):
    """FR-ADM-06: accepting updates the observation and keeps its previous value; rejecting keeps the existing verified observation."""
    from sqlalchemy import select, update, insert
    from marketmirror.database.schema import held_revisions as table, observations, observation_revisions
    from marketmirror.database.repository import now
    if accept:
        (backup_fn or backup)()
    with repo.engine.begin() as c:
        row = c.execute(select(table).where(table.c.id == ident, table.c.status == 'pending').with_for_update()).mappings().first()
        if row is None:
            raise ValueError('That held revision was already decided or does not exist.')
        if accept:
            current = c.execute(select(observations.c.value).where(observations.c.source == row['source'], observations.c.region == row['region'], observations.c.month == row['month'])).scalar_one_or_none()
            old = row['old_value'] if current is None else current
            if current is None:
                c.execute(insert(observations).values(source=row['source'], region=row['region'], month=row['month'], value=row['new_value']))
            else:
                c.execute(update(observations).where(observations.c.source == row['source'], observations.c.region == row['region'], observations.c.month == row['month']).values(value=row['new_value']))
            c.execute(insert(observation_revisions).values(source=row['source'], region=row['region'], month=row['month'], old_value=old, new_value=row['new_value'], recorded_at=now()))
        c.execute(update(table).where(table.c.id == ident).values(status='accepted' if accept else 'rejected', decided_at=now(), decided_by=username))
    repo.event('admin', f"Held revision {row['source']} {row['month']} {'accepted' if accept else 'rejected'}" + ('; prepare data again to publish it' if accept else ''))
    return row
