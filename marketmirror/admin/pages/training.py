# /marketmirror/admin/pages/training.py
"""TRAINING CENTER: one dashboard to set up, train, test and watch models."""
import json
import re
import time
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from marketmirror.admin import ui
from marketmirror.admin.pages.data import SERIES

EPOCH = re.compile(r'^Epoch (\d+)/(\d+): training loss ([-\d.e+naif]+); validation loss ([-\d.e+naif]+)(?:; alpha ([\d.e+-]+))?')
ALPHA = re.compile(r'^Epoch (\d+): (.+?); alpha ([\d.e+-]+) -> ([\d.e+-]+)')
STAGE = re.compile(r'^Testing (\d)/5: (.+)')
LOG_BYTES = 4_000_000


def _number(text):
    try:
        value = float(text)
        return value if value == value and abs(value) != float('inf') else None
    except ValueError:
        return None


def parse_job_log(text):
    """Read the newest job's section of the job log: epochs (main training only), alpha changes, test stages."""
    section = text[text.rfind('\n=== '):] if '\n=== ' in text else text
    title = section.strip().splitlines()[0].strip('= ').strip() if section.strip() else ''
    epochs, events, stage, maximum, phase, messages, test_messages = [], [], None, None, 'training', [], []
    alpha = None
    if 'test' in title.lower() and 'train' not in title.lower():
        phase = 'testing'
    chart, train_chart, progress_points = {}, None, []
    live_accuracy, live_downturn, live_period = None, None, None
    refits, periods = {}, []
    twin, twin_result, twin_messages, twin_live, twin_refits = {}, None, [], [], {}
    for line in section.splitlines():
        line = line.strip()
        if line.startswith('TwinRefit '):
            # The twin's retrained copies as they learn, every 20 epochs, drawn beside the model's own.
            try:
                _, label, data = line.split(' ', 2)
                epoch, total, train, check = json.loads(data)
                twin_refits.setdefault(label, {'label': 'Twin downturn copy' if label == 'downturn' else f'Twin earlier period {label}', 'total': total, 'points': []})
                twin_refits[label]['points'].append([epoch, _finite(train), _finite(check)])
            except (ValueError, TypeError):
                pass
            continue
        if line.startswith('TwinPeriod '):
            # The twin's test, period by period as it finishes, so the Test page shows both tests while they run.
            try:
                point = json.loads(line.split(' ', 1)[1])
                if isinstance(point, dict):
                    twin_live = [p for p in twin_live if not (p.get('kind') == point.get('kind') and p.get('first') == point.get('first'))] + [point]
            except ValueError:
                pass
            continue
        if line.startswith(('TwinEpoch ', 'TwinResult ')):
            # The hybrid twin, trained at the same time as the model: its loss by epoch, then its scores beside the model's.
            try:
                point = json.loads(line.split(' ', 1)[1])
                if line.startswith('TwinEpoch '):
                    twin.setdefault(str(point['series']), []).append([int(point['n']), str(point.get('stage', '')), _finite(point.get('train')), _finite(point.get('check')), _finite(point.get('alpha'))])
                else:
                    twin_result = point
            except (ValueError, TypeError, KeyError, AttributeError):
                pass
            continue
        if line.startswith('Hybrid twin'):
            twin_messages.append(line[:300])
        if line.startswith(('Refit ', 'TestPeriod ')):
            # Step 3 as it runs: each retrained copy's loss every 20 epochs, and each earlier period's result as soon as it is scored.
            try:
                if line.startswith('Refit '):
                    _, label, data = line.split(' ', 2)
                    epoch, total, train, check = json.loads(data)
                    refits.setdefault(label, {'label': 'Downturn copy' if label == 'downturn' else f'Earlier period {label}', 'total': total, 'points': []})
                    refits[label]['points'].append([epoch, _finite(train), _finite(check)])
                else:
                    point = json.loads(line[11:])
                    periods.append({'number': point.get('number'), 'of': point.get('of'), 'first': point.get('first'), 'last': point.get('last'),
                                    'series': [{'key': k, 'name': SERIES.get(k, k), 'lstm': _finite(v.get('lstm')), 'baseline': _finite(v.get('baseline')), 'better': bool(v.get('lstm_better')),
                                                'limit': _finite(v.get('limit')), 'unit': 'pts' if k == 'stock' else '%'} for k, v in (point.get('series') or {}).items()]})
            except (ValueError, TypeError, AttributeError):
                pass
            phase = 'testing'
            continue
        if line.startswith(('TestScores ', 'TestDownturn ')):
            # A running test's results as soon as each step has them: the scores after step 1 (again after the downturn test), the downturn after step 3.
            try:
                point = json.loads(line.split(' ', 1)[1])
                if line.startswith('TestScores '):
                    live_accuracy = [{'key': k, 'name': SERIES.get(k, k), 'lstm': _finite(r.get('lstm_error')), 'baseline': _finite(r.get('baseline_error')),
                                      'limit': _finite(r.get('error_limit')), 'allowance': _finite(r.get('error_allowance')), 'method': r.get('method'),
                                      'unit': 'pts' if k == 'stock' else '%'} for k in ('home_lower', 'home', 'home_upper', 'rent', 'stock') if isinstance(r := point.get(k), dict)]
                else:
                    live_downturn = [{'key': k, 'name': SERIES.get(k, k), 'lstm': _finite(v.get('lstm')), 'baseline': _finite(v.get('statistical')),
                                      'covered': bool(v.get('coverage_passed'))} for k, v in (point.get('series') or {}).items() if k.startswith('home')]
                    live_period = [point.get('first'), point.get('last')]
            except (ValueError, TypeError, AttributeError):
                pass
            phase = 'testing'
            continue
        if line.startswith('TrainChart '):
            # Training's checking months: real values against the model's guesses, and how far off it is on average for each output.
            try:
                point = json.loads(line[11:])
                train_chart = point
                errors = {}
                for key, s in point['series'].items():
                    pairs = [(a, p) for a, p in zip(s['actual'], s['predicted']) if a is not None and p is not None]
                    errors[key] = round(sum(abs(a - p) for a, p in pairs) / len(pairs), 4) if pairs else None
                progress_points.append({'epoch': point['epoch'], 'errors': errors})
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                pass
            continue
        if line.startswith('Chart {'):
            # Testing's live chart: actual held-out values against the model's predictions, one output at a time.
            try:
                point = json.loads(line[6:])
                pct = lambda vals: [None if v is None else round(v * 100, 4) for v in vals]  # monthly changes in percent, like the training chart
                chart[point['series']] = {'step': point['step'], 'months': point['months'], 'actual': pct(point['actual']), 'predicted': pct(point['predicted'])}
            except (ValueError, KeyError, TypeError):
                pass
            phase = 'testing'
            continue
        if line.startswith(('Independent downturn test', 'Testing ', 'Test settings:', 'Testing model', 'Downturn refit')):
            phase = 'testing'
        if (m := ALPHA.match(line)) and phase == 'training':
            alpha = _number(m.group(4))
            events.append({'epoch': int(m.group(1)), 'kind': 'alpha', 'text': f'{m.group(2)}: alpha {m.group(3)} → {m.group(4)}', 'from': _number(m.group(3)), 'to': alpha})
        elif (m := EPOCH.match(line)) and phase == 'training':
            maximum = int(m.group(2))
            if m.group(5):
                alpha = _number(m.group(5))
            epochs.append({'epoch': int(m.group(1)), 'training_loss': _number(m.group(3)), 'validation_loss': _number(m.group(4)), 'alpha': alpha})
        elif m := STAGE.match(line):
            stage = {'number': int(m.group(1)), 'text': m.group(2)}
            events.append({'epoch': None, 'kind': 'stage', 'text': f'Testing {m.group(1)}/5: {m.group(2)}'})
        elif line.startswith(('Stopped after', 'Completed all epochs', 'Administrator requested stop', 'Model testing finished', 'Training finished',
                              'Continuing model', 'Training five-output', 'Job failed', 'Independent downturn test')):
            events.append({'epoch': epochs[-1]['epoch'] if epochs else 0, 'kind': 'note', 'text': line[:300]})
        if line and not EPOCH.match(line):
            (test_messages if phase == 'testing' else messages).append(line[:300])
    # The first alpha recorded applies from the start until it changes.
    first_alpha = next((e['from'] for e in events if e['kind'] == 'alpha'), None)
    for e in epochs:
        if e['alpha'] is None:
            e['alpha'] = first_alpha
    return {'title': title, 'epochs': epochs, 'events': events, 'stage': stage, 'maximum': maximum, 'messages': messages[-40:], 'test_messages': test_messages[-40:], 'test_chart': chart,
            'twin_training': twin, 'twin_result': twin_result, 'twin_live': twin_live, 'twin_messages': twin_messages[-20:],
            'train_chart': train_chart, 'train_errors': progress_points[-200:], 'live_accuracy': live_accuracy, 'live_downturn': live_downturn, 'live_period': live_period,
            'live_refits': list(refits.values()) or None, 'live_periods': periods or None, 'live_twin_refits': list(twin_refits.values()) or None}


