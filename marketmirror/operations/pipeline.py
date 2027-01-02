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

JOBS = ROOT / 'runtime' / 'jobs'
START_WAIT = 30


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
        if not only:
            # The rent indexes that fill San Diego rent before Zillow's rent data come with every full update; a failure keeps the stored values.
            from marketmirror.data import indicators
            try:
                indicators.download(repo, progress=progress, stop_requested=stop_requested, force=force, only=indicators.RENT_INDEXES)
            except Exception as exc:
                progress(f'Rent indexes not updated: {type(exc).__name__}; stored values kept')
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
    """Before training: run a due or missed scheduled download, or wait while one is already running.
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
        # A copy is kept in the job's own save folder: after a restart the job reads it there, even once the one-off file is gone.
        from marketmirror.forecasting.five_series import resume_folder as _resume_folder
        kept = _resume_folder() / 'settings.json' if _resume_folder() else None
        if path.exists():
            once = json.loads(path.read_text(encoding='utf-8'))
            if kept is not None:
                kept.parent.mkdir(parents=True, exist_ok=True)
                kept.write_text(json.dumps(once), encoding='utf-8')
        elif kept is not None and kept.exists():
            once = json.loads(kept.read_text(encoding='utf-8'))
        else:
            once = json.loads(path.read_text(encoding='utf-8'))
        # Kept until the training finishes: a job stopped for memory starts again from the queue and reads it again.
        settings, saved_epochs = TrainingSettings(**once['settings']), int(once['epochs'])
        progress(once.get('label') or 'Training with settings that were not saved')
    epochs = epochs or saved_epochs
    with model_job(f'train-{os.getpid()}'):
        progress('Training started: ' + datetime.now(timezone.utc).isoformat() + f' ({epochs} epochs)')
        from marketmirror.data import indicators
        optional = tuple(once['inputs']) if settings_file and isinstance(once.get('inputs'), list) else indicators.chosen(repo)
        have = indicators.choices(repo)
        if any(k not in have for k in optional):
            have = indicators.usable(repo)  # a copied model may keep an input that is only kept for checking now
        missing = [k for k in optional if k not in have]
        if missing:
            raise ValueError('Chosen inputs have no downloaded data: ' + ', '.join(indicators.names(missing)) + '. Download them on Data updates, or untick them in Train > Advanced settings > Model inputs.')
        # A Copy with the same starting weights on a model's page applies to this one training, then is cleared.
        from marketmirror.operations import automation
        try:
            exact = automation.load(repo, 'next_training_seed') or {}
        except Exception:
            exact = {}
        if settings_file and once.get('seed') is not None:
            exact = {'seed': int(once['seed']), 'from': once.get('from', '')}
            progress(f"Starting from the same weights as model {str(exact['from'])[:8]}")
        elif exact.get('seed') is not None:
            automation.save(repo, 'next_training_seed', {})
            progress(f"Starting from the same weights as model {str(exact.get('from', ''))[:8]}")
        same_start = {'seed': exact['seed']} if exact.get('seed') is not None else {}
        # After a server restart this job carries on: it keeps the seed it started with, and a training that already finished goes straight to its test.
        import json as _json
        from marketmirror.forecasting.five_series import resume_folder, new_seed
        keep = resume_folder()
        done_before = None
        if keep:
            keep.mkdir(parents=True, exist_ok=True)
            try:
                remembered = _json.loads((keep / 'job.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                remembered = {}
            if remembered.get('seed') is None:
                remembered['seed'] = int(same_start.get('seed', new_seed()))
                (keep / 'job.json').write_text(_json.dumps(remembered), encoding='utf-8')
            else:
                progress('Carrying on after the server restart')
            same_start = {'seed': int(remembered['seed'])}
            done_before = remembered.get('version') if any(m['id'] == remembered.get('version') for m in repo.models()) else None
        if done_before:
            version = done_before
            progress('Training had already finished before the server restart: candidate ' + version)
        else:
            version = train_candidate(repo, epochs, optional=optional, settings=settings, progress=progress, stop_requested=stop_requested, **same_start)
            if keep:
                (keep / 'job.json').write_text(_json.dumps({'seed': same_start['seed'], 'version': version}), encoding='utf-8')
        progress('Training finished: candidate ' + version)
        if settings_file:
            Path(settings_file).unlink(missing_ok=True)
        if settings_file and once.get('name') and not done_before:
            try:
                repo.rename_model(version, str(once['name']))
            except (ValueError, AttributeError):
                pass
        # Download, train, test: the new candidate is tested against Table 10 straight away, so it is ready to approve or reject when training ends.
        from marketmirror.forecasting.five_series import test_candidate
        from marketmirror.operations import automation
        try:
            auto_test = (automation.load(repo, 'training_flow') or {}).get('auto_test', True)
        except Exception:
            auto_test = True
        if settings_file and isinstance(once.get('auto_test'), bool):
            auto_test = once['auto_test']  # Clone runs choose Train and test, or Train only, for their own runs
        if not auto_test:
            progress('Automatic testing is off (Train settings). Test this model on the Test page.')
            return version
        if stop_requested and stop_requested():
            from marketmirror.forecasting.five_series import delete_model, Canceled
            delete_model(repo, version)
            raise Canceled('Training canceled as it finished. The new model was deleted; no candidate was saved and no test will run.')
        row = next(m for m in repo.models() if m['id'] == version)
        progress('Model testing started: ' + version)
        meta = test_candidate(repo, copies_start_like_model(row), stoppable(progress, stop_requested), stop_requested)
        progress('Model testing finished: ' + ('eligible for approval' if meta.get('eligible') else 'not eligible') + '. ' + str(meta.get('reason', '')))
        return version


def stoppable(progress, stop_requested):
    """Progress for testing that also checks Stop: the downturn and earlier-period retraining report every 20 epochs, so Stop works within seconds."""
    def report(message):
        if stop_requested and stop_requested():
            from marketmirror.forecasting import five_series
            five_series._REFIT = None
            raise five_series.Canceled('Testing canceled. No score was saved; the model is kept as it was and can be tested again.')
        progress(message)
    return report


def copies_start_like_model(row):
    """The downturn copy and the earlier-period copies start exactly like the model: its own seed, so the same starting weights and biases,
    with the same settings. The only difference is where their training data stops (the copy may not learn the months it is tested on)."""
    meta = dict(row.get('metadata_json') or {})
    seed = meta.get('seed')
    if seed is None:
        return row
    meta['downturn_evaluation'] = dict(meta.get('downturn_evaluation') or {}, seed=seed)
    meta['past_periods'] = dict(meta.get('past_periods') or {}, seed=seed)
    return dict(row, metadata_json=meta)


RUNNER_UPS = 2  # besides the model in use, this many of the best other usable models are retrained after new data


def retrain_plan(repo):
    """After verified new data (Table 11): the model in use first, then the best other models that passed their test, each with its own exact settings,
    inputs and starting weights. Retrained models are only candidates: none is put in use without an administrator."""
    models = repo.models()
    def qualifying(m):
        methods = (m['metadata_json'].get('methods') or {}).values()
        return sum(1 for v in methods if isinstance(v, dict) and v.get('method') == 'lstm')
    others = [m for m in models if m['state'] == 'retired' or (m['state'] == 'candidate' and m['metadata_json'].get('eligible'))]
    others.sort(key=lambda m: str(m['metadata_json'].get('trained_at', '')), reverse=True)  # newest first among equals
    others.sort(key=qualifying, reverse=True)  # most forecasts that qualify first
    usable = [m for m in models if m['state'] == 'approved'] + others[:RUNNER_UPS]
    plan = []
    for m in usable:
        summary = m['metadata_json'].get('training_summary') or {}
        if not summary.get('settings'):
            continue
        from marketmirror.forecasting.training_settings import TrainingSettings
        known = {k: v for k, v in summary['settings'].items() if k in TrainingSettings.__dataclass_fields__}
        plan.append({'settings': known, 'epochs': int(m['metadata_json'].get('epochs') or 1000), 'inputs': list((m['metadata_json'].get('features') or [])[5:]),
                     'seed': summary.get('seed'), 'from': m['id'],
                     'label': f"Retraining {'the model in use' if m['state'] == 'approved' else 'runner-up'} {m['id'][:8]} on the new data with its own settings and starting weights"})
    return plan


def retrain(repo, progress=print, stop_requested=None):
    """Retrain the planned models one after another; each is tested if automatic testing is on. Returns the new candidates."""
    import json, tempfile
    plan = retrain_plan(repo)
    if not plan:
        return [train(repo, None, progress, stop_requested)]
    made = []
    for n, step in enumerate(plan, 1):
        if stop_requested and stop_requested():
            break
        progress(f'Retraining {n} of {len(plan)}')
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8', dir=ROOT / 'runtime' if (ROOT / 'runtime').is_dir() else None) as f:
            json.dump(step, f)
        try:
            made.append(train(repo, None, progress, stop_requested, settings_file=f.name))
        except ValueError as exc:
            progress(f'Retraining {step["from"][:8]} skipped: {exc}')
    return made


def check(repo, version, progress=print, stop_requested=None):
    """Run every test on a saved model, the one in use included, against today's rules, without changing the model or its saved scores."""
    from marketmirror.forecasting.five_series import test_candidate
    if not re.fullmatch(r'[0-9a-f]{32}', str(version)):
        raise ValueError('Invalid model version')
    row = next((m for m in repo.models() if m['id'] == version), None)
    if row is None or row['metadata_json'].get('protocol') != 'five-v1':
        raise ValueError('Choose a saved model to check')
    with model_job(f'model-{version}'):
        progress('Model check started: ' + version)
        meta = test_candidate(repo, row, stoppable(progress, stop_requested), stop_requested, check=True)
        progress('Model check finished: ' + ('would pass today' if meta.get('eligible') else 'would not pass today'))
        return meta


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
        meta = test_candidate(repo, copies_start_like_model(row), stoppable(progress, stop_requested), stop_requested)
        progress('Model testing finished: ' + ('eligible for approval' if meta.get('eligible') else 'not eligible'))
        return meta



