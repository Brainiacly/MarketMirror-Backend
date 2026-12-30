# /tools/tuner/tuner.py
"""Market Mirror settings finder: a separate program that searches LSTM training settings until five forecasts qualify, or a limit is reached.

It trains with the server's own code at a fixed number of epochs and scores every run with the website's own Table 10 rules: each forecast
against its baseline and its limit, plus the downturn test for home values. A tree-based Bayesian optimizer (Optuna TPE) chooses what to try
next. Search runs never see the newest months or the housing downturn the website tests on (NFR-MOD-02: test data stays out of model
selection), so the search ends before whichever comes first. The first run that passes in every search window gets one final check, with fresh
seeds on all the data, tested as the website tests a model; the search then stops whatever that check shows, so the held-out months are looked at
once, not used to pick among many runs. A run that passes is saved as a settings file for Admin > Train > Import settings. Nothing here changes the live
model, the website or the test rules; when nothing qualifies, report.txt says which forecasts missed and by how much.

Run on the server (or any computer with the backend):  python tools/tuner/tuner.py run
Options and limits:  runtime/tuner/tuner.ini (made from tools/tuner/tuner.ini on the first run)
"""
import argparse
import configparser
import csv
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
HOME = ROOT / 'runtime' / 'tuner'
DEFAULTS = Path(__file__).resolve().parent / 'tuner.ini'
TARGETS = ('home', 'home_lower', 'home_upper', 'rent', 'stock')
NAMES = {'home': 'Home values (middle)', 'home_lower': 'Home values (lower)', 'home_upper': 'Home values (upper)', 'rent': 'Rent', 'stock': 'Stock returns'}
MISSING = 10.0  # the score of a forecast that could not be scored at all


def say(text):
    print(f'[{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}] {text}', flush=True)


# ---------- options ----------

def words(text):
    return [w.strip() for w in (text or '').replace('\n', ',').split(',') if w.strip()]


class Options:
    """The settings in tuner.ini, read once at start. Change the file and restart to use new values."""

    def __init__(self, path=None, home=None):
        self.home = Path(home or HOME)
        self.path = Path(path or self.home / 'tuner.ini')
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(DEFAULTS, self.path)
        parser = configparser.ConfigParser(inline_comment_prefixes=('#', ';'))
        parser.read(DEFAULTS, encoding='utf-8')
        parser.read(self.path, encoding='utf-8')
        run, search, data = parser['run'], parser['search'], parser['data']
        self.study = run.get('study')
        self.epochs = run.getint('epochs')
        self.max_hours = run.getfloat('max_hours')
        self.max_runs = run.getint('max_runs')
        self.random_models = run.getint('random_models', fallback=50)
        self.threads = run.getint('threads') or max(1, os.cpu_count() or 1)
        self.nice = run.getint('nice')
        self.hold_months = run.getint('hold_months')
        self.windows = tuple(int(x) for x in words(run.get('windows')))
        self.startup_runs = run.getint('startup_runs')
        self.required = run.getint('required_lstm_forecasts')
        self.confirm_seeds = run.getint('confirm_seeds')
        self.recheck_every = run.getint('recheck_best_every')
        self.seed_base = run.getint('seed_base')
        self.saved_starts = run.getint('start_from_saved_models')
        self.max_memory_mb = run.getint('max_memory_mb')
        self.server_ram_percent = run.getfloat('server_ram_percent')
        self.learning_rate = (search.getfloat('learning_rate_min'), search.getfloat('learning_rate_max'))
        self.hidden = (search.getint('hidden_min'), search.getint('hidden_max'))
        self.layers = (search.getint('layers_min'), search.getint('layers_max'))
        self.lookback = (search.getint('lookback_min'), search.getint('lookback_max'))
        self.patience = (search.getint('patience_min'), search.getint('patience_max'))
        self.init_range = (search.getfloat('init_range_min'), search.getfloat('init_range_max'))
        self.optimizers = words(search.get('optimizers'))
        self.output_heads = words(search.get('output_heads'))
        self.start_from = words(search.get('start_from'))
        self.presets = words(search.get('optimizer_presets'))
        self.max_extra_inputs = search.getint('max_extra_inputs')
        self.allowed_inputs = words(search.get('allowed_inputs'))
        self.never_inputs = words(search.get('never_inputs'))
        self.fit_server = search.getboolean('fit_server')
        self.source = data.get('source')
        self.data_file = self.home / 'data.json'
        self.runs_file = self.home / 'runs.sqlite'
        self.optuna_file = self.home / 'optuna.sqlite'
        self.report_file = self.home / 'report.txt'
        self.finalists_file = self.home / 'finalists.txt'
        self.stop_file = self.home / 'STOP'


# ---------- the data ----------

def local_repository(path):
    from sqlalchemy import create_engine
    from marketmirror.database.repository import Repository
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    repo = Repository(create_engine(f'sqlite:///{path}'))
    repo.initialize()
    return repo


def live_repository():
    """The website's own database, used read-only: only its verified data is copied."""
    from sqlalchemy import create_engine
    from marketmirror.core.config import database_url
    from marketmirror.database.repository import Repository
    return Repository(create_engine(database_url()))


def download(repo, progress=say, refresh=None, indicators=None):
    """Download every market source and every economic indicator into a local database with the server's own downloaders and checks."""
    from marketmirror.data import maintenance
    from marketmirror.data import indicators as ind
    refresh = refresh or maintenance.refresh
    indicators = indicators or ind.download
    progress('Downloading market data (home values, rent, stock returns, mortgage rates, CPI)...')
    try:
        # The server backs up MySQL before loading; this local copy has nothing to back up.
        refresh(repo, backup_fn=lambda *args, **kwargs: None, progress=progress, force=True)
    except Exception as exc:
        progress(f'Market data: {type(exc).__name__}: {exc}')
    progress('Downloading economic indicators...')
    try:
        got = indicators(repo, progress=progress, force=True)
        progress(f'Economic indicators: {sum(1 for v in (got or {}).values() if v)} of {len(got or {})} downloaded')
    except Exception as exc:
        progress(f'Economic indicators: {type(exc).__name__}: {exc}')


def usable_inputs(sources):
    """The extra inputs a model can use: the market extras and the active indicators that have data."""
    from marketmirror.data import indicators as ind
    keys = list(ind.MARKET_EXTRAS) + list(ind.ACTIVE_KEYS)
    return [k for k in dict.fromkeys(keys) if k in sources and k not in TARGETS]


def saved_models(repo, top=10):
    """The website's best saved models (read-only): their training settings and inputs, best first by LSTM forecasts qualified."""
    out = []
    for m in (repo.models() if hasattr(repo, 'models') else []):
        meta = m.get('metadata_json') or {}
        settings = (meta.get('training_summary') or {}).get('settings')
        if m.get('state') == 'deleted' or not settings:
            continue
        methods = meta.get('methods') or {}
        out.append({'model': m['id'][:8], 'tested': bool(meta.get('admin_tested')), 'lstm': sum(1 for v in methods.values() if v.get('method') == 'lstm'),
                    'accepted': sum(1 for v in methods.values() if v.get('method', 'none') != 'none'), 'settings': settings, 'inputs': list((meta.get('features') or [])[5:])})
    out.sort(key=lambda r: (-r['tested'], -r['lstm'], -r['accepted']))
    return out[:top]


