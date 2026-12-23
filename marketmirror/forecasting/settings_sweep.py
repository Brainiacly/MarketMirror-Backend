# /marketmirror/forecasting/settings_sweep.py
"""Best settings scan (FR-ADM-14): tries training settings and input combinations at low priority and keeps the best result so far.

Each trial trains on the fitting months and is ranked on the validation months only; the holdout is never used to train or rank. With
"Save a qualifying winner as a candidate" on, a new leader that completed more than 1,000 epochs and beat the model in use on validation
(loss and all five outputs, same data and scoring) keeps its exact weights, and those weights get the official holdout tests. Only a
5 of 5 result becomes a candidate, with one alert; approval is always an administrator's decision (scan_winners.py). The finalists are
still confirmed on the test months once after the plan ends.

Data comes first: a due or missed scheduled download runs before trials, and trials wait while data revisions are held for review. When the
verified data changes, the scan restarts on the new data: 100 trials in random order, then plan order, skipping trials already finished on
that data. Results and checkpoints from earlier data are kept under history and never become candidates.

The sweep never approves anything and never takes the data and model job lock (except to run a due download), so data updates, training
and testing keep working while it runs. Its state lives in runtime/sweep, so pause, resume and stop survive a restart.
"""
import itertools
import json
import math
import os
import subprocess
import sys
import time
from dataclasses import asdict, replace
from datetime import datetime, timezone
from filelock import FileLock, Timeout
from marketmirror.core import config
from marketmirror.forecasting.training_settings import TrainingSettings, OPTIMIZERS, OUTPUT_HEADS

STATE = 'state.json'
BEST = 'best.json'
RESULTS = 'results.jsonl'
RUNNER_LOCK = 'runner.lock'
DONE = 'done.bin'
ORDERS = ('plan', 'random')
FINALISTS = 3
RANDOM_AFTER_NEW_DATA = 100
WAIT_SECONDS = 60
DEFAULT_EPOCHS = 1001
WINNER_EPOCHS = 1001
MIN_TRIAL_EPOCHS = 10
MAX_TRIAL_EPOCHS = 20000

# Every training setting the sweep can vary, with the values it tries. "weight_range" sets the starting weight minimum and maximum together.
VALUES = {
    'learning_rate': (.00003, .0001, .0003, .001),
    'hidden': (16, 32, 64, 128),
    'layers': (1, 2, 3),
    'lookback': (12, 24, 36, 60),
    'patience': (10, 20, 50),
    'optimizer': tuple(OPTIMIZERS),
    'output_head': tuple(OUTPUT_HEADS),
    'automatic': (True, False),
    'recovery_factor': (.3, .5, .7),
    'adam_beta1': (.85, .9, .95),
    'adam_beta2': (.99, .999),
    'weight_decay': (0.0, .0001, .001),
    'bias': (True, False),
    'weight_range': ((-1.0, 1.0), (-.5, .5), (-.1, .1)),
}
LABELS = {
    'learning_rate': 'Learning rate (alpha)', 'hidden': 'Hidden units per layer', 'layers': 'LSTM layers', 'lookback': 'Months of history per forecast (lookback)',
    'patience': 'Consecutive passes averaged to choose the best model', 'optimizer': 'Weight update method (optimizer)', 'output_head': 'Output layer activation',
    'automatic': 'Smart alpha', 'recovery_factor': 'Alpha multiplier when lowered', 'adam_beta1': 'Beta 1 (momentum)', 'adam_beta2': 'Beta 2 (step-size memory)',
    'weight_decay': 'Weight decay', 'bias': 'Use biases', 'weight_range': 'Starting weight range', 'inputs': 'Model inputs (each extra input alone and in every combination)',
}
CHOICES = tuple(VALUES) + ('inputs',)


def utcnow():
    return datetime.now(timezone.utc).replace(microsecond=0)


def folder(root=None):
    return (root or config.ROOT) / 'runtime' / 'sweep'


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(payload, indent=2, allow_nan=False, default=str), encoding='utf-8')
    tmp.replace(path)


def state(root=None):
    return read_json(folder(root) / STATE, {'status': 'idle'})


def best(root=None):
    return read_json(folder(root) / BEST, None)


def results(root=None, limit=None):
    path = folder(root) / RESULTS
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding='utf-8').splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows[-limit:] if limit else rows


