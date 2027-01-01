# /marketmirror/forecasting/search.py
"""Settings search: trains a series of models, learns from each one's settings and scores which settings to try next, and keeps going until
its number of trials is used. It is Bayesian optimization: a Gaussian process predicts the score of settings not yet tried, and the next trial
is the one with the largest expected improvement over the best so far.

It chooses only on the earlier periods (the four older stretches each model is retrained and tested on). The newest held-out months and the
housing downturn are never part of its choice; they are the winner's final check. Each trial is an ordinary Train and test job, so every trial
is also a saved model with its seed, its charts and its scores."""
import json
import math
import secrets
import time
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

# What the search may change, and within which limits: (name, kind, low, high) for numbers, (name, 'choice', options) for lists.
SPACE = (
    ('hidden', 'int', 8, 64),
    ('layers', 'choice', (1, 2)),
    ('lookback', 'int', 12, 48),
    ('learning_rate', 'log', 2e-5, 1e-3),
    ('patience', 'int', 20, 100),
    ('weight_decay', 'choice', (0.0, 1e-5, 1e-4, 1e-3)),
    ('start_from', 'choice', ('zero', 'baseline')),
    ('output_head', 'choice', ('linear', 'tanh')),
)
# What a setting was when a trial did not search it (a search started before the setting was added): used to place that trial in the space.
UNSEARCHED = {'output_head': 'linear', 'weight_mode': 'random'}
INIT_CHOICES = {'random': 'Random in a range (as today)', 'xavier': 'Sized to each layer (Xavier)', 'both': 'Let the search try both'}
WARMUP = 6            # the first trials are spread evenly over the space; the Gaussian process takes over after them
CANDIDATES = 4000     # settings scored by the Gaussian process before each trial; the best expected improvement is trained
MOST_TRIALS = 60
MOST_PARALLEL = 4
LABEL = 'Model training (settings search, trial {n})'


def folder(root):
    return Path(root) / 'runtime' / 'search'


def state_path(root):
    return folder(root) / 'state.json'


def load(root):
    try:
        return json.loads(state_path(root).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def save(root, state):
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, indent=1), encoding='utf-8')
    tmp.replace(path)


def running(root):
    state = load(root)
    return bool(state and state.get('status') == 'running')


def space_for(init):
    """The settings searched: the fixed list, plus the starting weights when the administrator lets the search try both kinds."""
    return SPACE + ((('weight_mode', 'choice', ('random', 'xavier')),) if init == 'both' else ())


def encode(values, space):
    """Settings as a point in the unit cube, one axis per searched setting (log scale for the learning rate)."""
    out = []
    for name, kind, *rest in space:
        v = values.get(name, UNSEARCHED.get(name))
        if v is None:
            v = rest[0][0] if kind == 'choice' else rest[0]
        if kind == 'int':
            low, high = rest
            out.append((v - low) / (high - low))
        elif kind == 'log':
            low, high = rest
            out.append((math.log(v) - math.log(low)) / (math.log(high) - math.log(low)))
        else:
            options = rest[0]
            out.append(options.index(v) / max(1, len(options) - 1))
    return np.array(out, dtype=float)


def decode(point, space):
    """A point in the unit cube back to settings: whole numbers rounded, lists snapped to the nearest option."""
    values = {}
    for x, (name, kind, *rest) in zip(np.clip(point, 0, 1), space):
        if kind == 'int':
            low, high = rest
            values[name] = int(round(low + x * (high - low)))
        elif kind == 'log':
            low, high = rest
            values[name] = float(f'{math.exp(math.log(low) + x * (math.log(high) - math.log(low))):.3g}')
        else:
            options = rest[0]
            values[name] = options[int(round(x * (len(options) - 1)))]
    return values


def spread(count, dims, rng):
    """Latin hypercube: count points where each axis is cut into count equal slices and every slice is used once, so the first trials cover the space."""
    cut = (np.arange(count)[:, None] + rng.random((count, dims))) / count
    for d in range(dims):
        cut[:, d] = cut[rng.permutation(count), d]
    return cut


def gaussian_process(x, y, grid, length=0.35, noise=0.05):
    """Mean and standard deviation of the score at each grid point, from the trials so far (RBF kernel, scores standardized)."""
    mean, sd = y.mean(), y.std() or 1.0
    z = (y - mean) / sd
    kernel = lambda a, b: np.exp(-0.5 * ((a[:, None, :] - b[None, :, :]) ** 2).sum(-1) / length ** 2)
    k = kernel(x, x) + noise * np.eye(len(x))
    chol = np.linalg.cholesky(k)
    alpha = np.linalg.solve(chol.T, np.linalg.solve(chol, z))
    ks = kernel(grid, x)
    mu = ks @ alpha
    v = np.linalg.solve(chol, ks.T)
    var = np.clip(1.0 - (v ** 2).sum(0), 1e-12, None)
    return mu * sd + mean, np.sqrt(var) * sd


