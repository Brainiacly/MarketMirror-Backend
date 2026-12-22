"""One-time update for the December 2026 changes. Not part of Start All.

Run once from the backend folder after pulling the new code:
    .venv/bin/python update_once.py           (Linux server)
    .venv\\Scripts\\python update_once.py       (Windows)

What it does, in order:
1. Makes a full database backup with mysqldump and checks it is complete.
2. Moves a FRED key saved in the database (the old Settings box) into the
   server's .env file, then deletes the database copy. A key already in .env
   is kept and the database copy is simply removed.
3. Clears the FRED usage counter so the new key starts at zero.
4. Deletes this file, so it cannot run twice.

If any step fails, it stops, changes nothing further and keeps this file.
"""
import sys
from pathlib import Path

from sqlalchemy import delete, select

from marketmirror.core import secrets
from marketmirror.core.config import ROOT, database_url
from marketmirror.database.repository import Repository
from marketmirror.database.schema import automation_settings

OLD_KEY_SETTING = 'fred_api'


def verified_backup(make_backup=None):
    from marketmirror.operations.backup_tools import backup
    dump = (make_backup or backup)()
    text = Path(dump).read_bytes()
    if not text.strip() or b'CREATE TABLE' not in text or b'Dump completed' not in text[-400:]:
        raise RuntimeError(f'The backup {Path(dump).name} looks incomplete; nothing was changed.')
    return Path(dump)


def move_fred_key(repo, show=print):
    from marketmirror.operations import automation
    saved = (automation.load(repo, OLD_KEY_SETTING) or {}).get('key', '')
    saved = saved.strip().lower() if isinstance(saved, str) else ''
    if secrets.is_set(secrets.FRED_KEY):
        show('FRED key: already in the server settings file; kept.')
    elif secrets.valid_fred_key(saved):
        secrets.write(secrets.FRED_KEY, saved)
        show('FRED key: moved from the database to the server settings file.')
    else:
        show('FRED key: none found. Run "python -m api.fred_key" to add one.')
    with repo.engine.begin() as c:
        removed = c.execute(delete(automation_settings).where(automation_settings.c.key == OLD_KEY_SETTING)).rowcount
        left = c.execute(select(automation_settings.c.key).where(automation_settings.c.key == OLD_KEY_SETTING)).first()
    if left is not None:
        raise RuntimeError('The old database copy of the FRED key could not be removed.')
    show('FRED key: database copy removed.' if removed else 'FRED key: no database copy to remove.')


def reset_usage(show=print):
    usage = ROOT / 'runtime' / 'quality' / 'fred-usage.json'
    usage.unlink(missing_ok=True)
    show('FRED usage counter: reset.')


def main(repo=None, make_backup=None, show=print, this_file=Path(__file__)):
    own = repo is None
    repo = repo or Repository.connect(database_url())
    try:
        repo.initialize()
        dump = verified_backup(make_backup)
        show(f'Backup: {dump.name} checked.')
        move_fred_key(repo, show)
        reset_usage(show)
    except Exception as exc:
        show(f'Update stopped: {exc}')
        return 1
    finally:
        if own:
            repo.engine.dispose()
    this_file.unlink(missing_ok=True)
    show('Update finished. This one-time script has deleted itself. Restart Market Mirror.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