def _finite(value):
    """A number from a log line, or None for a missing or not-a-number value."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float('inf') else None


def ranges_from(epochs, window):
    out = []
    for i in range(0, len(epochs) - window + 1, window):
        block = [e['validation_loss'] for e in epochs[i:i + window] if e['validation_loss'] is not None]
        if len(block) == window:
            out.append({'first': epochs[i]['epoch'], 'last': epochs[i + window - 1]['epoch'], 'average': sum(block) / window,
                        'lowest': min(block), 'highest': max(block), 'alpha': epochs[i + window - 1].get('alpha')})
    return out


def saved_epochs(m):
    """A saved model's loss and alpha for every epoch, from TrainingEpochs.csv beside its weights (the details keep only the summary)."""
    import csv
    from marketmirror.core.config import ROOT
    from marketmirror.forecasting.artifact_paths import model_path
    try:
        with (model_path(ROOT, m['artifact']).parent / 'TrainingEpochs.csv').open(encoding='utf8', newline='') as f:
            rows = list(csv.DictReader(f))
    except (OSError, ValueError, TypeError, KeyError):
        return []
    out = []
    for r in rows:
        try:
            out.append({'epoch': int(r['epoch']), 'training_loss': _number(r.get('training_loss') or 'nan'), 'validation_loss': _number(r.get('validation_loss') or 'nan'),
                        'alpha': _number(r.get('alpha') or 'nan')})
        except (KeyError, ValueError):
            continue
    return out


