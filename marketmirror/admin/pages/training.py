# /marketmirror/admin/pages/training.py
"""TRAINING CENTER: one dashboard to set up, train, test and watch models."""
import json
import re
import time
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from marketmirror.database import read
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
    chart = {}
    for line in section.splitlines():
        line = line.strip()
        if line.startswith('Chart {'):
            # Testing's live chart: actual held-out values against the model's predictions, one output at a time.
            try:
                point = json.loads(line[6:])
                chart[point['series']] = {k: point[k] for k in ('step', 'months', 'actual', 'predicted')}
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
    return {'title': title, 'epochs': epochs, 'events': events, 'stage': stage, 'maximum': maximum, 'messages': messages[-40:], 'test_messages': test_messages[-40:], 'test_chart': chart}


def ranges_from(epochs, window):
    out = []
    for i in range(0, len(epochs) - window + 1, window):
        block = [e['validation_loss'] for e in epochs[i:i + window] if e['validation_loss'] is not None]
        if len(block) == window:
            out.append({'first': epochs[i]['epoch'], 'last': epochs[i + window - 1]['epoch'], 'average': sum(block) / window,
                        'lowest': min(block), 'highest': max(block), 'alpha': epochs[i + window - 1].get('alpha')})
    return out


def model_view(m):
    """Everything recorded about a saved model, for the charts."""
    meta = m['metadata_json']
    summary = meta.get('training_summary') or {}
    history = summary.get('history') or []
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
            'architecture': {'features': len(meta.get('features') or []) or None, 'lookback': meta.get('lookback'), 'hidden': meta.get('hidden'), 'layers': meta.get('layers'),
                             'dense': meta.get('output_head') or summary.get('output_head'), 'optimizer': (summary.get('settings') or {}).get('optimizer', 'adam'),
                             'weights': summary.get('weights'), 'biases': summary.get('biases')},
            'total_epochs': meta.get('total_epochs', meta.get('epochs')), 'duration': summary.get('duration_seconds')}


def _ring(name, label):
    return (f'<figure class="meter" data-meter="{name}"><svg viewBox="0 0 120 120"><circle class="track" cx="60" cy="60" r="50"/>'
            f'<circle class="value" cx="60" cy="60" r="50"/></svg><figcaption><strong>—</strong><span>{label}</span></figcaption></figure>')


def _choices(models, picked):
    from marketmirror.admin.pages.models import STATES, candidate_state
    return ''.join(f'<option value="{ui.escape(m["id"])}"{" selected" if m["id"] == picked else ""}>{ui.escape(m["id"][:8])} · '
                   f'{ui.escape((candidate_state(m["metadata_json"]) if m["state"] == "candidate" else STATES.get(m["state"], (m["state"], "")))[0])}</option>' for m in models)


def _stop(t, kind):
    from marketmirror.admin.context import stop_button
    return stop_button(t, 'Model training' if kind == 'training' else 'Model tests', 'kind:train' if kind == 'training' else 'kind:test')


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