def designs(repo, options=None, progress=print, stop_requested=None):
    """The hybrid designs test: every design on the program's six sections, on today's verified data, saved under runtime/designs.
    It trains no model and changes nothing the website shows."""
    import json
    from marketmirror.forecasting import hybrid_designs
    from marketmirror.forecasting.five_series import Canceled, Suspended, resume_folder, suspending
    options = options or {}
    seeds = max(1, min(10, int(options.get('seeds', 5))))
    first = max(0, min(90, int(options.get('first', 0))))
    years = max(0, min(1200, int(options.get('years', 250))))
    trees = max(50, min(1000, int(options.get('trees', 300))))
    tiers = [t for t in str(options.get('tiers', 'home')).split(',') if t in hybrid_designs.TIERS] or ['home']
    folder = resume_folder()
    place = folder / 'designs.json' if folder else None
    saved = {}
    if place and place.exists():
        saved = json.loads(place.read_text(encoding='utf-8'))
        progress(f'Carrying on after the server restart: {len(saved)} sections already scored')

    def keep(done):
        if place:
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_text(json.dumps(done), encoding='utf-8')

    def check():
        if suspending():
            raise Suspended('the hybrid designs test saved its place')
        if stop_requested and stop_requested():
            raise Canceled('the hybrid designs test was stopped')

    _, rows = repo.snapshot()
    started = datetime.now(timezone.utc)
    progress(f'Hybrid designs test started: {started.isoformat()} ({seeds} seeds from seed {first + 1}, {years} made-up years, {trees} trees, {", ".join(tiers)})')
    with model_job('hybrid-designs'):
        out = hybrid_designs.run(rows, seeds=seeds, years=years, tiers=tiers, trees=trees, jobs=max(1, min(4, os.cpu_count() or 1)),
                                 progress=progress, stop=check, saved=saved, save=keep, first=first)
    out['started'] = started.isoformat()
    out['finished'] = datetime.now(timezone.utc).isoformat()
    target = ROOT / 'runtime' / 'designs'
    target.mkdir(parents=True, exist_ok=True)
    (target / f'{started.strftime("%Y%m%d-%H%M%S")}.json').write_text(json.dumps(out, indent=1), encoding='utf-8')
    if place:
        place.unlink(missing_ok=True)
    best = out['board'][tiers[0]][0] if out['board'].get(tiers[0]) else None
    progress('Hybrid designs test finished' + (f": best {best['title']}, {best['passed']} of {best['sections']} sections" if best else ''))
    return out