def saved_periods(meta):
    """The earlier periods a finished test saved, in the same shape the live test sends."""
    past = meta.get('past_periods') or {}
    return [{'number': n, 'of': len(past.get('periods') or []), 'first': p.get('first'), 'last': p.get('last'),
             'series': [{'key': k, 'name': SERIES.get(k, k), 'lstm': v.get('lstm'), 'baseline': v.get('baseline'), 'better': bool(v.get('lstm_better')), 'unit': 'pts' if k == 'stock' else '%'}
                        for k, v in (p.get('series') or {}).items()]} for n, p in enumerate(past.get('periods') or [], 1)]


def model_view(m):
    """Everything recorded about a saved model, for the charts."""
    meta = m['metadata_json']
    summary = meta.get('training_summary') or {}
    history = summary.get('history') or saved_epochs(m)
    epochs = [{'epoch': h.get('epoch'), 'training_loss': h.get('training_loss'), 'validation_loss': h.get('validation_loss'), 'alpha': h.get('alpha')} for h in history]
    events = []
    for a, b in zip(epochs, epochs[1:]):
        if a.get('alpha') and b.get('alpha') and a['alpha'] != b['alpha']:
            events.append({'epoch': b['epoch'], 'kind': 'alpha', 'text': f'alpha {a["alpha"]:g} → {b["alpha"]:g}', 'from': a['alpha'], 'to': b['alpha']})
    accuracy = []
    for key in ('home_lower', 'home', 'home_upper', 'rent', 'stock'):
        r = (meta.get('methods') or {}).get(key)
        if isinstance(r, dict):
            accuracy.append({'key': key, 'name': SERIES.get(key, key), 'lstm': r.get('lstm_error'), 'baseline': r.get('baseline_error'), 'limit': r.get('error_limit'),
                             'allowance': r.get('error_allowance'), 'method': r.get('method'), 'reason': r.get('reason'), 'unit': 'pts' if key == 'stock' else '%'})
    down = [{'key': k, 'name': SERIES.get(k, k), 'lstm': v.get('lstm'), 'baseline': v.get('statistical'), 'covered': bool(v.get('coverage_passed'))}
            for k, v in ((meta.get('downturn_evaluation') or {}).get('series') or {}).items()]
    window = int(summary.get('stable_window') or 20)
    return {'id': m['id'], 'state': m['state'], 'trained_at': meta.get('trained_at'), 'epochs': epochs, 'events': events,
            'ranges': summary.get('ranges') or ranges_from(epochs, window), 'best_epoch': summary.get('best_epoch', meta.get('best_epoch')),
            'window': window, 'minimum': meta.get('epochs'), 'maximum': summary.get('maximum_epochs'), 'stop_reason': summary.get('stop_reason'),
            'eligible': meta.get('eligible'), 'tested': bool(meta.get('admin_tested')), 'reason': meta.get('reason'), 'accuracy': accuracy, 'downturn': down,
            'downturn_period': [(meta.get('downturn_evaluation') or {}).get('first'), (meta.get('downturn_evaluation') or {}).get('last')],
            'periods': saved_periods(meta), 'refits': [],
            'architecture': {'features': len(meta.get('features') or []) or None, 'lookback': meta.get('lookback'), 'hidden': meta.get('hidden'), 'layers': meta.get('layers'),
                             'dense': meta.get('output_head') or summary.get('output_head'), 'optimizer': (summary.get('settings') or {}).get('optimizer', 'adam'),
                             'weights': summary.get('weights'), 'biases': summary.get('biases')},
            'total_epochs': meta.get('total_epochs', meta.get('epochs')), 'duration': summary.get('duration_seconds')}


def _ring(name, label):
    return (f'<figure class="meter" data-meter="{name}"><svg viewBox="0 0 120 120"><circle class="track" cx="60" cy="60" r="50"/>'
            f'<circle class="value" cx="60" cy="60" r="50"/></svg><figcaption><strong>—</strong><span>{label}</span></figcaption></figure>')


def _picker(ident, label, views):
    """One row of buttons that picks which chart shows; it wraps onto more rows on a phone."""
    return (f'<div class="chips chart-pick" id="{ident}" role="group" aria-label="{label}">'
            + ''.join(f'<button type="button" class="chip" data-view="{key}" aria-pressed="{"true" if i == 0 else "false"}">{name}</button>' for i, (key, name) in enumerate(views))
            + '</div>')


