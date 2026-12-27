# /marketmirror/operations/pipeline.py
"""Data update and model workflow (Table 11): refresh -> prepare -> train candidate -> test.
Two lanes keep jobs apart. A data update (and anything that republishes data or changes the model list) runs alone: it needs the pipeline lock and no running model job.
Training and testing run side by side, each holding its own job lock, as long as no two of them work on the same model; they pass the pipeline lock only to start."""
import os
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from filelock import FileLock, Timeout
from pathlib import Path
from marketmirror.core.config import ROOT
from marketmirror.data.maintenance import refresh
from marketmirror.database import read

LOCK = ROOT / 'runtime' / 'model-pipeline.lock'
JOBS = ROOT / 'runtime' / 'jobs'
START_WAIT = 30


def lock():
    """The data lane alone. Use exclusive() for work that must also wait for training and testing to finish."""
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    return FileLock(str(LOCK), timeout=0)


def model_jobs_running(jobs=None):
    """Names of the training and testing jobs holding their locks now."""
    jobs = Path(jobs or JOBS)
    held = []
    for path in sorted(jobs.glob('*.lock')) if jobs.is_dir() else []:
        try:
            with FileLock(str(path), timeout=0):
                pass
        except Timeout:
            held.append(path.stem)
    return held


@contextmanager
def exclusive(root=None):
    """Data updates, republishing, approvals, clearing models and upgrades: nothing else may run. Raises Timeout when a job is running."""
    base = Path(root) if root else ROOT
    (base / 'runtime').mkdir(parents=True, exist_ok=True)
    with FileLock(str(base / 'runtime' / 'model-pipeline.lock'), timeout=0):
        busy = model_jobs_running(base / 'runtime' / 'jobs')
        if busy:
            raise Timeout(f'training or testing is running ({", ".join(busy)})')
        yield


@contextmanager
def model_job(name, root=None):
    """One training or testing job. It starts only while no data update runs, then keeps its own lock so others can start beside it.
    A second job on the same model (testing one candidate twice, say) raises Timeout."""
    base = Path(root) if root else ROOT
    jobs = base / 'runtime' / 'jobs'
    jobs.mkdir(parents=True, exist_ok=True)
    mine = FileLock(str(jobs / f'{name}.lock'), timeout=0)
    with FileLock(str(base / 'runtime' / 'model-pipeline.lock'), timeout=START_WAIT):
        mine.acquire()
    try:
        yield
    finally:
        mine.release()
        try:
            (jobs / f'{name}.lock').unlink()
        except OSError:
            pass


def update_data(repo, progress=print, stop_requested=None, force=False, only=None):
    """FR-DATA-01..06: download, check, back up and load every market source (or the ones in only); then publish prepared market data."""
    from marketmirror.data.prepared_market import prepare
    with exclusive():
        progress('Data update started: ' + datetime.now(timezone.utc).isoformat())
        refresh(repo, progress=progress, stop_requested=stop_requested, force=force, only=only)
        if stop_requested and stop_requested():
            progress('Data update stopped safely; verified data retained')
            return
        prepare(repo, progress=progress, stop_requested=stop_requested)
        # Calculation settings set to follow the newest national number are brought up to date (a failed download keeps the old numbers).
        try:
            from marketmirror.core import secrets
            from marketmirror.finance import national_values
            if secrets.is_set(national_values.CENSUS_KEY) or secrets.fred_key():
                national_values.refresh(repo, progress=progress)
        except Exception as exc:
            progress(f'National numbers not updated: {type(exc).__name__}')
        progress('Data update finished')


def update_indicators(repo, progress=print, stop_requested=None, force=False, only=None):
    """Download the economic indicators (or the ones in only). Market data and forecasts are not changed."""
    from marketmirror.data import indicators
    with exclusive():
        progress('Economic indicators download started: ' + datetime.now(timezone.utc).isoformat())
        results = indicators.download(repo, progress=progress, stop_requested=stop_requested, force=force, only=only)
        ok = sum(1 for v in results.values() if v)
        progress(f'Economic indicators download finished: {ok} of {len(results)} downloaded')
        if results and not ok:
            raise RuntimeError('No economic indicator could be downloaded')


def publish(repo, progress=print):
    """Republish prepared data, for example after a model approval or a held revision decision."""
    from marketmirror.data.prepared_market import prepare
    with exclusive():
        prepare(repo, progress=progress)


def last_slot(settings, current):
    """The most recent scheduled download time at or before now: the monthly day and hour from Data updates, in the site's time zone, returned in UTC."""
    from marketmirror.operations.automation import local_slot
    slot = local_slot(settings, current, settings['month_day'])
    if slot > current:
        slot = slot.replace(year=slot.year - (slot.month == 1), month=(slot.month - 2) % 12 + 1)
    return slot.astimezone(timezone.utc)


def download_due(repo):
    """True when the scheduled download is due or was missed: no successful download since the most recent scheduled time.
    A successful verified download is reused until the next scheduled time comes."""
    from marketmirror.operations import automation
    settings = automation.policy(repo)
    if not settings['download']:
        return False
    if not repo.rows(read.source_rows()):
        return True
    checked = automation.load(repo, 'state').get('checked_at')
    if not checked:
        return True
    when = datetime.fromisoformat(checked)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when < last_slot(settings, automation.utcnow())


