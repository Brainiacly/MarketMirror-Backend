# /marketmirror/admin/pages/finder_results.py
"""The settings finder's results (tools/tuner), read-only, for the admin pages: every run with its settings and scores, the best so far, and a
settings file any run can be loaded from. The finder is a separate program; nothing here starts, stops or changes it, or the live model."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

TARGETS = ('home', 'home_lower', 'home_upper', 'rent', 'stock')
NAMES = {'home': 'Home values (middle)', 'home_lower': 'Home values (lower)', 'home_upper': 'Home values (upper)', 'rent': 'Rent', 'stock': 'Stock returns'}
STAGES = {'search': 'Search', 'random': 'Random (beta)', 'final': 'Check on newest months'}


def home(root):
    return Path(root) / 'runtime' / 'tuner'


def counts(windows):
    """Forecasts the LSTM passed in every window, and forecasts usable (LSTM or baseline) in every window: the same forecast each time."""
    if not windows:
        return 0, 0
    return (sum(all(w['forecasts'][k].get('lstm_qualified') for w in windows) for k in TARGETS),
            sum(all(w['forecasts'][k].get('accepted') for w in windows) for k in TARGETS))


def load(root, ident=None):
    """Every run the finder saved, newest first, or [] when the finder has not run here; with ident, only that run."""
    path = home(root) / 'runs.sqlite'
    if not path.exists():
        return []
    try:
        with sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=10) as c:
            c.row_factory = sqlite3.Row
            rows = [dict(r) for r in (c.execute('SELECT * FROM runs WHERE id = ?', (ident,)) if ident is not None else c.execute('SELECT * FROM runs ORDER BY id DESC'))]
    except sqlite3.Error:
        return []
    for r in rows:
        try:
            r['windows'] = json.loads(r.get('detail') or '[]')
        except ValueError:
            r['windows'] = []
        try:
            saved = json.loads(r.get('settings') or '{}') or {}
        except ValueError:
            saved = {}
        r['params'], r['trained_with'] = saved.get('params') or {}, saved.get('settings') or {}
        try:
            r['input_list'] = json.loads(r.get('inputs') or '[]')
        except ValueError:
            r['input_list'] = []
        if not r['input_list'] and r['status'] != 'complete':
            flags = {k[4:]: v for k, v in r['params'].items() if k.startswith('use_')}
            r['input_list'] = [k for k, v in flags.items() if v]  # stopped runs keep their choice only in the search settings
            r['inputs_unknown'] = not flags
        r['lstm_qualified'], r['accepted'] = counts(r['windows'])
        r['worst'] = {k: max(w['forecasts'][k].get('score', 99) for w in r['windows']) for k in TARGETS} if r['windows'] else {}
    return rows


def closeness(r):
    """Closest to meeting every requirement: most forecasts passed in every window, then the lowest score, then the smallest total distance."""
    return (-(r['lstm_qualified'] or 0), r['value'] if r['value'] is not None else 99, sum(r['worst'].values()) if r['worst'] else 99)


def current(rows):
    """Runs made under the newest rules version (runs scored under older rules are never compared with them)."""
    if not rows:
        return []
    version = rows[0]['code_version']
    return [r for r in rows if r['code_version'] == version]


def progress(root, rows):
    """How much the finder has tested."""
    mine = current(rows)
    done = [r for r in mine if r['status'] == 'complete']
    out = {'runs': len(mine), 'complete': sum(r['stage'] == 'search' for r in done), 'random': sum(r['stage'] == 'random' for r in done),
           'checks': sum(r['stage'] == 'final' for r in done), 'other': sum(r['status'] != 'complete' for r in mine),
           'hours': sum(r['seconds'] or 0 for r in mine) / 3600, 'older': len(rows) - len(mine), 'version': mine[0]['code_version'] if mine else None,
           'last': mine[0]['started'] if mine else None, 'stopping': (home(root) / 'STOP').exists()}
    report = home(root) / 'report.txt'
    out['report'] = datetime.fromtimestamp(report.stat().st_mtime, timezone.utc) if report.exists() else None
    return out


def best(rows, stage='search'):
    done = [r for r in current(rows) if r['status'] == 'complete' and r['stage'] == stage]
    return min(done, key=closeness, default=None)


def recipe(r):
    """A run's settings as a Market Mirror training settings file (the same file Train > Settings file > Load settings reads)."""
    from marketmirror.forecasting.training_settings import SAVED
    settings = r.get('trained_with') or {}
    if not settings:
        return None
    return {'format': 'market-mirror-training-settings', 'version': 1, 'epochs': int(r['epochs'] or 1000),
            'settings': {k: settings[k] for k in SAVED if k in settings}, 'inputs': list(r['input_list']),
            'found_by': {'tool': 'tools/tuner', 'study': r['study'], 'run': r['trial'], 'stage': r['stage'], 'seed': r['seed'],
                         'lstm_qualified_every_window': r['lstm_qualified'], 'data_version': r['data_version'], 'code_version': r['code_version']}}


def one(root, ident):
    """One run by its number (read alone, so a run's page stays quick however many runs there are), or None."""
    try:
        ident = int(ident)
    except (TypeError, ValueError):
        return None
    rows = load(root, ident)
    return rows[0] if rows else None


def find(rows, ident):
    try:
        ident = int(ident)
    except (TypeError, ValueError):
        return None
    return next((r for r in rows if r['id'] == ident), None)