def _stop(t, kind, state):
    """Stop training or Stop testing, usable only while that kind of job runs; training.mjs keeps it current from the live data."""
    from marketmirror.admin.context import stop_button
    key = 'train' if kind == 'training' else 'test'
    html = stop_button(t, 'Model training' if kind == 'training' else 'Model tests', 'kind:' + key)
    if not state[key]:
        html = html.replace('<button class="btn btn-danger">', f'<button class="btn btn-danger" disabled aria-describedby="why-stop-{key}">', 1)
        html = html.replace('</form>', f'<p class="why" id="why-stop-{key}">{ui.escape(state[key + "_reason"])}</p></form>', 1)
    # Pause keeps the job where it is (its memory stays in use); Continue goes on from there. training.mjs turns them on and off.
    hold = ''.join(ui.form(f'job/{act}', t, label, ui.hidden(job='kind:' + key), 'secondary',
                           disabled_reason=None if state.get(f'{act}_{key}') else ('Nothing to continue.' if act == 'continue' else 'Nothing to pause.'))
                   .replace('<form ', f'<form data-hold="{act}_{key}" ', 1) for act, label in (('pause', 'Pause'), ('continue', 'Continue')))
    # Icons: pause, continue and stop, each named for screen readers and in its tooltip; the confirm box still says what stops.
    icon = lambda word, mark, tip: (f' title="{tip}" aria-label="{tip}"><span aria-hidden="true">{mark}</span><span class="visually-hidden">{word}</span></button>')
    noun = 'training' if key == 'train' else 'testing'
    hold = hold.replace('>Pause</button>', icon('Pause', '❚❚', f'Pause {noun}')).replace('>Continue</button>', icon('Continue', '▶', f'Continue {noun}'))
    html = html.replace('>Stop training</button>', icon('Stop', '■', 'Stop training')).replace('>Stop testing</button>', icon('Stop', '■', 'Stop testing'))
    return f'<div class="stop-control icon-controls" data-stop="{key}">{hold}{html}</div>'


def memory_meter(ram):
    """Live server RAM against the 85% ceiling, the job slots in use, and each running or waiting job. training.mjs keeps it current."""
    pct = float(ram.get('percent') or 0)
    level = 'bad' if pct >= ram['ceiling'] else 'warn' if pct >= ram['pause_at'] else 'ok'
    return (f'<div class="memory-meter {level}" id="memoryMeter" role="group" aria-label="Server memory">'
            f'<div class="memory-head"><strong>Server RAM</strong> <span id="memoryText">{pct:.0f}% in use ({ram.get("used_mb", 0):,} of {ram.get("total_mb", 0):,} MB)</span>'
            f' <span class="memory-slots" id="memorySlots">{ram["in_use"]} of {ram["slots"]} job slot{"s" if ram["slots"] != 1 else ""} in use</span></div>'
            f'<div class="memory-bar" aria-hidden="true"><span class="memory-fill" id="memoryFill" style="width:{min(100, pct):.1f}%"></span>'
            f'<span class="memory-ceiling" style="left:{ram["ceiling"]:.0f}%" title="{ram["ceiling"]:.0f}% ceiling"></span></div>'
            f'<p class="memory-note">New training and testing jobs wait in the queue if they would push RAM past {ram["ceiling"]:.0f}%. Near the ceiling the newest job is paused; '
            f'at the ceiling it is stopped safely and queued again. Change the number of job slots in <a href="/admin/settings#tab-jobs">Settings &gt; Jobs</a>.</p>'
            f'<ul class="memory-jobs" id="memoryJobs"></ul></div>')


def _saved_options(repo, most=30):
    """Saved models for the Show dropdown on Train, newest first, so a past training can be looked at again."""
    from marketmirror.core.model_names import full_name
    models = sorted((m for m in repo.models() if m.get('state') != 'deleted'), key=lambda m: (m.get('metadata_json') or {}).get('trained_at', ''), reverse=True)[:most]
    if not models:
        return ''
    rows = ''.join(f'<option value="model:{ui.escape(m["id"])}">{ui.escape(full_name(m))}</option>' for m in models)
    return f'<optgroup label="Saved models" data-saved>{rows}</optgroup>'


def _stepper(ident, first, saved, kind):
    """What the charts show: its name here, and the arrows under the header (beside the job progress) move through the
    running jobs and then the saved models. The list itself stays hidden."""
    what = 'trainings and saved models' if kind == 'training' else 'tests and saved models'
    return (f'<span class="job-step"><span class="job-name" data-job-name>{first}</span>'
            f'<select id="{ident}" data-job-select hidden aria-hidden="true" tabindex="-1"><option value="">{first}</option>{saved}</select>'
            f'{ui.info("Arrows", f"<p>The ‹ › arrows under the header move through the {what}; the charts on this page follow. Pause, continue and stop act on the running one.</p>")}</span>')


