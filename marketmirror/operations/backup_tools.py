# /marketmirror/operations/backup_tools.py
"""Verified local dump and optional encrypted copy into a configured synced folder."""
import os, shutil, subprocess, hashlib, gzip, warnings
from pathlib import Path
from datetime import datetime,timezone,timedelta
from marketmirror.core.config import ROOT

def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def complete(path):
    """A dump is complete when it ends with the line mysqldump writes after the last table."""
    try:
        with path.open('rb') as f:
            f.seek(max(0,path.stat().st_size-400));return b'Dump completed' in f.read()
    except OSError:
        return False


def record(dest,started,reason):
    """Note the backup in the database (backups table, plus an event naming why it was made). A backup is never lost because this note fails."""
    try:
        from marketmirror.database.repository import Repository
        from marketmirror.core.config import database_url
        from marketmirror.database.design import backups
        from sqlalchemy import insert
        repo=Repository.connect(database_url())
        try:
            finished=datetime.now(timezone.utc).replace(tzinfo=None)
            with repo.engine.begin() as c:
                c.execute(insert(backups).values(started_at=started,finished_at=finished,path=str(dest.relative_to(ROOT)) if dest.is_relative_to(ROOT) else dest.name,
                                                 sha256=digest(dest),verified_at=finished if complete(dest) else None))
            repo.event('backup',f'Backup {dest.name} created: {reason}')
        finally:repo.engine.dispose()
    except Exception:pass


DAILY=timedelta(days=1)


def daily_backup(now=None):
    """Once a day, a backup if anything in the database changed since the newest backup; an unchanged copy is not kept.
    Returns the new backup, or None when it was not due or nothing changed."""
    now=now or datetime.now(timezone.utc)
    folder=ROOT/'runtime'/'backups';folder.mkdir(parents=True,exist_ok=True)
    marker=folder/'.daily-checked'
    if marker.exists() and now.timestamp()-marker.stat().st_mtime<DAILY.total_seconds():return None
    newest=next(iter(available_backups()),None)
    if newest and now.timestamp()-newest.stat().st_mtime<DAILY.total_seconds():
        marker.touch();return None  # a backup was made in the last day already
    dest=backup('daily: the database changed since the last backup',same_as=newest)
    marker.touch()
    return dest


def backup(reason=None,same_as=None):
    """A verified dump of the database. With same_as, a dump that holds exactly what that backup holds is deleted and None is returned."""
    started=datetime.now(timezone.utc).replace(tzinfo=None)
    folder=ROOT/'runtime'/'backups';folder.mkdir(parents=True,exist_ok=True)
    dest=folder/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.sql');tmp=dest.with_suffix('.tmp')
    env=dict(os.environ,MYSQL_PWD=os.environ['MM_DB_PASSWORD'])
    try:
        with tmp.open('wb') as f:
            subprocess.run(['mysqldump','--single-transaction','--no-tablespaces','--set-gtid-purged=OFF','-h',os.getenv('MM_DB_HOST','127.0.0.1'),'-P',os.getenv('MM_DB_PORT','3306'),'-u',os.environ['MM_DB_USER'],os.getenv('MM_DB_NAME','marketmirror')],env=env,stdout=f,check=True,timeout=120)
        if tmp.stat().st_size==0:raise RuntimeError('Empty backup')
        if same_as is not None and same_as.exists() and content_digest(tmp)==content_digest(same_as):
            return None  # nothing changed since that backup: no new copy
        tmp.replace(dest)
    finally:tmp.unlink(missing_ok=True)
    if os.getenv('MM_SECONDARY_BACKUP_ENABLED','false').lower()=='true':
        try:
            from cryptography.fernet import Fernet
            configured=os.environ['MM_BACKUP_DIR'];second=Path(configured).resolve()
            if second.is_relative_to((ROOT/'runtime').resolve()) or not second.is_dir():raise ValueError('Secondary location unavailable or inside runtime')
            if not os.getenv('MM_BACKUP_KEY'):raise ValueError('Missing encryption key')
            data=Fernet(os.environ['MM_BACKUP_KEY'].encode()).encrypt(gzip.compress(dest.read_bytes()))
            target=second/(dest.name+'.gz.fernet');staged=target.with_suffix('.tmp');staged.write_bytes(data);staged.replace(target)
            if hashlib.sha256(data).hexdigest()!=digest(target):raise RuntimeError('Secondary checksum mismatch')
            # Local synced folder verification is not remote Drive verification.
        except Exception as exc:
            warnings.warn('Secondary backup failed: '+type(exc).__name__)
            try:
                from marketmirror.database.repository import Repository
                from marketmirror.core.config import database_url
                repo=Repository.connect(database_url());repo.event('backup_failed','Secondary backup unavailable; local copy retained');repo.engine.dispose()
            except Exception:pass
    cutoff=(datetime.now(timezone.utc)-timedelta(days=90)).timestamp()
    for old in folder.glob('*.sql'):
        if old!=dest and old.stat().st_mtime<cutoff and not old.name.startswith('rebuild-'):old.unlink();Path(str(old)+'.holds.json').unlink(missing_ok=True)
    record(dest,started,reason or 'automatic, before a data load or another change')
    return dest


