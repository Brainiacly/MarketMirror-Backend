# /marketmirror/admin/pages/training.py
"""TRAINING CENTER: one dashboard to set up, train, continue, test and watch models. While a job runs, the page
polls /admin/training/data and draws the losses, alpha, ranges and test stages as they happen; afterwards any
saved model can be opened to see where its training did well and how it tested."""
import re
import time
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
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
    epochs, events, stage, maximum, phase, messages = [], [], None, None, 'training', []
    alpha = None
    for line in section.splitlines():
        line = line.strip()
        if line.startswith('Independent downturn test') or line.startswith('Testing '):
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
            messages.append(line[:300])
    # The first alpha recorded applies from the start until it changes.
    first_alpha = next((e['from'] for e in events if e['kind'] == 'alpha'), None)
    for e in epochs:
        if e['alpha'] is None:
            e['alpha'] = first_alpha
    return {'title': title, 'epochs': epochs, 'events': events, 'stage': stage, 'maximum': maximum, 'messages': messages[-40:]}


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


def register(router, ctx):
    @router.get('/admin/training')
    def training_center(request: Request):
        row = ctx.require(request)
        from marketmirror.admin.pages.models import settings_form, STATES, candidate_state
        repo = request.app.state.repo
        models = repo.rows(read.model_rows())
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        t = row['csrf']
        choices = ''.join(f'<option value="{ui.escape(m["id"])}">{ui.escape(m["id"][:8])} · '
                          f'{ui.escape((candidate_state(m["metadata_json"]) if m["state"] == "candidate" else STATES.get(m["state"], (m["state"], "")))[0])}</option>' for m in models)
        selected = request.query_params.get('model', '')
        pick = '<input type="hidden" name="version" value="" data-selected-model>'
        controls = (ui.form('job/train', t, 'Train new model', disabled_reason=locked)
                    + (ui.form('models/continue', t, 'Continue selected model', pick, 'secondary', disabled_reason=locked,
                               confirm=('Continue training the selected model?', 'Training starts from its weights and runs another round. The result is saved and tested as a new candidate.', 'Continue training', False))
                       + ui.form('models/test', t, 'Test selected model', pick, 'secondary', disabled_reason=locked) if models else '')
                    + ui.form('job/stop', t, 'Stop', style='danger', confirm=('Stop the current job?', 'The job stops safely at its next epoch. Models already saved are not changed.', 'Stop job', True)))
        body = f'''
<section class="lab" id="lab" data-url="/admin/training/data" data-selected="{ui.escape(selected)}">
  <header class="lab-top">
    <div><h1>Training center</h1><p>Set up, train, continue and test models, and watch every number as it happens. <a href="/admin/learn#training">How training works</a></p></div>
    <div class="lab-status"><span class="lab-pill" id="labPill">Idle</span><span id="labJob">No job is running.</span></div>
  </header>
  <div class="lab-controls">
    <label>View <select id="labModel"><option value="">Live job</option>{choices}</select></label>
    <div class="lab-buttons">{controls}</div>
  </div>
  <div class="lab-meters" id="labMeters">
    <figure class="meter" data-meter="progress"><svg viewBox="0 0 120 120"><circle class="track" cx="60" cy="60" r="50"/><circle class="value" cx="60" cy="60" r="50"/></svg><figcaption><strong>—</strong><span>Epochs</span></figcaption></figure>
    <figure class="meter" data-meter="alpha"><svg viewBox="0 0 120 120"><circle class="track" cx="60" cy="60" r="50"/><circle class="value" cx="60" cy="60" r="50"/></svg><figcaption><strong>—</strong><span>Alpha (learning rate)</span></figcaption></figure>
    <figure class="meter" data-meter="training"><svg viewBox="0 0 120 120"><circle class="track" cx="60" cy="60" r="50"/><circle class="value" cx="60" cy="60" r="50"/></svg><figcaption><strong>—</strong><span>Training loss</span></figcaption></figure>
    <figure class="meter" data-meter="validation"><svg viewBox="0 0 120 120"><circle class="track" cx="60" cy="60" r="50"/><circle class="value" cx="60" cy="60" r="50"/></svg><figcaption><strong>—</strong><span>Validation loss</span></figcaption></figure>
    <figure class="meter" data-meter="best"><svg viewBox="0 0 120 120"><circle class="track" cx="60" cy="60" r="50"/><circle class="value" cx="60" cy="60" r="50"/></svg><figcaption><strong>—</strong><span>Best range average</span></figcaption></figure>
    <figure class="meter" data-meter="stage"><svg viewBox="0 0 120 120"><circle class="track" cx="60" cy="60" r="50"/><circle class="value" cx="60" cy="60" r="50"/></svg><figcaption><strong>—</strong><span>Testing stage</span></figcaption></figure>
  </div>
  <div class="lab-grid">
    <article class="lab-panel wide"><h2>Loss and alpha by epoch</h2><p class="lab-note">Training loss (cyan) and validation loss (magenta), log scale. Amber line: alpha. Green band: the best range, whose middle epoch is saved. Dashed line: fewest epochs.</p><canvas id="lossChart" height="320"></canvas></article>
    <article class="lab-panel"><h2>Ranges</h2><p class="lab-note">Average validation loss of each range of consecutive epochs. Greener is better.</p><canvas id="rangeChart" height="240"></canvas></article>
    <article class="lab-panel"><h2>Model layout</h2><p class="lab-note">How the data flows through the network.</p><div id="architecture" class="arch"></div></article>
    <article class="lab-panel"><h2>Accuracy against Table 10</h2><p class="lab-note">MAPE for home values and rent, MAE for stock returns. Bars: LSTM and baseline; tick: allowed error.</p><canvas id="accuracyChart" height="260"></canvas></article>
    <article class="lab-panel"><h2>Housing downturn test</h2><p class="lab-note" id="downturnNote">Errors during a real housing decline the model never saw.</p><canvas id="downturnChart" height="260"></canvas></article>
    <article class="lab-panel wide"><h2>Where things happened</h2><p class="lab-note">Alpha changes, test stages and results, by epoch.</p><ol class="lab-events" id="labEvents"><li>Nothing yet.</li></ol></article>
    <article class="lab-panel wide"><h2>Live messages</h2><pre class="lab-log" id="labLog">Waiting…</pre></article>
  </div>
</section>
<section class="card" id="settings"><div class="card-head"><h2>Training settings</h2><p>Change the settings, save them, then select Train new model above.</p></div>{settings_form(repo, t)}</section>
<script type="module" src="/static/training.mjs?v=3"></script>'''
        return ctx.page('Training center', body, row, active='training')

    @router.get('/admin/training/data')
    def training_data(request: Request):
        ctx.require(request)
        repo = request.app.state.repo
        version = request.query_params.get('model', '')
        job = ctx.running()
        live = {'running': bool(job), 'label': ctx.job_status()['label'], 'elapsed': int(time.monotonic() - job['started']) if job else None}
        if version:
            if not re.fullmatch(r'[0-9a-f]{32}', version):
                raise HTTPException(422, 'Choose a saved model')
            m = next((x for x in repo.rows(read.model_rows()) if x['id'] == version), None)
            if m is None:
                raise HTTPException(404, 'Model not found')
            return JSONResponse({'mode': 'model', 'live': live, **model_view(m)}, headers={'Cache-Control': 'no-store'})
        from marketmirror.forecasting.training_settings import load_saved
        settings, fewest = load_saved(repo)
        parsed = parse_job_log(ctx.tail('jobs', LOG_BYTES))
        window = settings.patience
        ranges = ranges_from(parsed['epochs'], window)
        best = min(ranges, key=lambda r: r['average']) if ranges else None
        latest = next((m for m in repo.rows(read.model_rows())), None)
        view = model_view(latest) if latest and not job else None
        return JSONResponse({'mode': 'live', 'live': live, **parsed, 'ranges': ranges, 'window': window, 'minimum': fewest,
                             'maximum': parsed['maximum'] or max(fewest, settings.max_epochs or fewest),
                             'best_epoch': (best['first'] + best['last']) // 2 if best else None,
                             'accuracy': view['accuracy'] if view else [], 'downturn': view['downturn'] if view else [],
                             'downturn_period': view['downturn_period'] if view else [None, None],
                             'architecture': {'lookback': settings.lookback, 'hidden': settings.hidden, 'layers': settings.layers, 'dense': settings.output_head,
                                              'optimizer': settings.optimizer, 'features': None},
                             'latest_model': latest['id'] if latest else None}, headers={'Cache-Control': 'no-store'})
