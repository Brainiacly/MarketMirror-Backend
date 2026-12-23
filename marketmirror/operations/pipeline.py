# /marketmirror/operations/pipeline.py
"""Data update and model workflow (Table 11): refresh -> prepare -> train candidate -> test. Each step runs under one lock so administrator and scheduled jobs never overlap."""
import re
from datetime import datetime, timezone
from filelock import FileLock
from marketmirror.core.config import ROOT
from marketmirror.data.maintenance import refresh
from marketmirror.database import read

LOCK = ROOT / 'runtime' / 'model-pipeline.lock'


def lock():
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    return FileLock(str(LOCK), timeout=0)


def update_data(repo, progress=print, stop_requested=None, force=False):
    """FR-DATA-01..06: download, check, back up and load; then publish prepared market data."""
    from marketmirror.data.prepared_market import prepare
    with lock():
        progress('Data update started: ' + datetime.now(timezone.utc).isoformat())
        refresh(repo, progress=progress, stop_requested=stop_requested, force=force)
        if stop_requested and stop_requested():
            progress('Data update stopped safely; verified data retained')
            return
        prepare(repo, progress=progress, stop_requested=stop_requested)
        progress('Data update finished')


def update_indicators(repo, progress=print, stop_requested=None, force=False):
    """Download the economic indicators (Data updates > Economic indicators). Market data and forecasts are not changed."""
    from marketmirror.data import indicators
    with lock():
        progress('Economic indicators download started: ' + datetime.now(timezone.utc).isoformat())
        results = indicators.download(repo, progress=progress, stop_requested=stop_requested, force=force)
        ok = sum(1 for v in results.values() if v)
        progress(f'Economic indicators download finished: {ok} of {len(results)} downloaded')
        if results and not ok:
            raise RuntimeError('No economic indicator could be downloaded')


def publish(repo, progress=print):
    """Republish prepared data, for example after a model approval or a held revision decision."""
    from marketmirror.data.prepared_market import prepare
    with lock():
        prepare(repo, progress=progress)


def last_slot(settings, current):
    """The most recent scheduled download time at or before now (the monthly day and hour from Settings, in UTC)."""
    slot = current.replace(day=settings['month_day'], hour=settings['refresh_hour'], minute=0, second=0, microsecond=0)
    if slot > current:
        slot = slot.replace(year=slot.year - (slot.month == 1), month=(slot.month - 2) % 12 + 1)
    return slot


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
                progress('A data update is already running; waiting for it to finish before training')
                announced = True
            time.sleep(wait_seconds)
            continue
        if stop_requested and stop_requested():
            return False
        after = automation.fingerprint(repo, TARGETS)
        state = automation.load(repo, 'state')
        automation.save(repo, 'state', dict(state, checked_at=automation.utcnow().isoformat(), fingerprint=after))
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


def train(repo, epochs=None, progress=print, stop_requested=None):
    """Train a new candidate on a copy of the verified data (FR-ADM-03, NFR-MOD-05) with the saved training settings.
    A due or missed scheduled download runs first, and training never starts while data revisions are held for review."""
    ensure_current(repo, progress, stop_requested)
    waiting = held_message(repo)
    if waiting:
        raise ValueError(waiting)
    from marketmirror.forecasting.five_series import train_candidate
    from marketmirror.forecasting.training_settings import load_saved
    settings, saved_epochs = load_saved(repo)
    epochs = epochs or saved_epochs
    with lock():
        progress('Training started: ' + datetime.now(timezone.utc).isoformat() + f' ({epochs} epochs)')
        from marketmirror.data import indicators
        optional = indicators.chosen(repo)
        have = indicators.choices(repo)
        missing = [k for k in optional if k not in have]
        if missing:
            raise ValueError('Chosen inputs have no downloaded data: ' + ', '.join(indicators.names(missing)) + '. Download them on Data updates > Economic indicators, or untick them in Training > Advanced settings > Model inputs.')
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
            progress('Automatic testing is off (Training settings). Test this model on the Testing page.')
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
    with lock():
        progress('Model testing started: ' + version)
        meta = test_candidate(repo, row, progress, stop_requested)
        progress('Model testing finished: ' + ('eligible for approval' if meta.get('eligible') else 'not eligible'))
        return meta


def blend(repo, version, progress=print, stop_requested=None):
    """Try the manual blended forecast for a tested candidate (Testing page); the candidate still needs approval."""
    from marketmirror.forecasting.blend import try_blend
    if not re.fullmatch(r'[0-9a-f]{32}', str(version)):
        raise ValueError('Invalid model version')
    with lock():
        progress('Blend test started: ' + version)
        return try_blend(repo, version, progress, stop_requested)