def training_dashboard(ctx, request, row):
    """Step 2's live dashboard: train a new model and watch epochs, loss, alpha and ranges as they happen."""
    models = request.app.state.repo.models()
    from marketmirror.operations.pipeline import held_message
    waiting = held_message(request.app.state.repo)
    locked = waiting or ctx.model_lock_reason()
    t = row['csrf']
    selected = request.query_params.get('model', '')
    controls = ui.form('job/train', t, 'Train new model', disabled_reason=locked) + _stop(t, 'training')
    ram = ctx.resources_now()
    notice = ui.message(waiting + ' <a href="/admin/held">Go to Held revisions</a>', 'warn') if waiting else ''
    return notice + f'''
<section class="lab" id="lab" data-url="/admin/training/data" data-selected="{ui.escape(selected)}">
  <header class="lab-top">
<div><h2 class="lab-title">Training dashboard</h2><p>Train a new model and watch every epoch as it happens. Select a saved model to see how its training went. <a href="/admin/learn#training">How training works</a></p></div>
<div class="lab-status"><span class="lab-pill" id="labPill">Idle</span><span id="labJob">No job is running.</span></div>
  </header>
  <div class="lab-controls">
<label>Model <select id="labModel" data-model-select><option value="">Live job</option>{_choices(models, selected)}</select></label>
<div class="lab-buttons">{controls}</div>
  </div>
  {memory_meter(ram)}
  <div class="lab-meters">{_ring("progress", "Epochs")}{_ring("alpha", "Alpha (learning rate)")}{_ring("training", "Training loss")}{_ring("validation", "Validation loss")}{_ring("best", "Best range average")}</div>
  <div class="lab-grid">
<article class="lab-panel wide"><h3>Loss and alpha by epoch</h3><p class="lab-note">Training loss (cyan) and validation loss (magenta), log scale. Amber line: alpha. Green band: the best range, whose middle epoch is saved. Dashed line: fewest epochs.</p><canvas id="lossChart" height="320"></canvas></article>
<article class="lab-panel"><h3>Ranges</h3><p class="lab-note">Average validation loss of each range of consecutive epochs. Greener is better.</p><canvas id="rangeChart" height="240"></canvas></article>
<article class="lab-panel"><h3>Model layout</h3><p class="lab-note">How the data flows through the network.</p><div id="architecture" class="arch"></div></article>
<article class="lab-panel wide"><h3>Where things happened</h3><p class="lab-note">Alpha changes, stops and saves, by epoch.</p><ol class="lab-events" id="trainEvents" tabindex="0" aria-label="Where things happened"><li>Nothing yet.</li></ol></article>
<details class="lab-panel wide"><summary>Training messages</summary><div class="lab-panel-head"><h3>Training messages</h3><span class="output-buttons"><button class="btn btn-secondary" type="button" data-copy="labLog">Copy</button><button class="btn btn-secondary" type="button" data-clear="labLog">Clear</button></span></div><pre class="lab-log" id="labLog" tabindex="0" role="region" aria-label="Training messages">Waiting…</pre></details>
  </div>
</section>
<script type="module" src="/static/training.mjs?v=9"></script>'''