def _with_stop(controls, icons):
    """Pause, continue and stop sit right after Clone and its info button, on the same row."""
    if controls.endswith('</div>') and 'class="start-row"' in controls:
        return controls[:-6] + icons + '</div>'
    return controls + icons


def training_dashboard(ctx, request, row, start=None):
    """Train page, step 2: where every training starts (current, default or cloned settings), and the live graph of the training picked in the dropdown."""
    from marketmirror.operations.pipeline import held_message
    waiting = held_message(request.app.state.repo)
    locked = waiting or ctx.model_lock_reason()
    t = row['csrf']
    controls = start if start is not None else ui.form('job/train', t, 'Train new model', disabled_reason=locked, land='train-model')
    icons = _stop(t, 'training', ctx.stop_state())
    saved = _saved_options(request.app.state.repo)
    ram = ctx.resources_now()
    notice = ui.message(waiting + ' <a href="/admin/held">Go to Held revisions</a>', 'warn') if waiting else ''
    return notice + f'''
<section class="lab" id="lab" data-url="/admin/training/data">
  <header class="lab-top">
<div class="lab-status" aria-live="polite">{_stepper("labJobPick", "Last training", saved, "training")}<span class="lab-pill" id="labPill" data-state="loading">Loading</span><span id="labJob">Checking…</span></div>
<details class="review lab-memory"><summary>Server memory</summary>{memory_meter(ram)}</details>
  </header>
  <div class="lab-controls">
<div class="lab-buttons">{_with_stop(controls, icons)}</div>
  </div>
  <div class="lab-meters">{_ring("progress", "Epochs")}{_ring("alpha", "Alpha (learning rate)")}{_ring("training", "Training loss")}{_ring("validation", "Validation loss")}{_ring("best", "Best range average")}</div>
  {_picker("trainView", "Training chart", (("loss", "Loss"), ("guess", "Guesses vs real"), ("errors", "Miss by output"), ("layout", "Model layout"), ("events", "What happened"), ("messages", "Messages")))}
  <div class="chart-views" id="trainViews">
<article class="lab-panel wide" data-view="loss"><h3>This model: loss and alpha by epoch</h3><p class="lab-note">The key above the chart names every line. Lower loss is better; when checking loss rises while training loss keeps falling, the model is memorizing. The shaded band is the best range, whose middle epoch is saved.</p><canvas id="lossChart" height="340" role="img" aria-label="Loss by epoch"></canvas>
<h3>Hybrid twin: loss by epoch</h3><p class="lab-note">Trained at the same time as this model, from the same data, seed and starting weights; it learns what the formula misses. One color per forecast; solid is training loss, dashed is checking loss.</p><canvas id="twinTrainChart" height="320" role="img" aria-label="Hybrid twin loss by epoch"></canvas></article>
<article class="lab-panel wide" data-view="guess" hidden><h3>Guesses vs real, on the checking months</h3><p class="lab-note" id="trainGuessNote">Solid: what really happened each month (change in %). Dashed: the model's guess at this point in training. Shaded: the gap.</p>
<div class="chips" id="trainSeries" role="group" aria-label="Output shown"></div><canvas id="trainGuessChart" height="300" role="img" aria-label="Real monthly changes against the model's guesses"></canvas></article>
<article class="lab-panel wide" data-view="errors" hidden><h3>Average miss for each output, by epoch</h3><p class="lab-note">How far the guesses are from the real values on the checking months, in percentage points; each line should fall as the model learns.</p><canvas id="trainErrorChart" height="300" role="img" aria-label="Average miss for each output by epoch"></canvas></article>
<article class="lab-panel wide" data-view="layout" hidden><h3>Model layout</h3><p class="lab-note">How the data flows through the network.</p><div id="architecture" class="arch"></div></article>
<article class="lab-panel wide" data-view="events" hidden><h3>What happened</h3><p class="lab-note">Alpha changes, stops and saves, by epoch.</p><ol class="lab-events" id="trainEvents" tabindex="0" aria-label="What happened"><li>Nothing yet.</li></ol></article>
<article class="lab-panel wide" data-view="messages" hidden><div class="lab-panel-head"><h3>Training messages</h3><span class="output-buttons"><button class="btn btn-secondary" type="button" data-copy="labLog">Copy</button><button class="btn btn-secondary" type="button" data-clear="labLog">Clear</button></span></div><pre class="lab-log" id="labLog" tabindex="0" role="region" aria-label="Training messages">Waiting…</pre></article>
  </div>
</section>
<script type="module" src="/static/training.mjs?v=31"></script>'''