def reasons():
    """{file name: why it was made}, from the events that recorded each backup."""
    try:
        from marketmirror.database.repository import Repository
        from marketmirror.core.config import database_url
        from marketmirror.database.design import events
        from sqlalchemy import select
        repo=Repository.connect(database_url())
        try:
            out={}
            for r in repo.rows(select(events.c.description).where(events.c.category=='backup',events.c.description.like('Backup % created: %'))):
                name,_,why=r['description'][len('Backup '):].partition(' created: ')
                out.setdefault(name,why)
            return out
        finally:repo.engine.dispose()
    except Exception:
        return {}




def _connection():
    """Restores use a database account that can DROP, ALTER and LOCK TABLES."""
    user=os.getenv('MM_RESTORE_DB_USER') or os.environ['MM_DB_USER']
    password=os.getenv('MM_RESTORE_DB_PASSWORD') or os.environ['MM_DB_PASSWORD']
    return ['-h',os.getenv('MM_DB_HOST','127.0.0.1'),'-P',os.getenv('MM_DB_PORT','3306'),'-u',user],dict(os.environ,MYSQL_PWD=password)


def available_backups():
    folder=ROOT/'runtime'/'backups'
    return sorted((p for p in folder.glob('*.sql') if p.is_file() and p.stat().st_size>0),key=lambda p:p.stat().st_mtime,reverse=True) if folder.is_dir() else []


def delete_backup(name):
    """Remove one listed backup file (no paths from the browser). The newest backup is kept."""
    backups=available_backups()
    if backups and backups[0].name==name:raise ValueError('The newest backup is kept so there is always one to restore.')
    good=next((b for b in backups if complete(b)),None)
    if good and good.name==name:raise ValueError('The latest verified backup is kept so there is always a complete copy to restore.')
    path=resolve_backup(name);path.unlink()
    Path(str(path)+'.holds.json').unlink(missing_ok=True)  # its saved summary


def storage():
    """Bytes used by backups, models and the rest of runtime, and the free space on the disk."""
    runtime=ROOT/'runtime'
    def size(path):
        return sum(f.stat().st_size for f in path.rglob('*') if f.is_file()) if path.is_dir() else 0
    backups=size(runtime/'backups');models=size(runtime/'models');total=size(runtime)
    try:disk=shutil.disk_usage(runtime if runtime.is_dir() else ROOT)
    except OSError:disk=None
    return {'backups':backups,'models':models,'other':max(0,total-backups-models),'free':disk.free if disk else None,'disk':disk.total if disk else None}


def resolve_backup(name):
    """Only a file listed in runtime/backups may be restored; no paths from the browser."""
    match=next((p for p in available_backups() if p.name==name),None)
    if match is None:raise ValueError('Select a listed backup file.')
    return match


def content_digest(path):
    """Digest of a dump's table definitions and data, ignoring the header and completion time."""
    h=hashlib.sha256()
    with path.open('rb') as f:
        for line in f:
            if line.startswith(b'-- ') and (b'Dump completed' in line or b'Host:' in line or b'Server version' in line or b'MySQL dump' in line):continue
            h.update(line)
    return h.hexdigest()


def restore(name,run=subprocess.run):
    """FR-ADM-08: back up the current database, restore the selected backup, then verify it by dumping the restored database and comparing it with the backup."""
    source=resolve_backup(name)
    safety=backup()
    args,env=_connection();database=os.getenv('MM_DB_NAME','marketmirror')
    with source.open('rb') as f:
        # A table another connection is still reading would make the restore wait; after 60 seconds it stops with a clear error instead.
        run(['mysql',*args,'--init-command=SET SESSION lock_wait_timeout=60',database],env=env,stdin=f,check=True,timeout=600)
    check=ROOT/'runtime'/'backups'/('verify-'+source.stem+'.tmp')
    try:
        with check.open('wb') as f:
            run(['mysqldump','--single-transaction','--no-tablespaces','--set-gtid-purged=OFF',*args,database],env=env,stdout=f,check=True,timeout=300)
        verified=content_digest(check)==content_digest(source)
    finally:check.unlink(missing_ok=True)
    return {'restored':source.name,'safety_backup':safety.name,'verified':verified}