def save_data(repo, path, progress=say):
    """Write the verified data to data.json with a fingerprint, so runs on different data are never compared."""
    _, observations = repo.snapshot()
    rows = [{'source': r['source'], 'region': r.get('region'), 'month': r['month'], 'value': float(r['value'])} for r in observations]
    have = {r['source'] for r in rows}
    missing = [k for k in TARGETS if k not in have]
    if missing:
        raise SystemExit('No data for ' + ', '.join(missing) + '. Check the download messages above (a FRED API key is needed in .env).')
    canonical = sorted((r['source'], r['month'], round(r['value'], 10)) for r in rows)
    version = hashlib.sha256(json.dumps(canonical).encode()).hexdigest()[:16]
    data = {'version': version, 'made': datetime.now().isoformat(timespec='seconds'), 'inputs': usable_inputs(have), 'rows': rows, 'saved': saved_models(repo)}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data), encoding='utf-8')
    months = {}
    for r in rows:
        first, last, n = months.get(r['source'], (r['month'], r['month'], 0))
        months[r['source']] = (min(first, r['month']), max(last, r['month']), n + 1)
    for source, (first, last, n) in sorted(months.items()):
        progress(f'  {source}: {n} months, {first} to {last}')
    progress(f'Saved {len(rows)} verified values as data version {version} in {path}')
    return data


def get_data(options, progress=say, live=None, local=None):
    """data.json, made on first use: copied read-only from the website's database (source = live) or downloaded (source = download)."""
    if options.data_file.exists():
        return json.loads(options.data_file.read_text(encoding='utf-8'))
    if options.source == 'live':
        progress('Copying the verified data from the website database (read-only)...')
        return save_data((live or live_repository)(), options.data_file, progress)
    repo = (local or local_repository)(options.home / 'download.sqlite')
    download(repo, progress)
    return save_data(repo, options.data_file, progress)


RULES = 2  # how runs are scored here; 2: the website's downturn test in every window. A new number starts a fresh search.


def code_version():
    """A fingerprint of the training and scoring code and of RULES, so runs made or scored differently are never compared."""
    digest = hashlib.sha256(f'rules {RULES}'.encode())
    for name in ('five_series.py', 'training_settings.py', 'test_settings.py'):
        # Left out: lines marked "display only (not hashed)", which only print results for the website's live charts, and the random
        # models (beta) section, which only picks settings for new models. Neither changes how a model is trained or scored.
        lines, skip = [], False
        for line in (ROOT / 'marketmirror' / 'forecasting' / name).read_bytes().split(b'\n'):
            if line.startswith(b'# BEGIN random models (beta)'):
                skip = True
            elif line.startswith(b'# END random models (beta)'):
                skip = False
            elif not skip and not line.rstrip().endswith(b'# display only (not hashed)'):
                lines.append(line)
        digest.update(b'\n'.join(lines))
    return digest.hexdigest()[:16]


# ---------- memory ----------

BASE_MB = 600  # Python, PyTorch, the optimizer and the data, before any network is built


class OverMemory(Exception):
    """A training used more memory than max_memory_mb in tuner.ini."""


def own_memory_mb():
    """This program's memory in use now, in MB (0 where it cannot be read)."""
    try:
        import psutil
        return psutil.Process().memory_info().rss / 2**20
    except ImportError:
        pass
    try:
        for line in Path('/proc/self/status').read_text().splitlines():
            if line.startswith('VmRSS:'):
                return int(line.split()[1]) / 1024
    except (OSError, ValueError):
        pass
    return 0.0


def memory_guard(cap_mb, reader=own_memory_mb):
    """A training progress callback that stops the training as soon as it goes over the cap."""
    def check(_message):
        if cap_mb and reader() > cap_mb:
            raise OverMemory(f'over the {cap_mb} MB memory cap')
    return check


def wait_for_room(o, progress=say, ram=None, sleep=time.sleep, tries=None):
    """Before each run: wait while the whole server's memory use is above server_ram_percent, so the website and its own jobs come first."""
    from marketmirror.operations import resources
    ram = ram or resources.ram
    told, n = False, 0
    while o.server_ram_percent and (used := ram()['percent']) > o.server_ram_percent:
        if not told:
            progress(f'Server memory is {used}% used, above {o.server_ram_percent:g}%: waiting before the next run...')
            told = True
        n += 1
        if tries is not None and n >= tries:
            return False
        sleep(60)
    return True


# ---------- one run ----------

def settings_of(params, epochs):
    """Training settings from search parameters, checked by the same form rules the website uses. A random model carries its whole form."""
    from marketmirror.forecasting.training_settings import settings_from_form
    if params.get('form'):
        settings, epochs = settings_from_form(dict(params['form']))
        return replace(settings, bias_init=0.), epochs
    values = {'epochs': epochs, 'max_epochs': 0, 'learning_rate': f'{params["learning_rate"]:.6g}', 'hidden': params['hidden'], 'layers': params['layers'],
              'lookback': params['lookback'], 'patience': params['patience'], 'optimizer': params['optimizer'], 'output_head': params['output_head'],
              'automatic': 'true' if params['automatic'] else 'false', 'recovery_factor': round(params['recovery_factor'], 2),
              'bias': 'true' if params['bias'] else 'false', 'weight_min': -round(params['weight_range'], 3), 'weight_max': round(params['weight_range'], 3),
              'bias_min': -round(params['bias_range'], 3), 'bias_max': round(params['bias_range'], 3), 'optimizer_preset': params['optimizer_preset'],
              'start_from': params['start_from']}
    settings, epochs = settings_from_form({k: str(v) for k, v in values.items()})
    return replace(settings, bias_init=0.), epochs


def forecast_score(record, downturn=None, factor=1.0):
    """How far one forecast is from passing (1.0 or less passes): the larger of LSTM error / baseline error and LSTM error / limit,
    and for home values also the downturn LSTM error / allowed downturn error. A smooth number the optimizer can learn from."""
    err, base, limit = record.get('lstm_error'), record.get('baseline_error'), record.get('error_limit')
    if err is None or base is None or not limit:
        return MISSING
    parts = [err / limit, err / base if base > 0 else (0.0 if err == 0 else MISSING)]
    if downturn is not None:
        lstm, stat = downturn.get('lstm'), downturn.get('statistical')
        parts.append(MISSING if lstm is None or stat is None else (lstm / (stat * factor) if stat > 0 else (0.0 if lstm == 0 else MISSING)))
    return min(MISSING, max(parts))


def judge(methods, downturn, factor, tested=True):
    """Per forecast: errors, scores and whether the LSTM itself qualified (a baseline fallback is not an LSTM win).
    When the downturn test ran, home values must also pass it; when it found no downturn window at all, home values cannot pass."""
    out = {}
    for key in TARGETS:
        record = methods.get(key, {})
        dt = None
        if tested and key.startswith('home'):
            dt = (downturn or {}).get('series', {}).get(key) or {'lstm': None, 'statistical': None}
        out[key] = {'lstm_error': record.get('lstm_error'), 'baseline_error': record.get('baseline_error'), 'limit': record.get('error_limit'),
                    'method': record.get('method', 'none'), 'lstm_qualified': record.get('method') == 'lstm', 'accepted': record.get('method', 'none') != 'none',
                    'downturn_lstm': (dt or {}).get('lstm'), 'downturn_baseline': (dt or {}).get('statistical'), 'downturn_factor': factor, 'reason': record.get('reason', ''),
                    'score': forecast_score(record, dt, factor)}
    return out