def testing_dashboard(ctx, request, row, settings_html=''):
    """Test page, step 3: the live picture of the test picked in the dropdown: each stage, accuracy against the limits and the downturn result."""
    t = row['csrf']
    icons = _stop(t, 'testing', ctx.stop_state())
    return f'''
<section class="lab lab-test" id="testLab" data-url="/admin/training/data">
  <header class="lab-top">
<div class="lab-status" aria-live="polite">{_stepper("testJobPick", "Last test", "", "test")}<span class="lab-pill" id="testPill" data-state="loading">Loading</span><span id="testJob">Checking…</span></div>
<div class="lab-buttons">{icons}</div>
  </header>
  <div class="lab-meters">{_ring("stage", "Testing stage")}{_ring("passing", "Forecasts accepted (LSTM or baseline)")}{_ring("lstm", "LSTM qualified (baseline fallbacks do not count)")}{_ring("home", "Home value error")}{_ring("rent", "Rent error")}{_ring("stock", "Stock error")}</div>
  <p class="message bad" id="testProblem" role="alert" hidden></p>
  {_picker("testView", "Testing chart", (("retrain", "Retraining now"), ("holdout", "Guesses vs real"), ("accuracy", "Accuracy vs limits"), ("downturn", "Housing downturn"), ("periods", "Earlier periods"), ("stages", "Stages"), ("messages", "Messages")))}
  <div class="chart-views" id="testViews">
<article class="lab-panel wide" data-view="retrain"><h3>This model: the copy being retrained now</h3><p class="lab-note">Step 3 retrains copies on older years and on the months before the housing downturn. Solid: training loss. Dashed: checking loss, every 20 epochs. It moves while the test runs.</p><canvas id="refitChart" height="280" role="img" aria-label="The model's retrained copy, loss by epoch"></canvas>
<h3>Hybrid twin: its copy being retrained now</h3><p class="lab-note">The twin retrains the same periods at the same time, the same way.</p><canvas id="twinRefitChart" height="280" role="img" aria-label="The hybrid twin's retrained copy, loss by epoch"></canvas></article>
<article class="lab-panel wide holdout-panel" data-view="holdout" hidden><h3>Guesses vs real, on months the model never saw</h3><p class="lab-note" id="holdoutNote">Solid: what really happened. Dashed: the model's one-month guesses. Shaded: the gap between them. The pass and fail rules score 12-month forecasts; see Accuracy vs limits and Earlier periods.</p>
<div class="chips" id="holdoutSeries" role="group" aria-label="Output shown"></div><canvas id="holdoutChart" height="300" role="img" aria-label="Actual held-out values against the model's predictions"></canvas>
<p class="lab-note">Display only: the chart shows the same frozen weights the test scores. The pass and fail rules are unchanged.</p></article>
<article class="lab-panel wide" data-view="accuracy" hidden><h3>This model and its hybrid twin against the limits</h3><p class="lab-note">Average 12-month miss on the newest held-out months: percent for home values and rent, points for stock returns. The key above the chart names each bar.</p><canvas id="accuracyChart" height="320" role="img" aria-label="Average miss: this model, its hybrid twin and the baseline"></canvas><h3>Every test period, both ways</h3><div id="twinTable"><p class="lab-note">No hybrid twin yet.</p></div></article>
<article class="lab-panel wide" data-view="downturn" hidden><h3>Housing downturn test</h3><p class="lab-note" id="downturnNote">Errors during a real housing decline the model never saw.</p><canvas id="downturnChart" height="280" role="img" aria-label="Downturn test, LSTM against baseline"></canvas>
<p class="lab-note">A copy of the model, started from the model's own seed and settings, is retrained only on the months before the decline. The forecast in use must pass here too: within the limit, and the LSTM below the baseline.</p></article>
<article class="lab-panel wide" data-view="periods" hidden><h3>Earlier periods</h3><p class="lab-note" id="periodNote">The model retrained on older years from its own starting weights and tested the same way. Every period must pass (NFR-MOD-03): within the limit, and the LSTM below the baseline. Each period appears as soon as it is scored; the hybrid twin result for the same months shows under it once the twin is made.</p><div id="periodTable"><p class="lab-note">No earlier periods scored yet.</p></div></article>
<article class="lab-panel wide" data-view="stages" hidden><h3>Test stages</h3><p class="lab-note">Each of the five testing stages and its result.</p><ol class="lab-events" id="labEvents"><li>Nothing yet.</li></ol></article>
<article class="lab-panel wide" data-view="messages" hidden><div class="lab-panel-head"><h3>Testing messages</h3><span class="output-buttons"><button class="btn btn-secondary" type="button" data-copy="testLog">Copy</button><button class="btn btn-secondary" type="button" data-clear="testLog">Clear</button></span></div><pre class="lab-log" id="testLog" tabindex="0" role="region" aria-label="Testing messages">Waiting…</pre></article>
  </div>
</section>
<script type="module" src="/static/training.mjs?v=31"></script>'''