def testing_dashboard(ctx, request, row, settings_html=''):
    """Step 3's live dashboard: test a model and watch each stage, the accuracy against the limits and the downturn result."""
    models = request.app.state.repo.models()
    from marketmirror.operations.pipeline import held_message
    waiting = held_message(request.app.state.repo)
    locked = waiting or ctx.model_lock_reason()
    t = row['csrf']
    selected = request.query_params.get('model', '')
    pick = '<input type="hidden" name="version" value="" data-selected-model>'
    controls = (ui.form('models/test', t, 'Test selected model', pick, disabled_reason=locked) if models else '<p class="lab-note">Train a model first.</p>') + _stop(t, 'testing')
    return f'''
<section class="lab lab-test" id="testLab" data-url="/admin/training/data" data-selected="{ui.escape(selected)}">
  <header class="lab-top">
<div><h2 class="lab-title">Testing dashboard</h2><p>Test a model on months it never saw and on a real housing downturn, against the test settings. <a href="/admin/learn#accuracy">How testing works</a></p></div>
<div class="lab-status"><span class="lab-pill" id="testPill">Idle</span><span id="testJob">No test is running.</span></div>
  </header>
  <div class="lab-controls">
<label>Model <select id="testModel" data-model-select><option value="">Newest model</option>{_choices(models, selected)}</select></label>
<div class="lab-buttons">{controls}</div>
  </div>
  <div class="lab-meters">{_ring("stage", "Testing stage")}{_ring("passing", "Forecasts accepted (LSTM or baseline)")}{_ring("lstm", "LSTM qualified (baseline fallbacks do not count)")}{_ring("home", "Home value error")}{_ring("rent", "Rent error")}{_ring("stock", "Stock error")}</div>
  <article class="lab-panel wide holdout-panel"><h3>Actual vs predicted, as the test runs</h3><p class="lab-note" id="holdoutNote">Solid: actual held-out values. Dashed: the model's one-month predictions. Shaded: the gap between them.</p>
<div class="chips" id="holdoutSeries" role="group" aria-label="Output shown"></div><canvas id="holdoutChart" height="300" role="img" aria-label="Actual held-out values against the model's predictions"></canvas>
<p class="lab-note">Display only: the chart shows the same frozen weights the test scores. The pass and fail rules are unchanged.</p></article>
  {settings_html}
  <div class="lab-grid">
<article class="lab-panel"><h3>Accuracy against the limits</h3><p class="lab-note">MAPE for home values and rent, MAE for stock returns. Bars: LSTM and baseline; tick: allowed error.</p><canvas id="accuracyChart" height="260"></canvas></article>
<article class="lab-panel"><h3>Housing downturn test</h3><p class="lab-note" id="downturnNote">Errors during a real housing decline the model never saw.</p><canvas id="downturnChart" height="260"></canvas></article>
<article class="lab-panel wide"><h3>Test stages</h3><p class="lab-note">Each of the five testing stages and its result.</p><ol class="lab-events" id="labEvents"><li>Nothing yet.</li></ol></article>
<details class="lab-panel wide"><summary>Testing messages</summary><div class="lab-panel-head"><h3>Testing messages</h3><span class="output-buttons"><button class="btn btn-secondary" type="button" data-copy="testLog">Copy</button><button class="btn btn-secondary" type="button" data-clear="testLog">Clear</button></span></div><pre class="lab-log" id="testLog" tabindex="0" role="region" aria-label="Testing messages">Waiting…</pre></details>
  </div>
</section>
<script type="module" src="/static/training.mjs?v=9"></script>'''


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
        # Training and testing can run at once: the training lab follows the newest training job, the testing lab the newest testing job.
        trains, tests = ctx.active(('train',)), ctx.active(('test',))
        job = (trains or tests or [None])[-1]
        status = ctx.job_status()
        label = (ctx.describe(trains[-1])['title'] if trains else ctx.describe(tests[-1])['title'] if tests else status['label'])
        live = {'running': bool(trains or tests), 'label': label, 'elapsed': int(time.monotonic() - job['started']) if job else None,
                'test_label': ctx.describe(tests[-1])['title'] if tests else None, 'ram': status['ram'], 'jobs': [{k: j[k] for k in ('id', 'title', 'state', 'mb', 'seconds')} for j in status['jobs']],
                'queue': status['queue']}
        if version:
            if not re.fullmatch(r'[0-9a-f]{32}', version):
                raise HTTPException(422, 'Choose a saved model')
            m = next((x for x in repo.models() if x['id'] == version), None)
            if m is None:
                raise HTTPException(404, 'Model not found')
            matching=[j for j in tests if j.get('model')==version]
            view=model_view(m)
            selected_live=dict(live,running=bool(matching),test_label=ctx.describe(matching[-1])['title'] if matching else None)
            if matching:
                parsed=parse_job_log(ctx.read_log(matching[-1],LOG_BYTES))
                view.update(stage=parsed['stage'],test_messages=parsed['test_messages'],test_chart=parsed['test_chart'])
            return JSONResponse({'mode': 'model', 'live': selected_live, **view}, headers={'Cache-Control': 'no-store'})
        from marketmirror.forecasting.training_settings import load_saved
        settings, fewest = load_saved(repo)
        parsed = parse_job_log(ctx.job_log('train', LOG_BYTES))
        if tests:
            tested = parse_job_log(ctx.read_log(tests[-1], LOG_BYTES))
            parsed = dict(parsed, stage=tested['stage'], test_messages=tested['test_messages'], test_chart=tested['test_chart'], events=parsed['events'] + [e for e in tested['events'] if e['kind'] == 'stage'])
        window = settings.patience
        ranges = ranges_from(parsed['epochs'], window)
        best = min(ranges, key=lambda r: r['average']) if ranges else None
        latest = max(repo.models(), key=lambda m: (m.get('metadata_json') or {}).get('trained_at', ''), default=None)
        view = model_view(latest) if latest and not job else None
        return JSONResponse({'mode': 'live', 'live': live, **parsed, 'ranges': ranges, 'window': window, 'minimum': fewest,
                             'maximum': parsed['maximum'] or max(fewest, settings.max_epochs or fewest),
                             'best_epoch': (best['first'] + best['last']) // 2 if best else None,
                             'accuracy': view['accuracy'] if view else [], 'downturn': view['downturn'] if view else [],
                             'downturn_period': view['downturn_period'] if view else [None, None],
                             'tested': view['tested'] if view else False, 'eligible': view['eligible'] if view else False, 'reason': view['reason'] if view else None,
                             'architecture': {'lookback': settings.lookback, 'hidden': settings.hidden, 'layers': settings.layers, 'dense': settings.output_head,
                                              'optimizer': settings.optimizer, 'features': None},
                             'latest_model': latest['id'] if latest else None}, headers={'Cache-Control': 'no-store'})