def window_loss(judged):
    """The worst forecast decides; the average breaks ties so the optimizer still sees progress on the others."""
    scores = [judged[k]['score'] for k in TARGETS]
    return max(scores) + 0.05 * sum(scores) / len(scores)


def train_and_score(rows, extras, settings, epochs, seed, cut, with_downturn, threads=1, progress=lambda _: None):
    """Train once on the data up to `cut` months before the end, then score it with the website's own rules."""
    from marketmirror.forecasting import five_series as fs
    from marketmirror.forecasting.test_settings import TestSettings
    months, a, series, _ = fs.prepare(rows, tuple(extras))
    if cut:
        months, a = months[:-cut], a[:-cut]
        series = {k: {m: v for m, v in s.items() if m <= months[-1]} for k, s in series.items()}
    tr, va = fs.split(a, settings.lookback)
    net, mean, sd, _ = fs.fit_model(a[:va], settings, epochs, tr, va, seed=seed, torch_threads=threads, progress=progress)
    test = TestSettings()
    methods, _ = fs.score(net, a, settings, mean, sd, tr, va, series, test=test)
    downturn = fs.downturn_test(a, series, months, settings, epochs, progress, validation_end=va, seed=seed, test=test) if with_downturn else None
    if with_downturn:
        fs.qualify(methods, downturn, test)
    return {'methods': methods, 'downturn': downturn, 'factor': test.downturn_factor, 'test_months': [months[va], months[-1]], 'with_downturn': with_downturn}


def evaluate(rows, extras, params, epochs, seed, cuts, report=None, trainer=train_and_score, threads=1, guard=None):
    """Run every window in turn, each tested as the website tests a model (holdout score, then the downturn test for home values); report(step, value) may stop a clearly losing run early (raises to prune); guard stops one over the memory cap."""
    settings, epochs = settings_of(params, epochs)
    chosen = [k for k in extras if params.get('use_' + k)]
    windows, losses = [], []
    for step, cut in enumerate(cuts):
        result = trainer(rows, chosen, settings, epochs, seed, cut, True, threads, guard or (lambda _: None))
        judged = judge(result['methods'], result['downturn'], result['factor'], result['with_downturn'])
        losses.append(window_loss(judged))
        windows.append({'cut': cut, 'test_months': result['test_months'], 'downturn_tested': result['with_downturn'], 'forecasts': judged})
        if report:
            report(step, sum(losses) / len(losses))
    return {'value': sum(losses) / len(losses), 'windows': windows, 'settings': asdict(settings), 'epochs': epochs, 'inputs': chosen}


def counts(windows):
    """Forecasts where the LSTM qualified in every window, and forecasts accepted in every window: the same forecast has to pass each time,
    so a run that passes rent in one window and stocks in another counts neither."""
    return (sum(all(w['forecasts'][k]['lstm_qualified'] for w in windows) for k in TARGETS) if windows else 0,
            sum(all(w['forecasts'][k]['accepted'] for w in windows) for k in TARGETS) if windows else 0)


def recount(rows):
    """Runs saved before the count above was fixed stored the old count; it is worked out again from each run's saved windows."""
    for r in rows:
        try:
            windows = json.loads(r.get('detail') or '[]')
        except ValueError:
            continue
        if windows:
            r['lstm_qualified'], r['accepted'] = counts(windows)
    return rows


# ---------- the saved runs ----------

class Runs:
    """One row per run: inputs, settings, seed, data and code versions, windows, and each forecast's errors and scores."""
    NUMBERS = {'trial': 'INTEGER', 'seconds': 'REAL', 'epochs': 'INTEGER', 'seed': 'INTEGER', 'value': 'REAL', 'lstm_qualified': 'INTEGER', 'accepted': 'INTEGER'}
    COLUMNS = ('key', 'study', 'trial', 'stage', 'started', 'seconds', 'data_version', 'code_version', 'windows', 'epochs', 'seed', 'inputs', 'settings',
               'value', 'lstm_qualified', 'accepted', 'forecasts', 'detail', 'status')

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as c:
            c.execute('CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, ' + ', '.join(f'{k} {self.NUMBERS.get(k, "TEXT")}' for k in self.COLUMNS) + ')')
            c.execute('CREATE INDEX IF NOT EXISTS runs_key ON runs (key)')

    @contextmanager
    def db(self):
        """One connection per use, committed and always closed."""
        connection = sqlite3.connect(self.path, timeout=60)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def key(params, seed, data_version, code_version, cuts, epochs, stage):
        """Runs are reused only when every one of these matches, so their scores are comparable."""
        return hashlib.sha256(json.dumps([params, seed, data_version, code_version, list(cuts), epochs, stage], sort_keys=True, default=str).encode()).hexdigest()

    def find(self, key):
        with self.db() as c:
            c.row_factory = sqlite3.Row
            row = c.execute("SELECT * FROM runs WHERE key = ? AND status = 'complete' ORDER BY id DESC LIMIT 1", (key,)).fetchone()
        return dict(row) if row else None

    def add(self, **row):
        with self.db() as c:
            c.execute(f'INSERT INTO runs ({", ".join(self.COLUMNS)}) VALUES ({", ".join("?" * len(self.COLUMNS))})', [row.get(k) for k in self.COLUMNS])

    def all(self, stage=None):
        with self.db() as c:
            c.row_factory = sqlite3.Row
            rows = c.execute('SELECT * FROM runs' + (' WHERE stage = ?' if stage else '') + ' ORDER BY id', (stage,) if stage else ()).fetchall()
        return [dict(r) for r in rows]


def record(runs, key, study, trial, stage, began, data_version, code, cuts, seed, params, result, status='complete'):
    lstm, accepted = counts(result['windows']) if result.get('windows') else (0, 0)
    worst = {k: max(w['forecasts'][k]['score'] for w in result['windows']) for k in TARGETS} if result.get('windows') else {}
    runs.add(key=key, study=study, trial=trial, stage=stage, started=datetime.fromtimestamp(began).strftime('%Y-%m-%dT%H:%M:%S'), seconds=round(time.time() - began, 1),
             data_version=data_version, code_version=code, windows=json.dumps(list(cuts)), epochs=result.get('epochs'), seed=seed,
             inputs=json.dumps(result.get('inputs', [])), settings=json.dumps({'params': params, 'settings': result.get('settings')}),
             value=result.get('value'), lstm_qualified=lstm, accepted=accepted, forecasts=json.dumps(worst), detail=json.dumps(result.get('windows', [])), status=status)


# ---------- the search ----------