def ensure_current(repo, progress=print, stop_requested=None, wait_seconds=15):
    """Before training or a best settings scan: run a due or missed scheduled download, or wait while one is already running.
    Returns True when a download ran here."""
    import time
    from filelock import Timeout
    from marketmirror.operations import automation
    from marketmirror.forecasting.five_series import TARGETS
    announced = False
    while download_due(repo):
        if stop_requested and stop_requested():
            return False
        try:
            progress('The scheduled data download is due or was missed; downloading before training')
            before = automation.fingerprint(repo, TARGETS)
            update_data(repo, progress, stop_requested)
        except Timeout:
            if not announced:
                progress('A data update, training or testing is already running; waiting for it to finish before the due download, then training')
                announced = True
            time.sleep(wait_seconds)
            continue
        if stop_requested and stop_requested():
            return False
        after = automation.fingerprint(repo, TARGETS)
        state = automation.load(repo, 'state')
        automation.save(repo, 'state', dict(state, checked_at=automation.utcnow().isoformat()))
        progress('Data download finished; ' + ('new verified data loaded' if after != before else 'verified data unchanged'))
        return True
    return False


def held_message(repo):
    """Why training must wait, or None: a model is never trained on data that has revisions waiting for a decision (FR-ADM-06)."""
    from marketmirror.data.maintenance import pending_revisions
    waiting = len(pending_revisions(repo))
    if not waiting:
        return None
    return (f'{waiting} data revision' + (' is' if waiting == 1 else 's are') + ' held for review. Accept or reject '
            + ('it' if waiting == 1 else 'them') + ' in Held revisions before training, so the model learns from settled data.')


def train(repo, epochs=None, progress=print, stop_requested=None, settings_file=None):
    """Train a new candidate on a copy of the verified data (FR-ADM-03, NFR-MOD-05) with the saved training settings.
    A due or missed scheduled download runs first, and training never starts while data revisions are held for review."""
    ensure_current(repo, progress, stop_requested)
    waiting = held_message(repo)
    if waiting:
        raise ValueError(waiting)
    from marketmirror.forecasting.five_series import train_candidate
    from marketmirror.forecasting.training_settings import load_saved
    settings, saved_epochs = load_saved(repo)
    if settings_file:
        # Train with these settings, without saving: the Train page wrote them to a one-off file for this job only.
        import json
        from pathlib import Path
        from marketmirror.forecasting.training_settings import TrainingSettings
        path = Path(settings_file)
        once = json.loads(path.read_text(encoding='utf-8'))
        path.unlink(missing_ok=True)
        settings, saved_epochs = TrainingSettings(**once['settings']), int(once['epochs'])
        progress('Training with settings that were not saved')
    epochs = epochs or saved_epochs
    with model_job(f'train-{os.getpid()}'):
        progress('Training started: ' + datetime.now(timezone.utc).isoformat() + f' ({epochs} epochs)')
        from marketmirror.data import indicators
        optional = indicators.chosen(repo)
        have = indicators.choices(repo)
        missing = [k for k in optional if k not in have]
        if missing:
            raise ValueError('Chosen inputs have no downloaded data: ' + ', '.join(indicators.names(missing)) + '. Download them on Data updates, or untick them in Train > Advanced settings > Model inputs.')
        version = train_candidate(repo, epochs, optional=optional, settings=settings, progress=progress, stop_requested=stop_requested)
        progress('Training finished: candidate ' + version)
        # Download, train, test: the new candidate is tested against Table 10 straight away, so it is ready to approve or reject when training ends.
        from marketmirror.forecasting.five_series import test_candidate
        from marketmirror.operations import automation
        try:
            auto_test = (automation.load(repo, 'training_flow') or {}).get('auto_test', True)
        except Exception:
            auto_test = True
        if not auto_test:
            progress('Automatic testing is off (Train settings). Test this model on the Test page.')
            return version
        if stop_requested and stop_requested():
            from marketmirror.forecasting.five_series import delete_model, Canceled
            delete_model(repo, version)
            raise Canceled('Training canceled as it finished. The new model was deleted; no candidate was saved and no test will run.')
        row = next(m for m in repo.models() if m['id'] == version)
        progress('Model testing started: ' + version)
        meta = test_candidate(repo, row, progress, stop_requested)
        progress('Model testing finished: ' + ('eligible for approval' if meta.get('eligible') else 'not eligible') + '. ' + str(meta.get('reason', '')))
        return version


def test(repo, version, progress=print, stop_requested=None):
    """Independent testing of a saved candidate against Table 10 (FR-ADM-01)."""
    from marketmirror.forecasting.five_series import test_candidate
    if not re.fullmatch(r'[0-9a-f]{32}', str(version)):
        raise ValueError('Invalid model version')
    row = next((m for m in repo.models() if m['id'] == version and m['state'] == 'candidate'), None)
    if row is None or row['metadata_json'].get('protocol') != 'five-v1':
        raise ValueError('Choose a saved candidate to test')
    with model_job(f'model-{version}'):
        progress('Model testing started: ' + version)
        meta = test_candidate(repo, row, progress, stop_requested)
        progress('Model testing finished: ' + ('eligible for approval' if meta.get('eligible') else 'not eligible'))
        return meta