def expected_improvement(mu, sigma, best, xi=0.01):
    """How much each point is expected to beat the best score so far, counting both its predicted score and how unsure that prediction is."""
    from math import erf, sqrt, pi
    gain = mu - best - xi
    z = gain / sigma
    cdf = 0.5 * (1 + np.vectorize(erf)(z / sqrt(2)))
    pdf = np.exp(-0.5 * z ** 2) / sqrt(2 * pi)
    return gain * cdf + sigma * pdf


def propose(state):
    """The next settings to train: an even spread for the first trials, then the best expected improvement from the Gaussian process."""
    space = space_for(state['config']['init'])
    rng = np.random.default_rng(int(state['seed']) + len(state['trials']))
    taken = [t for t in state['trials']]
    n = len(taken)
    if n < WARMUP:
        plan = spread(WARMUP, len(space), np.random.default_rng(int(state['seed'])))
        return decode(plan[n], space), 'even spread'
    scored = [t for t in taken if t.get('objective') is not None]
    grid = rng.random((CANDIDATES, len(space)))
    tried = {json.dumps(t['values'], sort_keys=True) for t in taken}
    if len(scored) < 3:
        for point in grid:
            values = decode(point, space)
            if json.dumps(values, sort_keys=True) not in tried:
                return values, 'random (too few scores yet)'
    x = np.array([encode(t['values'], space) for t in scored])
    y = np.array([float(t['objective']) for t in scored])
    # Trials still running count as their predicted score, so parallel trials do not all go to the same place.
    pending = [t for t in taken if t.get('objective') is None and t.get('status') in ('queued', 'training', 'testing')]
    if pending:
        px = np.array([encode(t['values'], space) for t in pending])
        pm, _ = gaussian_process(x, y, px)
        x, y = np.vstack([x, px]), np.concatenate([y, pm])
    mu, sigma = gaussian_process(x, y, grid)
    gain = expected_improvement(mu, sigma, float(np.max(y[:len(scored)])))
    for i in np.argsort(-gain):
        values = decode(grid[i], space)
        if json.dumps(values, sort_keys=True) not in tried:
            return values, f'expected improvement {float(gain[i]):.2f}'
    return decode(grid[0], space), 'random'


def objective(meta):
    """How good a trial is, from its earlier periods only. Most weight: forecasts that pass every earlier period (what makes a forecast usable).
    Then each period passed, then how much the LSTM beat the baseline on average. Returns (score, details) or (None, reason)."""
    periods = (meta.get('past_periods') or {}).get('periods') or []
    if not periods:
        return None, 'no earlier periods were scored'
    keys = list(periods[0].get('series') or {})
    passes = {k: 0 for k in keys}
    margins = []
    for p in periods:
        for k in keys:
            s = (p.get('series') or {}).get(k) or {}
            lstm, base, limit = s.get('lstm'), s.get('baseline'), s.get('limit')
            if lstm is None or base is None:
                continue
            if s.get('lstm_better') and (limit is None or lstm <= limit):
                passes[k] += 1
            if base:
                margins.append(max(-1.0, min(1.0, (base - lstm) / base)))
    every = sum(1 for k in keys if passes[k] == len(periods))
    total = sum(passes.values())
    closeness = float(np.mean(margins)) if margins else -1.0
    score = 100 * every + 10 * total + 5 * closeness
    return round(score, 4), {'forecasts_every_period': every, 'forecasts': len(keys), 'periods_passed': total, 'periods_possible': len(keys) * len(periods),
                             'beat_baseline_by': round(closeness * 100, 1)}


def settings_for(base, values, config):
    """The trial's settings: the administrator's saved settings with the searched ones replaced, the chosen starting weights and starts."""
    changed = dict(values)
    if config['init'] in ('random', 'xavier'):
        changed['weight_mode'] = config['init']
    changed['starts'] = int(config.get('starts', 1))
    changed['bias_mode'] = 'random'
    return replace(base, **changed)


