# /marketmirror/operations/worker.py
"""Scheduled monthly data update (FR-DATA-01) and retraining after a successful load (Table 11)."""
import time
from urllib.request import urlopen
from urllib.error import URLError
from filelock import Timeout
from marketmirror.core.config import database_url, ROOT
from marketmirror.database.repository import Repository
from marketmirror.database import read
from marketmirror.operations import automation
from marketmirror.operations import pipeline
from marketmirror.forecasting.five_series import TARGETS



def website_ready():
    try:
        with urlopen('http://127.0.0.1:8000/api/health', timeout=3) as response:
            return response.status == 200
    except (URLError, OSError):
        return False


def tick(repo, ready_at, progress):
    settings = automation.policy(repo)
    state = automation.load(repo, 'state')
    due = automation.due_at(settings, state, ready_at)
    # A new or emptied database has no market data: load it right after startup instead of waiting for the monthly day.
    if settings['download'] and not repo.rows(read.source_rows()):
        due = ready_at + automation.EMPTY_DATABASE_DELAY
    if due is None or automation.utcnow() < due:
        return False
    before = automation.fingerprint(repo, TARGETS)
    pipeline.update_data(repo, progress)
    after = automation.fingerprint(repo, TARGETS)
    state = dict(state, checked_at=automation.utcnow().isoformat())
    automation.save(repo, 'state', state)
    if settings['train'] and after != before and pipeline.held_message(repo):
        progress('Scheduled training waits: ' + pipeline.held_message(repo))
    elif settings['train'] and after != before:
        # The model in use and the best runner-ups are retrained one at a time with their own settings; none is put in use automatically.
        pipeline.retrain(repo, progress)
        state['trained_at'] = automation.utcnow().isoformat()
        automation.save(repo, 'state', state)
    else:
        progress('Scheduled training skipped: disabled or verified data unchanged')
    return True


def background(repo, progress):
    """Runs the daily backup (only when something changed) and the model cleanup when it is turned on and due."""
    from marketmirror.forecasting import model_files
    from marketmirror.operations import backup_tools
    try:
        made = backup_tools.daily_backup()
        if made:
            progress(f'Daily backup {made.name} made: the database changed since the last backup')
    except Exception as exc:  # the cleanup still runs; the next check is in a day
        progress(f'Daily backup failed: {type(exc).__name__}: {exc}')
        repo.event('backup_failed', f'Daily backup failed: {type(exc).__name__}')
    try:
        removed = model_files.run_cleanup(repo)
    except ValueError as exc:
        progress(f'Model cleanup skipped: {exc}')
        return
    if removed:
        progress(f'Model cleanup deleted {len(removed)} model(s)')


def run():
    while not website_ready():
        time.sleep(15)
    ready_at = automation.utcnow()
    repo = Repository.connect(database_url())
    repo.initialize()
    log = ROOT / 'runtime' / 'quality' / 'pipeline.log'
    log.parent.mkdir(parents=True, exist_ok=True)

    def progress(message):
        with log.open('a', encoding='utf-8') as f:
            f.write(f'{automation.utcnow().isoformat()} {message}\n')
    try:
        while True:
            try:
                if website_ready():
                    tick(repo, ready_at, progress)
                    background(repo, progress)
            except Timeout:
                progress('Another job is running; retry later')
            except Exception as exc:
                progress(f'Scheduled update incomplete: {type(exc).__name__}: {exc}')
                repo.event('failed', 'Scheduled data update or training incomplete; see pipeline log')
            time.sleep(60)
    finally:
        repo.engine.dispose()


if __name__ == '__main__':
    run()