def twin_rows(summary):
    """The hybrid twin's scores beside the model's, one row per forecast, for the Test page."""
    rows = []
    for key, s in (summary or {}).items():
        if not isinstance(s, dict):
            continue
        rows.append({'key': key, 'name': s.get('name') or SERIES.get(key, key), 'periods': s.get('periods'), 'model_passed': s.get('current_passed'),
                     'twin_passed': s.get('hybrid_passed'), 'model_mean': _finite(s.get('current_mean')), 'twin_mean': _finite(s.get('hybrid_mean')),
                     'unit': 'pts' if key == 'stock' else '%'})
    return rows


def twin_loss(training, window=20):
    """The twin's training drawn like the model's own chart: training and checking loss, alpha, and its best range of epochs."""
    points = next((v for v in (training or {}).values() if isinstance(v, list) and v), [])
    epochs = [{'epoch': p[0], 'training_loss': p[2], 'validation_loss': p[3], 'alpha': p[4] if len(p) > 4 else None} for p in points if isinstance(p, list) and len(p) >= 4]
    ranges = ranges_from(epochs, window) if window else []
    best = min(ranges, key=lambda r: r['average']) if ranges else None
    return {'epochs': epochs, 'ranges': ranges, 'best_epoch': (best['first'] + best['last']) // 2 if best else None}


def twin_periods(periods):
    """The twin's result in each test period, keyed the way the Test page's charts and tables find them."""
    out = []
    for p in periods or []:
        if not isinstance(p, dict):
            continue
        first, last = p.get('first'), p.get('last')
        if not first:
            found = re.search(r'(\d{4}-\d{2}) to (\d{4}-\d{2})', str(p.get('name', '')))
            first, last = (found.group(1), found.group(2)) if found else (None, None)
        series = {}
        for k, v in (p.get('series') or {}).items():
            if isinstance(v, dict):
                series[k] = {'twin': _finite(v.get('hybrid')), 'passed': bool(v.get('passed', v.get('hybrid_passed')))}
        out.append({'kind': p.get('kind'), 'first': first, 'last': last, 'series': series})
    return out


def twin_view(saved, parsed=None, version=None, window=20):
    """The twin to show: what a running job has logged so far, or the twin saved for the model."""
    parsed = parsed or {}
    training = parsed.get('twin_training') or (saved or {}).get('training') or {}
    result = parsed.get('twin_result') or ({'periods': parsed['twin_live'], 'summary': {}} if parsed.get('twin_live') else None) \
        or ({'version': version, 'summary': saved['summary'], 'periods': saved.get('periods')} if saved and not parsed.get('twin_running') else None)
    return {'twin_training': training, 'twin_loss': twin_loss(training, window), 'twin': twin_rows((result or {}).get('summary')), 'twin_model': (result or {}).get('version'),
            'twin_periods': twin_periods((result or {}).get('periods')), 'twin_messages': parsed.get('twin_messages') or []}


def register(router, ctx):
    @router.get('/admin/training')
    def training_center(request: Request):
        # Models and the training center are one page now.
        return RedirectResponse('/admin/models' + (f"?model={request.query_params['model']}" if re.fullmatch(r'[0-9a-f]{32}', request.query_params.get('model', '')) else '') + '#train-model', 308)

    @router.get('/admin/training/data')
    def training_data(request: Request):
        ctx.require(request)
        repo = request.app.state.repo
        version = request.query_params.get('model', '')
        # Training and testing can run at once. With several trainings, ?job= picks which one the graph follows; the newest otherwise.
        trains, tests = ctx.active(('train',)), ctx.active(('test',))

        def model_of(j):
            # The model a running job works on (a training's new model once its automatic test starts), so it is not listed twice.
            found = j.get('model') or (ctx.testing_now(j) if j.get('kind') == 'train' else None)
            return str(found) if found else None
        # A training that has moved on to testing its new model shows on the Test page too.
        tests = tests + [j for j, _ in ctx.testing_in_training() if j not in tests]
        wanted = request.query_params.get('job', '')
        shown = next((j for j in trains if str(j.get('id')) == wanted), trains[-1] if trains else None)
        test_wanted = request.query_params.get('test', '')
        testing = next((j for j in tests if str(j.get('id')) == test_wanted), tests[-1] if tests else None)
        job = shown or testing
        status = ctx.job_status()
        label = (ctx.describe(shown)['title'] if shown else ctx.describe(testing)['title'] if testing else status['label'])
        live = {'running': bool(trains or tests), 'label': label, 'elapsed': int(time.monotonic() - job['started']) if job else None,
                'test_label': ctx.describe(testing)['title'] if testing else None, 'ram': status['ram'], 'jobs': [{k: j[k] for k in ('id', 'title', 'state', 'mb', 'seconds')} for j in status['jobs']],
                'queue': status['queue'], 'job': str(shown['id']) if shown else None,
                'trainings': [{'id': str(j['id']), 'title': ctx.describe(j)['title'], 'seconds': int(time.monotonic() - j['started']), 'model': model_of(j)} for j in trains],
                'stop': ctx.stop_state(), 'test': str(testing['id']) if testing else None,
                'shown_testing': str(shown['id']) if shown is not None and any(j is shown for j, _ in ctx.testing_in_training()) else None,
                'tests': [{'id': str(j['id']), 'title': ctx.describe(j)['title'] + (' (testing its new model)' if j.get('kind') == 'train' else ''),
                           'seconds': int(time.monotonic() - j['started']), 'model': model_of(j)} for j in tests]}
        if version:
            if not re.fullmatch(r'[0-9a-f]{32}', version):
                raise HTTPException(422, 'Choose a saved model')
            m = next((x for x in repo.models() if x['id'] == version), None)
            if m is None:
                raise HTTPException(404, 'Model not found')
            matching=[j for j in tests if j.get('model')==version]
            view=model_view(m)
            from marketmirror.forecasting import hybrid
            view.update(twin_view(hybrid.for_model(ctx.root, m['id']), version=m['id']))
            selected_live=dict(live,running=bool(matching),test_label=ctx.describe(matching[-1])['title'] if matching else None)
            if matching:
                parsed=parse_job_log(ctx.read_log(matching[-1],LOG_BYTES))
                view.update(stage=parsed['stage'],test_messages=parsed['test_messages'],test_chart=parsed['test_chart'])
                if parsed['live_accuracy'] is not None:
                    view.update(accuracy=parsed['live_accuracy'])
                if parsed['live_downturn'] is not None:
                    view.update(downturn=parsed['live_downturn'], downturn_period=parsed['live_period'])
                view.update(refits=parsed['live_refits'] or [], periods=parsed['live_periods'] or [], twin_refits=parsed['live_twin_refits'] or [])
                if parsed['twin_training'] or parsed['twin_result'] or parsed['twin_live']:
                    view.update(twin_view(hybrid.for_model(ctx.root, m['id']), parsed, m['id']))
            return JSONResponse({'mode': 'model', 'live': selected_live, **view}, headers={'Cache-Control': 'no-store'})
        from marketmirror.forecasting.training_settings import load_saved
        settings, fewest = load_saved(repo)
        parsed = parse_job_log(ctx.read_log(shown, LOG_BYTES) if shown else ctx.job_log('train', LOG_BYTES))
        live_scores, test_log = {}, {}
        if testing:
            test_log = parse_job_log(ctx.read_log(testing, LOG_BYTES))
            live_scores = {k: test_log[k] for k in ('live_accuracy', 'live_downturn', 'live_period', 'live_refits', 'live_periods', 'live_twin_refits') if test_log[k] is not None}
            parsed = dict(parsed, stage=test_log['stage'], test_messages=test_log['test_messages'], test_chart=test_log['test_chart'], events=parsed['events'] + [e for e in test_log['events'] if e['kind'] == 'stage'])
        window = settings.patience
        ranges = ranges_from(parsed['epochs'], window)
        best = min(ranges, key=lambda r: r['average']) if ranges else None
        # With no test running, the Test page shows the last test that finished, whatever else (a training) is running.
        tested = [m for m in repo.models() if (m.get('metadata_json') or {}).get('admin_tested')]
        latest = max(tested, key=lambda m: (m.get('metadata_json') or {}).get('tested_at', ''), default=None)
        view = model_view(latest) if latest and not testing else None
        from marketmirror.forecasting import hybrid
        logged = test_log if testing else parsed
        if not (logged.get('twin_training') or logged.get('twin_result') or logged.get('twin_live')) and (parsed.get('twin_training') or parsed.get('twin_result')):
            logged = parsed
        if testing:
            logged = dict(logged, twin_running=True)
        twin = twin_view(hybrid.for_model(ctx.root, latest['id']) if latest else None, logged, latest['id'] if latest else None, window)
        parsed = {k: v for k, v in parsed.items() if k not in ('twin_training', 'twin_result', 'twin_live', 'twin_messages')}
        return JSONResponse({'mode': 'live', 'live': live, **parsed, **twin, 'ranges': ranges, 'window': window, 'minimum': fewest,
                             'maximum': parsed['maximum'] or max(fewest, settings.max_epochs or fewest),
                             'best_epoch': (best['first'] + best['last']) // 2 if best else None,
                             'accuracy': live_scores.get('live_accuracy') or (view['accuracy'] if view else []),
                             'downturn': live_scores.get('live_downturn') or (view['downturn'] if view else []),
                             'downturn_period': live_scores.get('live_period') or (view['downturn_period'] if view else [None, None]),
                             'refits': live_scores.get('live_refits') or [], 'twin_refits': live_scores.get('live_twin_refits') or [], 'periods': live_scores.get('live_periods') or (view['periods'] if view else []),
                             'tested': view['tested'] if view else False, 'eligible': view['eligible'] if view else False, 'reason': view['reason'] if view else None,
                             'architecture': {'lookback': settings.lookback, 'hidden': settings.hidden, 'layers': settings.layers, 'dense': settings.output_head,
                                              'optimizer': settings.optimizer, 'features': None},
                             'latest_model': latest['id'] if latest else None}, headers={'Cache-Control': 'no-store'})