def start(root, config):
    """A new search with these choices (trials, parallel trials, starts per trial, starting weights). Returns the saved state."""
    trials = int(config.get('trials', 24))
    parallel = int(config.get('parallel', 2))
    starts = int(config.get('starts', 1))
    init = config.get('init', 'random')
    if not 4 <= trials <= MOST_TRIALS:
        raise ValueError(f'Trials must be from 4 to {MOST_TRIALS}.')
    if not 1 <= parallel <= MOST_PARALLEL:
        raise ValueError(f'Trials at once must be from 1 to {MOST_PARALLEL}.')
    if not 1 <= starts <= 5:
        raise ValueError('Starts per trial must be from 1 to 5.')
    if init not in INIT_CHOICES:
        raise ValueError('Choose how the starting weights are made.')
    old = load(root)
    if old and old.get('status') == 'running':
        raise ValueError('A settings search is already running. Stop it first.')
    state = {'id': secrets.token_hex(4), 'seed': secrets.randbits(31), 'status': 'running', 'started_at': time.time(),
             'config': {'trials': trials, 'parallel': parallel, 'starts': starts, 'init': init}, 'trials': []}
    if old:
        history = folder(root) / f'search-{old.get("id", "old")}.json'
        history.write_text(json.dumps(old, indent=1), encoding='utf-8')
    save(root, state)
    return state


def stop(root):
    """Stops launching new trials. Trials already training or testing finish and are scored."""
    state = load(root)
    if not state or state.get('status') != 'running':
        raise ValueError('No settings search is running.')
    state['status'] = 'stopping'
    save(root, state)
    return state


def version_in(log_text):
    import re
    found = re.findall(r'Candidate ([0-9a-f]{32}) saved', log_text or '')
    return found[-1] if found else None


def advance(ctx, repo):
    """One look at the search: score the trials that finished, then start new ones while trials and slots are left. Called by the job watcher."""
    root = ctx.root
    state = load(root)
    if not state or state.get('status') not in ('running', 'stopping'):
        return False
    models = {m['id']: m for m in repo.models()}
    changed = False
    for t in state['trials']:
        if t.get('status') not in ('queued', 'training', 'testing'):
            continue
        job = ctx.find_job(t['job']) if t.get('job') else None
        queued = any(q['id'] == t.get('job') for q in ctx.queue)
        text = ctx.read_log(job, None) if job else ''
        if job and job['process'].poll() is None:
            t['version'] = t.get('version') or version_in(text)
            now = 'testing' if t.get('test_only') or 'Model testing started' in text else 'training'
            if now != t['status']:
                t['status'] = now
                changed = True
            continue
        if queued or (job and job['process'].poll() == 4):
            continue  # waiting for a slot, or saved for a server restart and about to carry on
        version = t.get('version') or version_in(text) or next((i for i, m in models.items() if (m['metadata_json'] or {}).get('display_name') == t['name']), None)
        record = models.get(version) if version else None
        meta = (record or {}).get('metadata_json') or {}
        if meta.get('admin_tested'):
            score, details = objective(meta)
            t.update(version=version, status='scored' if score is not None else 'failed', objective=score, details=details if score is not None else {'reason': details},
                     finished_at=time.time())
        elif job is None:
            # The job is gone without a trace: the server restarted under it. It does not use up a trial; the same settings run again.
            t.update(version=version, status='lost', finished_at=time.time(), details={'reason': 'stopped by a server restart; the same settings run again'})
        else:
            t.update(version=version, status='failed', finished_at=time.time(), details={'reason': 'the job ended before its test finished (stopped or failed)'})
        changed = True
    active = [t for t in state['trials'] if t.get('status') in ('queued', 'training', 'testing')]
    if state['status'] == 'running':
        while used(state) < state['config']['trials'] and len(active) < state['config']['parallel']:
            again = next((t for t in state['trials'] if t.get('status') == 'lost' and not t.get('rerun')), None)
            trial = launch(ctx, repo, state, again)
            if trial is None:
                break
            active.append(trial)
            changed = True
    if not active and (state['status'] == 'stopping' or used(state) >= state['config']['trials']):
        state['status'] = 'done' if state['status'] == 'running' else 'stopped'
        state['finished_at'] = time.time()
        changed = True
    if changed:
        save(root, state)
    return state['status'] in ('running', 'stopping')


def retry_failed(root):
    """Trials that did not finish (a stopped, failed or restarted job) run again: each goes back as a restarted trial, so it does not use up
    a trial. One whose training had finished only has its test run again. Returns how many will run again."""
    state = load(root)
    if not state:
        raise ValueError('There is no settings search.')
    failed = [t for t in state['trials'] if t.get('status') == 'failed']
    for t in failed:
        t['status'] = 'lost'
        t['details'] = {'reason': 'did not finish; running again'}
    if failed and state.get('status') in ('done', 'stopped'):
        state['status'] = 'running'
    save(root, state)
    return len(failed)


def used(state):
    """Trials that count toward the total: every one except those a server restart stopped (they run again)."""
    return len([t for t in state['trials'] if t.get('status') != 'lost'])