class Finished:
    """Which trials of the plan have finished, one bit each, shared by both orders. Survives pause, stop and restart."""

    def __init__(self, path, total):
        self.path, self.total = path, int(total)
        size = (self.total + 7) // 8
        if not path.is_file() or path.stat().st_size != size:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('wb') as f:
                f.truncate(size)

    def has(self, index):
        with self.path.open('rb') as f:
            f.seek(index // 8)
            byte = f.read(1)
        return bool(byte and byte[0] >> (index % 8) & 1)

    def add(self, index):
        with self.path.open('r+b') as f:
            f.seek(index // 8)
            byte = f.read(1)[0]
            f.seek(index // 8)
            f.write(bytes([byte | 1 << (index % 8)]))

    def mark_first(self, count):
        """Mark trials 0 to count-1 finished (a scan started before this file existed ran them in plan order)."""
        whole, rest = divmod(int(count), 8)
        with self.path.open('r+b') as f:
            f.write(b'\xff' * whole)
            if rest:
                f.write(bytes([(1 << rest) - 1]))

    def count(self):
        with self.path.open('rb') as f:
            return sum(bin(b).count('1') for chunk in iter(lambda: f.read(1 << 16), b'') for b in chunk)


def shuffled(position, total, seed):
    """The trial at a position of the scan's random order: every trial exactly once, the same order every time for the same seed."""
    import hashlib
    bits = max(2, (int(total) - 1).bit_length())
    half = (bits + 1) // 2
    mask = (1 << half) - 1
    key = str(seed).encode()

    def mix(value, step):
        return int.from_bytes(hashlib.blake2b(key + step.to_bytes(1, 'big') + value.to_bytes(8, 'big'), digest_size=8).digest(), 'big') & mask
    x = int(position)
    while True:
        left, right = x >> half, x & mask
        for step in range(4):
            left, right = right, left ^ mix(right, step)
        x = left << half | right
        if x < total:
            return x


def next_trial(current, done):
    """The next untried trial for the order now chosen, and the state to save once it finishes. None when every trial has finished."""
    total = int(current['total'])
    if done.count() >= total:
        return None, {}
    if current.get('order') == 'random':
        step = int(current.get('random_step', 0))
        while step < total:
            index = shuffled(step, total, current['random_seed'])
            if not done.has(index):
                return index, {'random_step': step + 1}
            step += 1
        current['random_step'] = 0
    cursor = int(current.get('cursor', 0))
    while cursor < total and done.has(cursor):
        cursor += 1
    if cursor >= total:
        cursor = next((i for i in range(total) if not done.has(i)), total)
    return (cursor, {'cursor': cursor + 1}) if cursor < total else (None, {})


def finished_trials(root=None):
    """The completion record for the scan in the state file, made on first use; older scans count their first trials as done."""
    current = state(root)
    if not current.get('total'):
        return None
    path = folder(root) / DONE
    fresh = not path.is_file()
    done = Finished(path, current['total'])
    if fresh and int(current.get('index', 0)):
        done.mark_first(int(current['index']))
    return done


LIMITS = 'limits.json'
CPU_SHARE = 100
CPU_SHARE_BUSY = 25


def limits(root=None):
    """How much of one CPU core the scan may use: normally, and while a training or testing job runs (10 to 100 percent)."""
    saved = read_json(folder(root) / LIMITS, {}) or {}
    clamp = lambda v, d: max(10, min(100, int(v))) if str(v).isdigit() else d
    return {'cpu_share': clamp(saved.get('cpu_share', CPU_SHARE), CPU_SHARE), 'cpu_share_busy': clamp(saved.get('cpu_share_busy', CPU_SHARE_BUSY), CPU_SHARE_BUSY)}


def set_limits(cpu_share, cpu_share_busy, root=None):
    """Saved apart from the scan's progress, so the running scan picks the new limits up at its next epoch."""
    values = {}
    for name, value in (('cpu_share', cpu_share), ('cpu_share_busy', cpu_share_busy)):
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError('Choose a limit from 10% to 100%.') from None
        if not 10 <= number <= 100:
            raise ValueError('Choose a limit from 10% to 100%.')
        values[name] = number
    write_json(folder(root) / LIMITS, values)
    return values


def model_job_running(root=None):
    """True while a training or testing job holds its lock (the scan slows to its busy limit then)."""
    from marketmirror.operations.pipeline import model_jobs_running
    try:
        return bool(model_jobs_running((root or config.ROOT) / 'runtime' / 'jobs'))
    except Exception:
        return False


class Throttle:
    """Called once per epoch: after the scan has worked for a while, it rests long enough to keep to its share of one core.
    It also rests while server RAM is at or above the ceiling, so the scan never adds to memory pressure."""
    CHECK_SECONDS = 5

    def __init__(self, root=None, clock=time.monotonic, sleep=time.sleep, busy=None, memory=None, halted=lambda: False):
        self.root, self.clock, self.sleep, self.halted = root, clock, sleep, halted
        self.busy = busy or (lambda: model_job_running(root))
        if memory is None:
            from marketmirror.operations import resources
            memory = lambda: resources.ram()['percent'] >= resources.CEILING
        self.memory = memory
        self.started = clock()
        self.checked = None
        self.share = 100

    def __call__(self):
        now = self.clock()
        if self.checked is None or now - self.checked >= self.CHECK_SECONDS:
            self.checked = now
            chosen = limits(self.root)
            self.share = chosen['cpu_share_busy'] if self.busy() else chosen['cpu_share']
            while self.memory() and not self.halted():
                self.sleep(self.CHECK_SECONDS)
        worked = now - self.started
        if self.share < 100 and worked > 0:
            rest = min(30.0, worked * (100 - self.share) / self.share)
            waited = 0.0
            while waited < rest and not self.halted():
                step = min(1.0, rest - waited)
                self.sleep(step)
                waited += step
        self.started = self.clock()
        return self.halted()


def set_order(mode, root=None):
    """Switch between plan order and random order at any time; only the choice of the next untried trial changes."""
    if mode not in ORDERS:
        raise ValueError('Choose plan order or random order.')
    current = state(root)
    if not current.get('total'):
        raise ValueError('Start a scan first.')
    current.setdefault('random_seed', __import__('secrets').randbits(63))
    current.update(order=mode, updated_at=utcnow().isoformat())
    write_json(folder(root) / STATE, current)
    return current


def input_sets(extras):
    """No extra inputs, then every extra input alone, then every larger combination."""
    extras = tuple(extras)
    return [combo for size in range(len(extras) + 1) for combo in itertools.combinations(extras, size)]


def setting_value(base, name, value):
    if name == 'weight_range':
        return {'weight_min': float(value[0]), 'weight_max': float(value[1])}
    return {name: value}


class Plan:
    """The ordered list of trials, worked out from an index so even a very large plan needs no memory.

    Pass 1 varies one chosen item at a time from the saved settings, in the order the administrator chose. Pass 2 is every combination of
    every chosen item and continues after pass 1, because a combination can beat the best single change; the first item in the order changes
    least often, so the combinations of the items listed first are explored together.
    """

    def __init__(self, vary, base, extras, epochs):
        self.vary = tuple(dict.fromkeys(v for v in vary if v in CHOICES))
        self.base = dict(base)
        self.extras = tuple(extras)
        self.epochs = int(epochs)
        self.axes = [(name, input_sets(self.extras) if name == 'inputs' else list(VALUES[name])) for name in self.vary]
        self.first = [(name, value) for name, values in self.axes for value in values]
        self.second = math.prod(len(values) for _, values in self.axes) if self.axes else 0

    @property
    def total(self):
        return len(self.first) + self.second

    def trial(self, index):
        """Settings changes and inputs for one trial."""
        if not 0 <= index < self.total:
            raise IndexError('No such trial')
        if index < len(self.first):
            picks = [self.first[index]]
        else:
            rest, picks = index - len(self.first), []
            for name, values in reversed(self.axes):
                rest, at = divmod(rest, len(values))
                picks.append((name, values[at]))
            picks.reverse()
        changes, inputs = {}, ()
        for name, value in picks:
            if name == 'inputs':
                inputs = tuple(value)
            else:
                changes.update(setting_value(self.base, name, value))
        return changes, inputs

    def settings(self, changes):
        values = dict(self.base, **changes)
        values['max_epochs'] = 0
        values['min_epochs'] = max(1, min(2000, self.epochs, int(values.get('min_epochs', self.epochs))))
        values['bias_init'] = 0.0
        return TrainingSettings(**values)

    def as_dict(self):
        return {'vary': list(self.vary), 'base': self.base, 'extras': list(self.extras), 'epochs': self.epochs}

    @classmethod
    def from_dict(cls, data):
        return cls(data['vary'], data['base'], data['extras'], data['epochs'])


def seconds_per_epoch(repo, root=None):
    """How long one epoch took in the sweep so far, or in the latest trained model; None when nothing has run yet."""
    current = state(root)
    if current.get('epoch_seconds'):
        return float(current['epoch_seconds'])
    durations = []
    for m in repo.models():
        summary = (m.get('metadata_json') or {}).get('training_summary') or {}
        done, took = summary.get('epochs_completed'), summary.get('duration_seconds')
        if done and took:
            durations.append(float(took) / int(done))
    return min(durations) if durations else None


def choice_sizes(repo):
    """How many options each choice has; the model inputs have one option for every combination of the extra inputs, including none."""
    from marketmirror.data import indicators
    sizes = {name: len(values) for name, values in VALUES.items()}
    sizes['inputs'] = 2 ** len(tuple(indicators.choices(repo)))
    return sizes


def plan_size(sizes):
    """Trials that change one thing at a time, and trials that try every combination, for the chosen option counts."""
    sizes = [n for n in sizes if n]
    return sum(sizes), (math.prod(sizes) if sizes else 0)


def warning_text(estimate):
    return ('This can take weeks or longer. ' + estimate + ' Choosing fewer settings or fewer epochs makes it shorter. It runs in the background at low priority; '
            'the site, data updates and training keep working.')


def estimate_text(total, epochs, per_epoch):
    if not total:
        return 'Choose at least one setting or the model inputs to try.'
    trials = f'{total:,} trials of {epochs:,} epochs each'
    if not per_epoch:
        return f'{trials}. The time is estimated after the first trial finishes.'
    seconds = total * epochs * per_epoch
    for unit, size in (('years', 31557600), ('weeks', 604800), ('days', 86400), ('hours', 3600)):
        if seconds >= size:
            return f'{trials}: about {seconds / size:,.1f} {unit} at the current speed.'
    return f'{trials}: about {max(1, round(seconds / 60)):,} minutes at the current speed.'


def make_plan(repo, vary, epochs):
    from marketmirror.data import indicators
    from marketmirror.forecasting.training_settings import load_saved, SAVED
    saved, _ = load_saved(repo)
    base = {k: v for k, v in asdict(saved).items()}
    for name in vary:
        if name not in CHOICES:
            raise ValueError('Unknown scan setting')
    if not MIN_TRIAL_EPOCHS <= int(epochs) <= MAX_TRIAL_EPOCHS:
        raise ValueError(f'Epochs per trial must be from {MIN_TRIAL_EPOCHS:,} to {MAX_TRIAL_EPOCHS:,}')
    extras = tuple(indicators.choices(repo)) if 'inputs' in vary else tuple(indicators.chosen(repo))
    return Plan(vary, {k: base[k] for k in base if k in SAVED or k in ('min_epochs', 'checkpoint_recent', 'checkpoint_best', 'recovery_attempts', 'bias_init')}, extras, int(epochs))


def ordered(chosen, order):
    """The chosen items sorted by the order numbers the administrator gave; items without a number keep their place after numbered ones."""
    position = {name: i for i, name in enumerate(CHOICES)}

    def key(name):
        number = order.get(name)
        return (0, number, position[name]) if isinstance(number, int) else (1, 0, position[name])
    return sorted((c for c in chosen if c in CHOICES), key=key)


def start(repo, vary, epochs, root=None, launch=True, order='plan', auto_candidate=False):
    """Begin a new sweep. Earlier results are moved aside so the best result belongs to this plan."""
    current = state(root)
    if current.get('status') in ('running', 'pausing'):
        raise ValueError('Model Tuning is already running. Pause or stop it first.')
    plan = make_plan(repo, vary, epochs)
    if not plan.total:
        raise ValueError('Choose at least one setting or the model inputs to try.')
    place = folder(root)
    place.mkdir(parents=True, exist_ok=True)
    stamp = utcnow().strftime('%Y-%m-%d_%H-%M-%S')
    if order not in ORDERS:
        raise ValueError('Choose plan order or random order.')
    for name in (RESULTS, BEST, DONE, 'finalists.json', 'winners.json'):
        if (place / name).is_file():
            (place / name).replace(place / f'{stamp}_{name}')
    from marketmirror.core.initialization import new_seed
    import secrets as _secrets
    Finished(place / DONE, plan.total)
    write_json(place / STATE, {'status': 'running', 'plan': plan.as_dict(), 'index': 0, 'total': plan.total, 'seed': new_seed(),
                               'order': order, 'cursor': 0, 'random_step': 0, 'random_seed': _secrets.randbits(63),
                               'started_at': utcnow().isoformat(), 'updated_at': utcnow().isoformat(), 'epoch_seconds': None, 'finalists_checked': False,
                               'auto_candidate': bool(auto_candidate), 'snapshot': None})
    if launch:
        spawn(root)
    return plan


def command(new_status, root=None):
    """Pause, resume or stop. A paused or stopped sweep finishes no partial trial; the trial in progress is run again on resume."""
    place = folder(root)
    current = state(root)
    allowed = {'pause': ('running',), 'resume': ('paused',), 'stop': ('running', 'paused', 'pausing')}
    if current.get('status') not in allowed[new_status]:
        raise ValueError({'pause': 'Only a running scan can be paused.', 'resume': 'Only a paused scan can be resumed.', 'stop': 'No scan is running or paused.'}[new_status])
    current['status'] = {'pause': 'paused', 'resume': 'running', 'stop': 'stopped'}[new_status]
    current['updated_at'] = utcnow().isoformat()
    write_json(place / STATE, current)
    if new_status == 'resume':
        spawn(root)
    return current


def runner_active(root=None):
    place = folder(root)
    place.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(place / RUNNER_LOCK), timeout=0):
            return False
    except Timeout:
        return True


def spawn(root=None):
    """Start the sweep runner as its own low-priority process unless it is already running."""
    if runner_active(root):
        return False
    base = root or config.ROOT
    log = folder(root) / 'runner.log'
    with log.open('a', encoding='utf-8') as out:
        subprocess.Popen([sys.executable, '-u', '-m', 'marketmirror.forecasting.settings_sweep', 'run'], cwd=base,
                         env=dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8'), stdout=out, stderr=subprocess.STDOUT,
                         start_new_session=True)
    return True


def ensure_running(root=None):
    """Called by the background worker: a sweep left running before a restart picks up where it stopped."""
    return spawn(root) if state(root).get('status') == 'running' else False


def score_of(validation):
    """Lower is better: the LSTM's validation error divided by the baseline's, averaged over the five forecast series. Below 1 beats the baseline."""
    ratios = [v['lstm'] / v['statistical'] for v in validation.values() if v.get('lstm') is not None and v.get('statistical')]
    return float(sum(ratios) / len(ratios)) if ratios else None


def run_trial(rows, plan, index, seed, stop_requested=None, keep=None):
    """Train one trial on the fitting months and score it on the validation months. With keep (a dict), the trained network and
    everything needed to save it exactly are put there, so a winner is saved as trained instead of retrained."""
    from marketmirror.forecasting import five_series as fs
    changes, inputs = plan.trial(index)
    settings = plan.settings(changes)
    months, a, series, features = fs.prepare(rows, inputs)
    tr, va = fs.split(a, settings.lookback)
    started = time.monotonic()
    diagnostics = {}
    net, mean, sd, best_epoch = fs.fit_model(a[:va], settings, plan.epochs, tr, va, seed=seed, stop_requested=stop_requested, torch_threads=1, diagnostics=diagnostics)
    seconds = time.monotonic() - started
    validation = fs.validation_metrics(net, a, settings, mean, sd, tr, va)
    if keep is not None:
        keep.update(net=net, mean=mean, sd=sd, months=months, a=a, series=series, features=features, tr=tr, va=va, settings=settings, seed=seed,
                    epochs=plan.epochs, diagnostics=diagnostics, history=diagnostics.get('history'), epochs_completed=diagnostics.get('epochs_completed'))
    return {'index': index, 'changes': changes, 'inputs': list(inputs), 'settings': asdict(settings), 'score': score_of(validation),
            'validation': validation, 'best_epoch': best_epoch, 'seconds': round(seconds, 2), 'epochs': plan.epochs,
            'epochs_completed': diagnostics.get('epochs_completed'), 'best_validation_loss': diagnostics.get('best_validation_loss'),
            'finished_at': utcnow().isoformat(), 'validation_through': months[va - 1]}


def data_gate(repo, progress, stop_requested=None):
    """Data comes first: run a due or missed scheduled download (or wait for one already running). Returns why trials must wait, or None."""
    from marketmirror.operations import pipeline
    pipeline.ensure_current(repo, progress, stop_requested)
    return pipeline.held_message(repo)


def snapshot_of(repo, plan):
    """A fingerprint of the verified data the scan trains on: the five market series and the extra inputs in its plan."""
    from marketmirror.operations import automation
    from marketmirror.forecasting.five_series import TARGETS
    return automation.fingerprint(repo, tuple(TARGETS) + tuple(plan.extras))


def new_data(place, current, snapshot, repo=None, progress=print):
    """The verified data changed: keep this data's results as history and start over on the new data, 100 trials in random order first."""
    from marketmirror.forecasting import scan_winners
    old = current.get('snapshot')
    stamp = utcnow().strftime('%Y-%m-%d_%H-%M-%S')
    keep = place / 'history' / f"{stamp}_{(old or 'unknown')[:12]}"
    moved = False
    for name in (RESULTS, BEST, DONE, 'finalists.json', scan_winners.WINNERS):
        if (place / name).is_file():
            keep.mkdir(parents=True, exist_ok=True)
            (place / name).replace(keep / name)
            moved = True
    if moved:
        rows = scan_winners.read(keep)
        for row in rows:
            if row.get('status') in ('saved', 'waiting', 'testing'):
                row.update(status='stale', note='The verified data changed before this checkpoint could qualify; kept as history only.')
        scan_winners.write(keep, rows)
    Finished(place / DONE, current['total'])
    current.update(snapshot=snapshot, snapshot_at=utcnow().isoformat(), index=0, cursor=0, random_step=0, order='random',
                   random_until=RANDOM_AFTER_NEW_DATA, random_seed=__import__('secrets').randbits(63), finalists_checked=False,
                   restarts=int(current.get('restarts', 0)) + 1, restarted_at=utcnow().isoformat(), waiting=None, updated_at=utcnow().isoformat())
    write_json(place / STATE, current)
    message = (f'Model Tuning restarted on new verified data: the first {RANDOM_AFTER_NEW_DATA} trials run in random order, then plan order. '
               'Results from the earlier data are kept as history and cannot become candidates.')
    progress(message)
    if repo is not None:
        repo.event('settings', message)
    return current


def follow_data(repo, place, current, plan, progress):
    """Set the scan's data snapshot the first time, and restart when the verified data has changed since trials began on it."""
    snapshot = snapshot_of(repo, plan)
    if not current.get('snapshot'):
        current.update(snapshot=snapshot, snapshot_at=utcnow().isoformat())
        write_json(place / STATE, current)
        return current, False
    if current['snapshot'] == snapshot:
        return current, False
    done = finished_trials(place.parent.parent)
    if done is not None and done.count() == 0 and not scan_has_results(place):
        current.update(snapshot=snapshot, snapshot_at=utcnow().isoformat())
        write_json(place / STATE, current)
        return current, False
    return new_data(place, current, snapshot, repo, progress), True


def scan_has_results(place):
    return (place / RESULTS).is_file() and (place / RESULTS).stat().st_size > 0


def handle_winner(repo, place, current, result, art, rows, progress, halted):
    """A new leader: check the gates on validation months, keep the exact checkpoint, then test it officially when the data is settled."""
    from marketmirror.forecasting import scan_winners, test_settings as tests_config
    try:
        comparison = scan_winners.compare(repo, rows, art, tests_config.load(repo))
    except (ValueError, RuntimeError, KeyError) as exc:
        progress(f"Trial {result['index'] + 1:,}: winner gates could not be checked ({type(exc).__name__}: {exc})")
        return None
    if not comparison['passed']:
        progress(f"Trial {result['index'] + 1:,} leads the scan but is not saved: " + '; '.join(comparison['reasons']))
        return None
    scan = {'started_at': current.get('started_at'), 'name': current.get('name'), 'plan': current.get('plan')}
    home, details = scan_winners.preserve(place, current['snapshot'], result['index'], art, result, comparison, scan)
    rows_now = scan_winners.read(place)
    entry = {'id': home.name, 'trial': result['index'] + 1, 'snapshot': current['snapshot'], 'folder': str(home), 'status': 'saved', 'created_at': scan_winners.now(),
             'epochs_completed': art.get('epochs_completed'), 'score': result.get('score'), 'comparison': comparison, 'notified': False}
    scan_winners.write(place, rows_now + [entry])
    progress(f"Trial {result['index'] + 1:,}: beat the model in use on validation; its exact checkpoint is kept for the official test")
    return entry


def test_winners(repo, place, current, progress, halted):
    """Give each kept checkpoint on this data its official test; save a 5 of 5 result as a candidate and send one alert."""
    from marketmirror.forecasting import scan_winners
    from marketmirror.forecasting.five_series import Canceled
    from marketmirror.operations import pipeline
    from pathlib import Path
    for entry in scan_winners.read(place):
        if entry.get('status') not in ('saved', 'waiting', 'testing') or entry.get('snapshot') != current.get('snapshot'):
            continue
        if halted():
            return
        held = pipeline.held_message(repo)
        if held:
            if entry['status'] != 'waiting':
                scan_winners.update(place, entry['id'], status='waiting', note=held)
            continue
        if snapshot_of(repo, Plan.from_dict(current['plan'])) != current.get('snapshot'):
            return
        version = entry.get('version') or scan_winners.new_id()
        scan_winners.update(place, entry['id'], status='testing', version=version, note=None)
        home = Path(entry['folder'])
        try:
            checks = scan_winners.official_test(repo, home, version, progress, halted)
        except Canceled:
            scan_winners.update(place, entry['id'], status='saved', note='Paused during the official test; it runs again on resume.')
            return
        except Exception as exc:
            scan_winners.update(place, entry['id'], status='failed', note=f'{type(exc).__name__}: {exc}')
            progress(f"Trial {entry['trial']:,}: official test could not finish ({type(exc).__name__}: {exc})")
            continue
        summary = {k: {'method': v.get('method'), 'reason': v.get('reason'), 'lstm_error': v.get('lstm_error'), 'baseline_error': v.get('baseline_error'), 'limit': v.get('error_limit')}
                   for k, v in checks['methods'].items()}
        official = {'lstm_qualified': checks['lstm_qualified'], 'reproduced': checks['reproduced'], 'inputs_passed': checks['inputs']['passed'],
                    'compatible': checks['compatible'], 'series': summary, 'test_settings': checks['test_settings']}
        if not checks['qualified']:
            scan_winners.update(place, entry['id'], status='not_qualified', official=official,
                                note=f"{checks['lstm_qualified']} of 5 forecasts qualified on the official holdout tests; 5 of 5 are required to save it as a candidate.")
            progress(f"Trial {entry['trial']:,}: official test {checks['lstm_qualified']} of 5; kept as history, not a candidate")
            continue
        if snapshot_of(repo, Plan.from_dict(current['plan'])) != current.get('snapshot') or pipeline.held_message(repo):
            scan_winners.update(place, entry['id'], status='saved', official=official, note='The data changed or a revision was held during the test; it is checked again.')
            return
        details = json.loads((home / 'trial.json').read_text(encoding='utf-8'))
        label = f"{current.get('name') or 'Model Tuning'}, trial {entry['trial']:,}"
        scan_winners.promote(repo, home, version, checks, details, label)
        fresh = scan_winners.update(place, entry['id'], status='candidate', official=official, note='Saved as a candidate. Approve or reject it on Models > Testing.')
        if fresh and not fresh.get('notified'):
            scan_winners.announce(repo, version, label, details)
            scan_winners.update(place, entry['id'], notified=True)
        progress(f"Trial {entry['trial']:,}: 5 of 5 on the official tests; saved as candidate {version[:8]} for review")


def check_finalists(rows, plan, seed, root=None, progress=print):
    """The finalists are scored once on the test months, after the plan is finished; this never changes their rank."""
    from marketmirror.forecasting import five_series as fs
    done = sorted((r for r in results(root) if r.get('score') is not None), key=lambda r: r['score'])[:FINALISTS]
    checked = []
    for r in done:
        settings = TrainingSettings(**r['settings'])
        months, a, _, _ = fs.prepare(rows, tuple(r['inputs']))
        tr, va = fs.split(a, settings.lookback)
        net, mean, sd, _ = fs.fit_model(a[:va], settings, r['epochs'], tr, va, seed=seed, torch_threads=1)
        checked.append(dict(r, test_months=fs.holdout_errors(net, a, settings, mean, sd, va)))
        progress(f"Finalist trial {r['index'] + 1:,} checked on the test months")
    write_json(folder(root) / 'finalists.json', checked)
    return checked


def run(root=None, repo=None, progress=print):
    """The runner loop: one trial at a time, saving the best result after each trial."""
    place = folder(root)
    place.mkdir(parents=True, exist_ok=True)
    try:
        lock = FileLock(str(place / RUNNER_LOCK), timeout=0)
        lock.acquire()
    except Timeout:
        progress('Model Tuning is already running')
        return 0
    try:
        try:
            os.nice(19)
        except (AttributeError, OSError):
            pass
        own_repo = repo is None
        if own_repo:
            from marketmirror.core.config import database_url
            from marketmirror.database.repository import Repository
            repo = Repository.connect(database_url())
        try:
            _, rows = repo.snapshot()
            rows_snapshot = None
            while True:
                current = state(root)
                if current.get('status') != 'running':
                    progress(f"Model Tuning {current.get('status', 'idle')}")
                    return 0
                plan = Plan.from_dict(current['plan'])

                def halted():
                    return state(root).get('status') != 'running'
                throttle = Throttle(root, halted=halted)
                waiting = data_gate(repo, progress, halted)
                if halted():
                    continue
                current = state(root)
                if waiting:
                    if current.get('waiting') != waiting:
                        current.update(waiting=waiting, updated_at=utcnow().isoformat())
                        write_json(place / STATE, current)
                        progress('Model Tuning waits: ' + waiting)
                    time.sleep(WAIT_SECONDS)
                    continue
                if current.get('waiting'):
                    current.update(waiting=None, updated_at=utcnow().isoformat())
                    write_json(place / STATE, current)
                current, restarted = follow_data(repo, place, current, plan, progress)
                if restarted or rows_snapshot != current['snapshot']:
                    _, rows = repo.snapshot()
                    rows_snapshot = current['snapshot']
                if current.get('auto_candidate'):
                    test_winners(repo, place, current, progress, halted)
                    current = state(root)
                    if current.get('status') != 'running':
                        continue
                done = finished_trials(root)
                index, advance = next_trial(current, done)
                if index is None:
                    if not current.get('finalists_checked'):
                        check_finalists(rows, plan, current['seed'], root, progress)
                    current = state(root)
                    current.update(status='finished', finalists_checked=True, finished_at=utcnow().isoformat(), updated_at=utcnow().isoformat())
                    write_json(place / STATE, current)
                    progress('Model Tuning finished')
                    return 0
                keep = {} if current.get('auto_candidate') else None
                try:
                    result = run_trial(rows, plan, index, current['seed'], stop_requested=throttle, **({'keep': keep} if keep is not None else {}))
                except (ValueError, RuntimeError) as exc:
                    result = {'index': index, 'changes': plan.trial(index)[0], 'inputs': list(plan.trial(index)[1]), 'score': None,
                              'error': f'{type(exc).__name__}: {exc}', 'finished_at': utcnow().isoformat(), 'epochs': plan.epochs}
                if halted():
                    progress(f'Trial {index + 1:,} not kept: the scan was paused or stopped; it runs again on resume')
                    continue
                if snapshot_of(repo, plan) != current.get('snapshot'):
                    progress(f'Trial {index + 1:,} not kept: the verified data changed while it trained; the scan restarts on the new data')
                    continue
                result['snapshot'] = current.get('snapshot')
                with (place / RESULTS).open('a', encoding='utf-8') as f:
                    f.write(json.dumps(result, allow_nan=False, default=str) + '\n')
                leader = best(root)
                if result.get('score') is not None and (leader is None or result['score'] < leader['score']):
                    write_json(place / BEST, result)
                    progress(f"Trial {index + 1:,}: new best score {result['score']:.4f}")
                    if keep:
                        handle_winner(repo, place, current, result, keep, rows, progress, halted)
                keep = None
                done.add(index)
                current = state(root)
                if current.get('status') in ('running', 'paused', 'stopped'):
                    per_epoch = result['seconds'] / result['epochs'] if result.get('seconds') and result.get('epochs') else current.get('epoch_seconds')
                    # Only the pointer of the order that picked this trial moves; the other order keeps its place and skips finished trials.
                    if current.get('order', 'plan') == ('random' if 'random_step' in advance else 'plan'):
                        current.update(advance)
                    current.update(index=done.count(), updated_at=utcnow().isoformat(), epoch_seconds=per_epoch)
                    if current.get('random_until') and current.get('order') == 'random' and done.count() >= int(current['random_until']):
                        current.update(order='plan', random_until=None, switched_to_plan_at=utcnow().isoformat())
                        progress(f"{done.count():,} trials finished in random order on the new data; continuing in plan order and skipping trials already finished")
                    write_json(place / STATE, current)
        finally:
            if own_repo:
                repo.engine.dispose()
    finally:
        lock.release()


def use_best(repo, root=None):
    """Copy the best settings and inputs so far into Training. Nothing is trained or approved."""
    from marketmirror.forecasting.training_settings import SAVED, save_from_form, load_saved
    from marketmirror.data import indicators
    leader = best(root)
    if not leader:
        raise ValueError('The scan has no finished trial yet.')
    _, epochs = load_saved(repo)
    form = {'epochs': str(epochs)}
    for key in SAVED:
        value = leader['settings'].get(key)
        if value is not None:
            form[key] = ('true' if value else 'false') if isinstance(value, bool) else str(value)
    values = save_from_form(repo, form)
    indicators.save_chosen(repo, tuple(leader.get('inputs') or ()))
    repo.event('settings', f"Training settings set from Model Tuning trial {leader['index'] + 1:,} (score {leader['score']:.4f})")
    return values


def describe(result):
    """Plain words for what a trial changed."""
    if not result:
        return ''
    parts = []
    for key, value in (result.get('changes') or {}).items():
        parts.append(f'{LABELS.get(key, key)}: {value}')
    inputs = result.get('inputs') or []
    from marketmirror.data import indicators
    parts.append('Extra inputs: ' + (', '.join(indicators.names(inputs)) if inputs else 'none'))
    return '; '.join(parts)


if __name__ == '__main__':
    if sys.argv[1:] == ['run']:
        raise SystemExit(run())
    raise SystemExit('Usage: python -m marketmirror.forecasting.settings_sweep run')