def top_lookback(months, o):
    return max(o.lookback[0], min(o.lookback[1], months // 5))


def space(trial, extras, months, o):
    """What the optimizer may change, within the ranges in tuner.ini."""
    params = {'learning_rate': trial.suggest_float('learning_rate', *o.learning_rate, log=True), 'hidden': trial.suggest_int('hidden', *o.hidden, log=True),
              'layers': trial.suggest_int('layers', *o.layers), 'lookback': trial.suggest_int('lookback', o.lookback[0], top_lookback(months, o)),
              'patience': trial.suggest_int('patience', *o.patience), 'optimizer': trial.suggest_categorical('optimizer', o.optimizers),
              'output_head': trial.suggest_categorical('output_head', o.output_heads), 'automatic': trial.suggest_categorical('automatic', [True, False]),
              'recovery_factor': trial.suggest_float('recovery_factor', .3, .8), 'bias': trial.suggest_categorical('bias', [True, False]),
              'weight_range': trial.suggest_float('weight_range', *o.init_range), 'bias_range': trial.suggest_float('bias_range', *o.init_range),
              'optimizer_preset': trial.suggest_categorical('optimizer_preset', o.presets), 'start_from': trial.suggest_categorical('start_from', o.start_from)}
    for k in extras:
        params['use_' + k] = trial.suggest_categorical('use_' + k, [False, True])
    return params


def from_saved(saved, extras, months, o):
    """A saved model's recipe as search parameters, fitted into the ranges in tuner.ini, so the search starts where the best models already are."""
    from marketmirror.forecasting.training_settings import TrainingSettings, preset_of
    st = saved['settings']
    clamp = lambda lo_hi, v: max(lo_hi[0], min(lo_hi[1], v))
    pick = lambda value, choices: value if value in choices else choices[0]
    try:
        preset = preset_of(TrainingSettings(**{k: v for k, v in st.items() if k in TrainingSettings.__dataclass_fields__}))
    except (TypeError, ValueError):
        preset = o.presets[0]
    params = {'learning_rate': clamp(o.learning_rate, float(st.get('learning_rate', 1e-4))), 'hidden': clamp(o.hidden, int(st.get('hidden', 32))),
              'layers': clamp(o.layers, int(st.get('layers', 1))), 'lookback': clamp((o.lookback[0], top_lookback(months, o)), int(st.get('lookback', 24))),
              'patience': clamp(o.patience, int(st.get('patience', 20))), 'optimizer': pick(st.get('optimizer'), o.optimizers),
              'output_head': pick(st.get('output_head'), o.output_heads), 'automatic': bool(st.get('automatic', True)),
              'recovery_factor': clamp((.3, .8), float(st.get('recovery_factor', .5))), 'bias': bool(st.get('bias', True)),
              'weight_range': clamp(o.init_range, abs(float(st.get('weight_max', .18)))), 'bias_range': clamp(o.init_range, abs(float(st.get('bias_max', .18)))),
              'optimizer_preset': pick(preset, o.presets), 'start_from': pick(st.get('start_from'), o.start_from)}
    for k in extras:
        params['use_' + k] = k in saved['inputs']
    return params


def varied_starts(extras, months, o):
    """The first runs: deliberately different shapes, so the optimizer starts from a spread instead of luck."""
    look = (o.lookback[0], top_lookback(months, o))
    clamp = lambda lo_hi, v: max(lo_hi[0], min(lo_hi[1], v))
    base = {'learning_rate': clamp(o.learning_rate, 1e-4), 'hidden': clamp(o.hidden, 32), 'layers': o.layers[0], 'lookback': clamp(look, 24),
            'patience': clamp(o.patience, 20), 'optimizer': o.optimizers[0], 'output_head': o.output_heads[0], 'automatic': True, 'recovery_factor': .5, 'bias': True,
            'weight_range': clamp(o.init_range, .18), 'bias_range': clamp(o.init_range, .18), 'optimizer_preset': o.presets[0], 'start_from': o.start_from[0]}
    off = {'use_' + k: False for k in extras}
    other = o.start_from[-1]
    shapes = [{}, {'start_from': other}, {'hidden': clamp(o.hidden, 8), 'lookback': clamp(look, 12)},
              {'hidden': clamp(o.hidden, 96), 'layers': clamp(o.layers, 2), 'learning_rate': clamp(o.learning_rate, 3e-4)},
              {'layers': clamp(o.layers, 3), 'hidden': clamp(o.hidden, 16)}, {'lookback': look[1], 'learning_rate': clamp(o.learning_rate, 5e-5)},
              {'optimizer': o.optimizers[-1], 'optimizer_preset': o.presets[-1]}, {'output_head': o.output_heads[-1], 'start_from': other},
              {'learning_rate': clamp(o.learning_rate, 1e-3), 'automatic': False}, {'hidden': clamp(o.hidden, 12), 'lookback': clamp(look, 36), 'start_from': other}]
    out = [{**base, **off, **s} for s in shapes]
    for k in extras:  # each extra input alone, on both starting points
        out.append({**base, **off, 'use_' + k: True})
        out.append({**base, **off, 'use_' + k: True, 'start_from': other})
    unique = []
    for p in out:
        if p not in unique:
            unique.append(p)
    return unique


def allowed(params, extras, o, any_inputs=False, epochs=None):
    """Settings outside the limits in tuner.ini are never trained: too many inputs (not in random mode), or too heavy for the server."""
    from marketmirror.forecasting.training_settings import size_estimate
    chosen = sum(1 for k in extras if params.get('use_' + k))
    if chosen > o.max_extra_inputs and not any_inputs:
        return f'more than {o.max_extra_inputs} extra inputs'
    size = size_estimate(params['hidden'], params['layers'], params['lookback'], inputs=5 + chosen, epochs=epochs or o.epochs)
    if o.fit_server and (size['heavy'] or size['too_big']):
        return 'too heavy for the server'
    if o.max_memory_mb and BASE_MB + size['memory_mb'] > o.max_memory_mb:
        return f'needs about {BASE_MB + size["memory_mb"]:,.0f} MB, over the {o.max_memory_mb} MB cap'
    return None


def search_inputs(data, o):
    pool = data['inputs']
    if o.allowed_inputs:
        pool = [k for k in pool if k in o.allowed_inputs]
    return [k for k in pool if k not in o.never_inputs]


def downturn_start(rows):
    """The first month of the housing downturn the website's test uses on this data (its validation ends 24 months before the data does),
    or None when the data has no qualifying downturn. Found with the shortest lookback, so no lookback a run might pick can reach an earlier one."""
    from marketmirror.forecasting import five_series as fs
    try:
        months, a, _, _ = fs.prepare(rows)
        i = fs.downturn_window(a, 1, len(a) - 24)
    except ValueError:
        return None
    return months[i] if i is not None else None


def search_rows(data, o):
    """The months the search may use: everything before the newest held-out months and before the website's downturn test period (NFR-MOD-02)."""
    months = sorted({r['month'] for r in data['rows']})
    last = months[-o.hold_months - 1] if o.hold_months else months[-1]
    start = downturn_start(data['rows'])
    if start and start <= last:
        last = max(m for m in months if m < start)
    return [r for r in data['rows'] if r['month'] <= last], sum(1 for m in months if m <= last)


def confirm(params, trial, data, extras, o, runs, code, trainer, progress=say):
    """A passing run trained again with fresh seeds on all the data, newest months included, and tested as the website tests a model."""
    results = []
    for n in range(o.confirm_seeds):
        seed = o.seed_base + 500000 + 7919 * n + trial
        key = Runs.key(params, seed, data['version'], code, (0,), o.epochs, 'final')
        seen = runs.find(key)
        began = time.time()
        if seen:
            result = {'value': seen['value'], 'windows': json.loads(seen['detail'])}
        else:
            try:
                result = evaluate(data['rows'], extras, params, o.epochs, seed, (0,), None, trainer, o.threads, memory_guard(o.max_memory_mb))
            except OverMemory as exc:
                record(runs, key + '-memory', o.study, trial, 'final', began, data['version'], code, (0,), seed, params, {}, f'failed: {exc}')
                progress(f'  Check of run {trial} with seed {seed} stopped: {exc}')
                results.append({'trial': trial, 'seed': seed, 'value': None, 'lstm': 0, 'accepted': 0})
                break
            record(runs, key, o.study, trial, 'final', began, data['version'], code, (0,), seed, params, result)
        lstm, accepted = counts(result['windows'])
        results.append({'trial': trial, 'seed': seed, 'value': result['value'], 'lstm': lstm, 'accepted': accepted})
        progress(f'  Check of run {trial} with fresh seed {seed} on all the data: LSTM qualified {lstm} of 5, accepted {accepted} of 5')
        if lstm < o.required:
            break
    return results


def run(o, trainer=train_and_score, progress=say, live=None, local=None, random_models=0):
    """Search until a run passes, is confirmed with fresh seeds on months it never saw, and its settings file is written; or until a limit.
    With random_models (beta): that many runs with every setting picked at random in its range and each extra input on or off by its own coin
    flip (a 50% chance each, with no limit on how many); no optimizer, no early stopping; tested and logged the same way, as stage "random"."""
    import optuna
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    if o.nice and hasattr(os, 'nice'):
        os.nice(o.nice)  # lower priority, so the website and its own jobs come first
    data = get_data(o, progress, live, local)
    if live and o.source == 'live':
        # The starting models are read again at every start, so a model deleted on the website since the data was copied is never used.
        try:
            data['saved'] = saved_models(live())
        except Exception as exc:  # the website database is only read here; if it cannot be reached the search still starts
            progress(f'Could not read the saved models from the website ({type(exc).__name__}); starting from the varied spread.')
            data['saved'] = []
    code = code_version()
    extras = search_inputs(data, o)
    rows, months = search_rows(data, o)
    cuts = o.windows
    runs = Runs(o.runs_file)
    o.stop_file.unlink(missing_ok=True)
    storage = optuna.storages.RDBStorage(f'sqlite:///{o.optuna_file}', engine_kwargs={'connect_args': {'timeout': 60}})
    stage = 'random' if random_models else 'search'
    if random_models:
        # No optimizer: each run's own seed picks everything (random_params); the study only numbers the runs.
        sampler, pruner = optuna.samplers.RandomSampler(), optuna.pruners.NopPruner()
        study = optuna.create_study(study_name=f'{o.study}-random-{code}', storage=storage, direction='minimize', sampler=sampler, pruner=pruner, load_if_exists=True)
    else:
        sampler = optuna.samplers.TPESampler(n_startup_trials=o.startup_runs, multivariate=True)
        pruner = optuna.pruners.MedianPruner(n_startup_trials=max(5, o.startup_runs // 2), n_warmup_steps=0)
        study = optuna.create_study(study_name=f'{o.study}-{code}', storage=storage, direction='minimize', sampler=sampler, pruner=pruner, load_if_exists=True)
    if not study.trials and not random_models:
        # First the website's best saved models, then a deliberate spread; after that the optimizer chooses.
        starts = [from_saved(m, extras, months, o) for m in data.get('saved', [])[:o.saved_starts]] + varied_starts(extras, months, o)
        for p in [p for i, p in enumerate(starts) if p not in starts[:i]]:
            study.enqueue_trial(p, skip_if_exists=True)
        if data.get('saved') and o.saved_starts:
            progress('Starting from the saved models: ' + ', '.join(f'{m["model"]} (LSTM {m["lstm"]} of 5)' for m in data['saved'][:o.saved_starts]))
    state = {'found': None, 'checked': set(), 'since_recheck': 0, 'started': time.time(), 'params': {}}
    if random_models:
        progress(f'Random models (beta): {random_models} runs, made as the website\'s Random makes them: every setting random between its lowest and highest '
                 f'value, every on or off a 50% coin flip (each extra input too), each run with its own seed.')
    progress(f'Study "{o.study}": data {data["version"]}, code {code}, {o.epochs} epochs, extra inputs to try: {", ".join(extras) or "none"}; '
             f'search windows {list(cuts)} months back; newest {o.hold_months} months kept for the checks; need {o.required} of 5 LSTM forecasts. '
             f'Limits: {o.max_hours or "no"} hours, {o.max_runs or "no"} runs, {o.max_memory_mb or "no"} MB memory; waits while the server is over '
             f'{o.server_ram_percent:g}% memory. To stop: python tools/tuner/tuner.py stop')

    def random_params(seed):
        """A random model, exactly as the website's Random makes one: its seed decides each input's coin flip and every setting in its full range."""
        import random as _random
        from marketmirror.forecasting.training_settings import coin_inputs, random_settings
        rng = _random.Random(seed)
        chosen = coin_inputs(extras, rng)
        form = random_settings(months, 2 * (5 + len(chosen)), rng)
        return {'form': form, 'hidden': int(form['hidden']), 'layers': int(form['layers']), 'lookback': int(form['lookback']),
                **{'use_' + k: k in chosen for k in extras}}

    def objective(trial):
        params = random_params(o.seed_base + 900000 + trial.number) if random_models else space(trial, extras, months, o)
        why = allowed(params, extras, o, any_inputs=bool(random_models), epochs=int(params['form']['epochs']) if random_models else None)
        if why:
            raise optuna.TrialPruned(why)
        state['params'][trial.number] = params
        seed = o.seed_base + trial.number + (900000 if random_models else 0)  # a random run's seed also picked its settings
        key = Runs.key(params, seed, data['version'], code, cuts, o.epochs, stage)
        seen = runs.find(key)
        if seen:
            progress(f'Run {trial.number}: same settings, seed, data and code as an earlier run; reusing its score {seen["value"]:.3f}')
            trial.set_user_attr('lstm_qualified', seen['lstm_qualified'])
            return seen['value']
        wait_for_room(o, progress)
        began = time.time()

        def report(step, value):
            trial.report(value, step)
            if trial.should_prune():
                raise optuna.TrialPruned(f'stopped after window {step + 1}: {value:.3f} is behind most runs')
        try:
            result = evaluate(rows, extras, params, o.epochs, seed, cuts, report, trainer, o.threads, memory_guard(o.max_memory_mb))
        except OverMemory as exc:
            record(runs, key + '-memory', o.study, trial.number, stage, began, data['version'], code, cuts, seed, params, {}, f'failed: {exc}')
            progress(f'Run {trial.number} stopped: {exc}')
            raise optuna.TrialPruned(str(exc))
        except optuna.TrialPruned:
            record(runs, key + '-stopped', o.study, trial.number, stage, began, data['version'], code, cuts, seed, params, {}, 'stopped early')
            raise
        except ValueError as exc:
            record(runs, key + '-failed', o.study, trial.number, stage, began, data['version'], code, cuts, seed, params, {}, 'failed: ' + str(exc)[:200])
            progress(f'Run {trial.number} failed: {str(exc)[:200]}')
            raise optuna.TrialPruned(str(exc))
        record(runs, key, o.study, trial.number, stage, began, data['version'], code, cuts, seed, params, result)
        lstm, accepted = counts(result['windows'])
        trial.set_user_attr('lstm_qualified', lstm)
        worst = max(TARGETS, key=lambda k: max(w['forecasts'][k]['score'] for w in result['windows']))
        progress(f'{"Random run" if random_models else "Run"} {trial.number}: score {result["value"]:.3f} (1.0 or less = all pass), LSTM qualified {lstm} of 5, accepted {accepted} of 5; '
                 f'furthest from passing: {NAMES[worst]}; inputs: {", ".join(result["inputs"]) or "none"}; {time.time() - began:.0f} s')
        if lstm >= o.required and not random_models and not state['checked']:
            progress(f'Run {trial.number} passed every search window. Its one final check: the newest months and the downturn, with fresh seeds...')
            check(params, trial.number)
        return result['value']

    def check(params, number):
        state['checked'].add(number)
        finals = confirm(params, number, data, extras, o, runs, code, trainer, progress)
        if len(finals) == o.confirm_seeds and all(f['lstm'] >= o.required for f in finals):
            state['found'] = number

    def after(study, trial):
        write_report(o, runs, data, code, state)
        if state['checked'] and state['found'] is None:
            # The held-out months are looked at once: after the final check the search stops, pass or fail (NFR-MOD-02).
            number = next(iter(state['checked']))
            progress(f'Run {number} did not pass its final check on the newest months. The search stops here, so the held-out months never pick '
                     f'between runs. Change the search (study name, ranges or inputs) in tuner.ini to try again; see {o.report_file}.')
            study.stop()
        elif state['found'] is not None:
            out = export(runs, o, trial_number=state['found'])
            progress(f'Found: run {state["found"]} qualified on {o.required} of 5 forecasts in every search window and on the newest months with '
                     f'{o.confirm_seeds} fresh seeds. Settings file: {out}')
            study.stop()
        elif o.stop_file.exists():
            progress('Stop requested: stopping after this run.')
            study.stop()

    try:
        study.optimize(objective, n_trials=random_models or o.max_runs or None, timeout=o.max_hours * 3600 if o.max_hours else None, callbacks=[after], catch=(RuntimeError,))
    finally:
        storage.engine.dispose()  # close the optimizer's database file
    write_report(o, runs, data, code, state)
    if random_models:
        mine = recount([r for r in runs.all() if r['stage'] == 'random' and r['code_version'] == code and r['status'] == 'complete'])
        best = min(mine, key=closeness, default=None)
        progress(f'Random models done: {len(mine)} finished so far' + (f'; the closest is random run {best["trial"]} (LSTM qualified {best["lstm_qualified"]} of 5 '
                 f'in every window, score {best["value"]:.3f}). Every run is in {o.home / "model_tests.csv"}.' if best else '.'))
        return state
    if state['found'] is None:
        progress(f'Stopped without a confirmed {o.required} of 5. See {o.report_file} for which forecasts missed and by how much.')
    return state


# ---------- reports and export ----------

def miss_reason(k, f):
    """Why one forecast did not qualify, with the amounts; the rules are never relaxed."""
    unit = ' points' if k == 'stock' else '%'
    if f['lstm_error'] is None:
        return 'could not be scored (not enough data)'
    why = []
    if f['baseline_error'] is not None and f['lstm_error'] > f['baseline_error']:
        why.append(f'missed the baseline by {f["lstm_error"] - f["baseline_error"]:.2f}{unit} ({f["lstm_error"]:.2f} vs {f["baseline_error"]:.2f})')
    if f['limit'] and f['lstm_error'] > f['limit']:
        why.append(f'over the {f["limit"]:g}{unit} limit by {f["lstm_error"] - f["limit"]:.2f}{unit}')
    if k.startswith('home') and f['downturn_lstm'] is not None and f['downturn_baseline'] is not None and f['downturn_lstm'] > f['downturn_baseline']:
        why.append(f'downturn test: LSTM {f["downturn_lstm"]:.2f}% vs baseline {f["downturn_baseline"]:.2f}%')
    reason = f.get('reason') or ''
    if not why and 'downturn' in reason:
        why.append('downturn test: ' + reason.split('; ')[0])
    return '; '.join(why) or 'see the run detail in runs.csv'


def miss_lines(forecasts):
    """Each forecast: qualified, or which way it missed and by how much."""
    lines = []
    for k in TARGETS:
        f = forecasts[k]
        unit = ' points' if k == 'stock' else '%'
        if f['lstm_qualified']:
            lines.append(f'  {NAMES[k]}: LSTM qualified (error {f["lstm_error"]:.2f}{unit}, baseline {f["baseline_error"]:.2f}{unit}, limit {f["limit"]:g}{unit})')
        else:
            lines.append(f'  {NAMES[k]}: LSTM did not qualify - {miss_reason(k, f)}' + (' (baseline in use)' if f['accepted'] else ''))
    return lines


def settings_line(run):
    params = json.loads(run['settings'])['params']
    return ('    Inputs: ' + (', '.join(json.loads(run['inputs'])) or 'none') + '\n    Settings: '
            + ', '.join(f'{k}={v}' for k, v in sorted(params.items()) if not k.startswith('use_')))


def forecast_line(k, f):
    unit = ' points' if k == 'stock' else '%'
    if f['lstm_error'] is None:
        return 'could not be scored (not enough data)'
    text = f'LSTM error {f["lstm_error"]:.2f}{unit}, baseline {f["baseline_error"]:.2f}{unit}, limit {f["limit"]:g}{unit}'
    if k.startswith('home') and f['downturn_lstm'] is not None and f['downturn_baseline'] is not None:
        text += f'; downturn LSTM {f["downturn_lstm"]:.2f}% vs baseline {f["downturn_baseline"]:.2f}%'
    return text + ('; LSTM qualified' if f['lstm_qualified'] else '; ' + miss_reason(k, f))


def closeness(r):
    """Most LSTM forecasts qualified in every window first, then the lowest score, then the lowest total distance across the five forecasts."""
    return (-(r['lstm_qualified'] or 0), r['value'], sum(json.loads(r['forecasts']).values()))


def write_report(o, runs, data, code, state=None):
    """report.txt keeps only the run closest to meeting every requirement so far: most forecasts qualified in every window, then the lowest score.
    finalists.txt keeps only the best check on the newest months so far. Both are rewritten after every run."""
    state = state or {}
    rows = recount([r for r in runs.all() if r['code_version'] == code])  # runs scored by older rules are kept in runs.sqlite but never compared
    done = [r for r in rows if r['status'] == 'complete' and r['stage'] == 'search']
    finals = [r for r in rows if r['status'] == 'complete' and r['stage'] == 'final']
    hours = (time.time() - state['started']) / 3600 if state.get('started') else None
    lines = [f'Market Mirror settings finder - best settings so far - {datetime.now().strftime("%Y-%m-%d %H:%M")}',
             f'Study {o.study}; data version {data["version"]}; code {code}; {o.epochs} epochs; need {o.required} of 5 LSTM forecasts.',
             f'{len(done)} runs finished, {sum(r["status"] != "complete" for r in rows)} stopped early, skipped or failed, {len(finals)} checks on the newest months'
             + (f'; {hours:.1f} hours this session.' if hours is not None else '.'),
             'A forecast passes when its LSTM error is under both its baseline and its limit (and, for home values, under the baseline in the downturn test).']
    if state.get('found') is not None:
        lines += ['', f'FOUND: run {state["found"]} passed every search window and the newest months with fresh seeds. Its settings file is in {o.home}.']
    if not done:
        lines += ['', 'No finished runs yet.']
    else:
        best = min(done, key=closeness)
        lines += ['', f'BEST OVERALL: run {best["trial"]} - LSTM qualified {best["lstm_qualified"]} of 5 in every window, accepted {best["accepted"]} of 5, score {best["value"]:.3f} (1.0 or less = all pass)',
                  settings_line(best), '    How close each forecast is (its worst window decides):']
        windows = json.loads(best['detail'])
        for k in TARGETS:
            worst = max(windows, key=lambda w: w['forecasts'][k]['score'])
            score = worst['forecasts'][k]['score']
            lines += [f'      {NAMES[k]}: {"passes" if score <= 1 else f"{(score - 1) * 100:.0f}% from passing"} '
                      f'(test months {worst["test_months"][0]} to {worst["test_months"][1]})',
                      f'        {forecast_line(k, worst["forecasts"][k])}']
    o.report_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        write_log(runs, o.home / 'model_tests.csv')
    except (OSError, ValueError, KeyError) as exc:  # the test log never stops the search
        say(f'Could not write model_tests.csv: {exc}')
    o.report_file.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    flines = [f'Best check on the newest months so far (fresh seed, all the data, tested as the website tests) - {datetime.now().strftime("%Y-%m-%d %H:%M")}']
    if finals:
        r = min(finals, key=lambda r: (-(r['lstm_qualified'] or 0), r['value']))
        window = json.loads(r['detail'])[0]
        flines += ['', f'Run {r["trial"]}, seed {r["seed"]}: LSTM qualified {r["lstm_qualified"]} of 5, accepted {r["accepted"]} of 5 '
                   f'(test months {window["test_months"][0]} to {window["test_months"][1]}; {len(finals)} checks so far)', settings_line(r)]
        flines += miss_lines(window['forecasts'])
    else:
        flines += ['', 'No checks yet.']
    o.finalists_file.write_text('\n'.join(flines) + '\n', encoding='utf-8')
    return o.report_file


def export(runs, o, trial_number=None, out=None):
    """A settings file for Admin > Train > Import settings (the same format as Download settings)."""
    from marketmirror.forecasting.training_settings import SAVED
    code = code_version()
    pool = recount([r for r in runs.all() if r['status'] == 'complete' and r['code_version'] == code])  # run numbers start again with each rules version
    if trial_number is not None:
        pool = [r for r in pool if r['trial'] == trial_number]
    if not pool:
        raise SystemExit('No finished run to export.')
    finals = [r for r in pool if r['stage'] == 'final']
    chosen = min(finals or pool, key=lambda r: (-(r['lstm_qualified'] or 0), r['value']))
    saved = json.loads(chosen['settings'])['settings']
    recipe = {'format': 'market-mirror-training-settings', 'version': 1, 'epochs': chosen['epochs'], 'settings': {k: saved[k] for k in SAVED if k in saved},
              'inputs': json.loads(chosen['inputs']), 'found_by': {'tool': 'tools/tuner', 'study': chosen['study'], 'run': chosen['trial'], 'seed': chosen['seed'],
              'lstm_qualified': chosen['lstm_qualified'], 'data_version': chosen['data_version'], 'code_version': chosen['code_version']}}
    path = Path(out or o.home / f'settings-run-{chosen["trial"]}.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(recipe, indent=2), encoding='utf-8')
    return path


LOG_SETTINGS = ('learning_rate', 'hidden', 'layers', 'lookback', 'patience', 'optimizer', 'optimizer_preset', 'output_head', 'start_from', 'automatic',
                'recovery_factor', 'bias', 'weight_range', 'bias_range')
LOG_FIELDS = (['record', 'model_type', 'run', 'study', 'stage', 'status', 'started', 'seconds', 'rules_and_code_version', 'data_version', 'seed', 'epochs', 'extra_inputs']
              + list(LOG_SETTINGS) + ['other_settings', 'window_months_back', 'test_first_month', 'test_last_month', 'downturn_test_run', 'forecast', 'unit',
                                      'lstm_error', 'baseline_error', 'limit', 'lstm_beats_baseline', 'lstm_within_limit', 'downturn_lstm_error', 'downturn_baseline_error',
                                      'downturn_allowance_factor', 'downturn_result', 'method_used', 'lstm_qualified', 'accepted', 'forecast_score', 'reason',
                                      'run_score', 'run_lstm_qualified_every_window', 'run_accepted_every_window'])
LOG_README = """Market Mirror settings finder - model test log (model_tests.csv)

Every model test the settings finder has run, kept for checking and peer review. The finder rewrites this file from runtime/tuner/runs.sqlite
after each run, so it always holds every run, including runs that failed, were skipped or were stopped early, and runs scored under older rules.

One row per run, per test window, per forecast. A run tested on 3 windows has 15 rows (3 windows x 5 forecasts). A run with no results
(failed, skipped or stopped early) has one row with its status and settings and empty result columns.

How a forecast is tested (the same test the website uses, in marketmirror/forecasting/five_series.py):
  1. Holdout: the model forecasts 12 months ahead on months it never saw. Home values and rent use MAPE (average miss in percent);
     stock returns use MAE (average miss in percentage points). The simple baseline is a trend forecast.
  2. The LSTM qualifies only when its error is below the baseline's AND within the limit.
  3. Home values must also pass the housing downturn test: the model is refit on the months before an earlier housing decline and must
     forecast through it with an error no more than the baseline's times the downturn allowance factor. No earlier decline in the window
     means home values cannot pass (missing evidence is not a pass).
  4. A forecast that does not qualify uses the baseline if the baseline is within the limit ("accepted"); a baseline is not an LSTM win.

Stages: random = a beta run made like the website's Random: every setting random between its lowest and highest value, every on or off
setting (each extra input too) a 50% coin flip, all decided by the run's seed (the seed column), so the seed remakes it; same windows and test;
search = the three search windows (0, 12 and 24 months back from the newest months kept aside); final = a check on the newest
months the search never saw, with a fresh seed. rules_and_code_version changes when the website's training or test code or the finder's
scoring rules change; compare runs only within one version.

Columns:
  record                        row number in this file
  model_type                    LSTM (a column so other model types can be logged the same way later)
  run, study, stage, status     the finder's run number (numbers restart with each rules version), study name, search or final, complete/failed/stopped
  started, seconds              when the run started (server time) and how long it took
  rules_and_code_version        fingerprint of the training, test and scoring rules
  data_version                  fingerprint of the verified data copied from the website database
  seed, epochs                  the random seed and the fewest epochs per round
  extra_inputs                  extra indicators the model used, separated by ";" (empty: only the five market series)
  learning_rate ... bias_range  the training settings, named as in the finder (see the website Train form for the same settings)
  other_settings                any other settings, as JSON
  window_months_back            how many months back from the search end this window ends (0, 12, 24); empty for final checks
  test_first_month, test_last_month   the months the forecast was tested on
  downturn_test_run             yes if the housing downturn test ran in this window
  forecast, unit                home, home_lower, home_upper, rent or stock; % or points
  lstm_error, baseline_error, limit   the holdout errors and the allowed error
  lstm_beats_baseline, lstm_within_limit   yes/no
  downturn_lstm_error, downturn_baseline_error, downturn_allowance_factor, downturn_result   home values only: passed, failed,
                                no downturn found, not enough data or not run
  method_used                   lstm, statistical (the baseline) or none
  lstm_qualified, accepted      yes/no, as decided by the website's rules
  forecast_score                the finder's distance from passing: 1.0 or less passes; it is a search aid, not part of the website's test
  reason                        the website's own explanation
  run_score, run_lstm_qualified_every_window, run_accepted_every_window   the whole run: its score and how many forecasts passed in every window
"""


def downturn_result(key, f, tested):
    """A home value forecast's downturn test result, in words."""
    if not key.startswith('home'):
        return ''
    if not tested:
        return 'not run'
    reason = f.get('reason') or ''
    if 'no qualifying independent' in reason:
        return 'no downturn found'
    if 'insufficient downturn coverage' in reason:
        return 'not enough data'
    lstm, base = f.get('downturn_lstm'), f.get('downturn_baseline')
    if lstm is None or base is None:
        return 'not run'
    return 'passed' if lstm <= base * (f.get('downturn_factor') or 1.0) else 'failed'


def write_log(runs, out):
    """Every model test as one row per run, window and forecast (model_tests.csv), with a README describing the columns."""
    yes = lambda v: '' if v is None else ('yes' if v else 'no')
    rows = recount(runs.all())
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + '.tmp')
    number = 0
    with tmp.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=LOG_FIELDS, extrasaction='ignore')
        w.writeheader()
        for r in rows:
            params = (json.loads(r['settings'] or '{}') or {}).get('params') or {}
            base = {'model_type': 'LSTM', 'run': r['trial'], 'study': r['study'], 'stage': r['stage'], 'status': r['status'], 'started': r['started'],
                    'seconds': r['seconds'], 'rules_and_code_version': r['code_version'], 'data_version': r['data_version'], 'seed': r['seed'], 'epochs': r['epochs'],
                    'extra_inputs': ';'.join(json.loads(r['inputs'] or '[]')), 'run_score': r['value'],
                    'run_lstm_qualified_every_window': r['lstm_qualified'], 'run_accepted_every_window': r['accepted']}
            form = params.get('form') or {}
            base.update({k: params.get(k, form.get(k)) for k in LOG_SETTINGS})
            if form:
                base.update(weight_range=f'{form.get("weight_min")} to {form.get("weight_max")}', bias_range=f'{form.get("bias_min")} to {form.get("bias_max")}')
            other = {k: v for k, v in (form or params).items() if k not in LOG_SETTINGS and not k.startswith('use_') and k not in ('hidden', 'layers', 'lookback')}
            base['other_settings'] = json.dumps(other, sort_keys=True) if other else ''
            windows = json.loads(r['detail'] or '[]')
            if not windows:
                number += 1
                w.writerow(dict(base, record=number))
                continue
            for window in windows:
                months = window.get('test_months') or [None, None]
                for k in TARGETS:
                    fc = window['forecasts'][k]
                    lstm, baseline, limit = fc.get('lstm_error'), fc.get('baseline_error'), fc.get('limit')
                    number += 1
                    w.writerow(dict(base, record=number, window_months_back=window.get('cut') if r['stage'] != 'final' else '', test_first_month=months[0],
                                    test_last_month=months[1], downturn_test_run=yes(window.get('downturn_tested')), forecast=k, unit='points' if k == 'stock' else '%',
                                    lstm_error=lstm, baseline_error=baseline, limit=limit,
                                    lstm_beats_baseline=yes(None if lstm is None or baseline is None else lstm < baseline),
                                    lstm_within_limit=yes(None if lstm is None or limit is None else lstm <= limit),
                                    downturn_lstm_error=fc.get('downturn_lstm'), downturn_baseline_error=fc.get('downturn_baseline'),
                                    downturn_allowance_factor=fc.get('downturn_factor') if k.startswith('home') else '',
                                    downturn_result=downturn_result(k, fc, window.get('downturn_tested')), method_used=fc.get('method'),
                                    lstm_qualified=yes(fc.get('lstm_qualified')), accepted=yes(fc.get('accepted')), forecast_score=fc.get('score'), reason=fc.get('reason', '')))
    os.replace(tmp, out)
    out.with_name('model_tests_README.txt').write_text(LOG_README, encoding='utf-8')
    return out


def write_rows(runs, out):
    """Every run as a spreadsheet: one row per run, each forecast's errors in its own columns (from the run's weakest window)."""
    fields = ['study', 'trial', 'stage', 'status', 'started', 'seconds', 'seed', 'epochs', 'data_version', 'code_version', 'windows', 'inputs', 'value', 'lstm_qualified', 'accepted']
    measures = ('lstm_error', 'baseline_error', 'limit', 'method', 'score', 'downturn_lstm', 'downturn_baseline')
    per = [f'{k}_{m}' for k in TARGETS for m in measures]
    out = Path(out)
    with out.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=fields + ['settings'] + per)
        w.writeheader()
        for r in runs.all():
            row = {k: r[k] for k in fields}
            row['settings'] = json.dumps(json.loads(r['settings'])['params'], sort_keys=True)
            windows = json.loads(r['detail'] or '[]')
            if windows:
                weakest = min(windows, key=lambda w: sum(w['forecasts'][k]['lstm_qualified'] for k in TARGETS))['forecasts']
                for k in TARGETS:
                    for m in measures:
                        row[f'{k}_{m}'] = weakest[k][m]
            w.writerow(row)
    return out


def main(argv=None, trainer=train_and_score):
    parser = argparse.ArgumentParser(description='Market Mirror settings finder: searches training settings until five forecasts qualify (never changes the live model).')
    parser.add_argument('--options', help='the options file (default runtime/tuner/tuner.ini)')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('run', help='search until a confirmed 5 of 5 is found or a limit in tuner.ini is reached')
    d = sub.add_parser('data', help='make data.json again: copy the website data read-only (live) or download everything (download)')
    d.add_argument('--source', choices=['live', 'download'])
    sub.add_parser('report', help='write report.txt and finalists.txt now and show the report')
    e = sub.add_parser('export', help='write a settings file for Admin > Import settings')
    e.add_argument('--run', type=int, default=None)
    sub.add_parser('rows', help='write every run to runs.csv')
    rnd = sub.add_parser('random', help='beta: train and test random models (every setting random, each extra input a 50%% coin flip)')
    rnd.add_argument('--models', type=int, help='how many (default: random_models in tuner.ini)')
    sub.add_parser('log', help='write every model test to model_tests.csv (one row per run, window and forecast) with model_tests_README.txt')
    sub.add_parser('stop', help='ask a running search to stop after its current run')
    args = parser.parse_args(argv)
    o = Options(args.options)
    if args.command == 'run':
        return run(o, trainer, live=live_repository)
    if args.command == 'random':
        count = args.models if args.models is not None else o.random_models
        if not 1 <= count <= 10000:
            raise SystemExit('Choose 1 to 10000 random models.')
        return run(o, trainer, live=live_repository, random_models=count)
    if args.command == 'data':
        o.data_file.unlink(missing_ok=True)
        o.source = args.source or o.source
        return get_data(o)
    if args.command == 'stop':
        o.stop_file.parent.mkdir(parents=True, exist_ok=True)
        o.stop_file.write_text('stop\n', encoding='utf-8')
        say(f'Asked the search to stop after its current run ({o.stop_file}).')
        return o.stop_file
    runs = Runs(o.runs_file)
    if args.command == 'report':
        data = json.loads(o.data_file.read_text(encoding='utf-8')) if o.data_file.exists() else {'version': 'none'}
        path = write_report(o, runs, data, code_version())
        print(path.read_text(encoding='utf-8'))
        return path
    if args.command == 'export':
        path = export(runs, o, args.run)
        say(f'Wrote {path}. Load it on the website: Admin > Models > Train > Import settings, then Train and test.')
        return path
    if args.command == 'log':
        path = write_log(runs, o.home / 'model_tests.csv')
        say(f'Wrote {path} and {path.with_name("model_tests_README.txt")}')
        return path
    path = write_rows(runs, o.home / 'runs.csv')
    say(f'Wrote {path}')
    return path


if __name__ == '__main__':
    main()