def launch(ctx, repo, state, again=None):
    """Train and test one trial: propose settings (or rerun a trial a restart stopped), write a one-off settings file, and start the job
    (it waits in the queue if no slot is free)."""
    from marketmirror.forecasting.training_settings import load_saved, size_estimate
    from marketmirror.data import indicators
    base, epochs = load_saved(repo)
    if again is not None:
        origin = again.get('origin', again['n'])
        values, why = dict(again['values']), f'trial {origin} again, after a server restart'
        settings = settings_for(base, values, state['config'])
        again['rerun'] = True
        trained = again.get('version') if again.get('version') and any(m['id'] == again['version'] for m in repo.models()) else None
        if trained:
            # Its training had finished before the restart: only the test runs again, on the model it already trained.
            n = len(state['trials']) + 1
            ctx.start_job(f'Testing model {trained[:8]} (settings search, trial {n})', ['test', trained], stoppable=True, repo=repo)
            trial = {'n': n, 'name': again.get('name') or f'Search {state["id"]} trial {n}', 'values': values, 'job': ctx.last_job_id, 'status': 'queued',
                     'objective': None, 'started_at': time.time(), 'version': trained, 'test_only': True, 'origin': origin,
                     'why': f'trial {origin} again: its training had finished, so only its test runs'}
            state['trials'].append(trial)
            return trial
    else:
        for _ in range(20):
            values, why = propose(state)
            settings = settings_for(base, values, state['config'])
            if not size_estimate(settings.hidden, settings.layers, settings.lookback, epochs=max(epochs, settings.max_epochs or epochs))['too_big']:
                break
            state['trials'].append({'n': len(state['trials']) + 1, 'values': values, 'status': 'skipped', 'details': {'reason': 'too big for this server'}, 'objective': None})
        else:
            return None
    n = len(state['trials']) + 1
    name = f'Search {state["id"]} trial {n}'
    jobs = Path(ctx.root) / 'runtime' / 'jobs'
    jobs.mkdir(parents=True, exist_ok=True)
    path = jobs / f'settings-{secrets.token_hex(8)}.json'
    path.write_text(json.dumps({'epochs': epochs, 'settings': asdict(settings), 'inputs': list(indicators.chosen(repo)), 'auto_test': True,
                                'name': name, 'label': f'Settings search trial {n} of {state["config"]["trials"]} ({why})'}), encoding='utf-8')
    ctx.start_job(LABEL.format(n=n), ['train', f'settings={path}'], stoppable=True, repo=repo)
    trial = {'n': n, 'name': name, 'values': values, 'why': why, 'job': ctx.last_job_id, 'status': 'queued', 'objective': None, 'started_at': time.time()}
    if again is not None:
        trial['origin'] = again.get('origin', again['n'])
    state['trials'].append(trial)
    return trial


def best(state):
    scored = [t for t in (state or {}).get('trials', []) if t.get('objective') is not None]
    return max(scored, key=lambda t: t['objective']) if scored else None


def estimate(state, running_left, one_trial_hours=None):
    """When each running trial and the whole search should finish, in seconds from now.
    running_left: {trial number: seconds left} from the running jobs. A trial's length comes from the finished trials, else from the running
    ones (time so far plus time left), else from how long recent jobs took times the starts. Returns (seconds per trial, seconds to finish)."""
    done = [t for t in state['trials'] if t.get('finished_at') and t.get('started_at') and t.get('status') == 'scored']
    if done:
        each = sum(t['finished_at'] - t['started_at'] for t in done) / len(done)
    else:
        projected = [time.time() - t['started_at'] + running_left[t['n']] for t in state['trials'] if t['n'] in running_left and t.get('started_at')]
        each = (sum(projected) / len(projected)) if projected else ((one_trial_hours or 0) * 3600 * int(state['config'].get('starts', 1)) or None)
    if not each:
        return None, None
    parallel = max(1, int(state['config']['parallel']))
    finished = len([t for t in state['trials'] if t.get('status') in ('scored', 'failed', 'skipped')])
    active = [t for t in state['trials'] if t.get('status') in ('queued', 'training', 'testing')]
    waiting = max(0, int(state['config']['trials']) - finished - len(active)) if state.get('status') == 'running' else 0
    lanes = sorted(running_left.get(t['n'], each) for t in active)
    lanes += [0] * max(0, parallel - len(lanes))
    lanes = lanes[:parallel] if len(lanes) > parallel else lanes
    for _ in range(waiting):
        lanes.sort()
        lanes[0] += each
    return each, (max(lanes) if lanes else 0)


def hours_left(state):
    """A rough time to finish, from how long the finished trials took."""
    done = [t for t in state['trials'] if t.get('finished_at') and t.get('started_at') and t.get('status') == 'scored']
    if not done:
        return None
    each = sum(t['finished_at'] - t['started_at'] for t in done) / len(done)
    left = state['config']['trials'] - len([t for t in state['trials'] if t.get('status') in ('scored', 'failed', 'skipped')])
    return max(0.0, each * left / max(1, state['config']['parallel']) / 3600)
