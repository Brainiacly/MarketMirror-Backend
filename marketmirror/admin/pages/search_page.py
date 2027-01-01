# /marketmirror/admin/pages/search_page.py
"""Models > Search: the settings search. Start it with a number of trials, how many run at once, the starts averaged in each trial and how the
starting weights are made; watch each trial's earlier-period score; then see the winner's final check and train it with five starts."""
import time
from dataclasses import asdict, replace

from fastapi import HTTPException, Request

from marketmirror.admin import ui
from marketmirror.forecasting import search

VALUE_NAMES = (('hidden', 'Units'), ('layers', 'Layers'), ('lookback', 'Months back'), ('learning_rate', 'Alpha'), ('patience', 'Range'),
               ('weight_decay', 'Decay'), ('start_from', 'Starts from'), ('output_head', 'Output layer'), ('weight_mode', 'Weights'))
STATUS = {'queued': ('Waiting for a slot', 'neutral'), 'training': ('Training', 'warn'), 'testing': ('Testing', 'warn'), 'scored': ('Scored', 'ok'),
          'failed': ('Did not finish', 'bad'), 'skipped': ('Skipped', 'neutral'), 'lost': ('Stopped by a restart: runs again', 'neutral')}


def settings_text(values):
    parts = []
    for key, label in VALUE_NAMES:
        if key not in values:
            continue
        v = values[key]
        if key == 'learning_rate':
            v = f'{v:g}'
        elif key == 'weight_decay':
            v = 'off' if not v else f'{v:g}'
        elif key == 'start_from':
            v = 'baseline' if v == 'baseline' else 'zero'
        elif key == 'weight_mode':
            v = 'Xavier' if v == 'xavier' else 'range'
        elif key == 'output_head':
            v = 'straight' if v == 'linear' else 'tanh layer'
        parts.append(f'{label} {v}')
    return ', '.join(parts)


def recent_hours(repo):
    """How long a Train and test job has taken lately, from the newest tested models (training start to test end), or None."""
    from datetime import datetime
    spans = []
    for m in repo.models():
        meta = m['metadata_json'] or {}
        try:
            a = datetime.fromisoformat(str(meta.get('started_at') or meta.get('trained_at')).replace('Z', '+00:00'))
            b = datetime.fromisoformat(str(meta.get('tested_at')).replace('Z', '+00:00'))
        except (TypeError, ValueError):
            continue
        hours = (b - a).total_seconds() / 3600
        if 0.05 < hours < 48 and int((meta.get('training_summary') or {}).get('settings', {}).get('starts', 1) or 1) == 1:
            spans.append((b, hours))
    spans.sort(reverse=True)
    recent = [h for _, h in spans[:6]]
    return sum(recent) / len(recent) if recent else None


def start_form(token, repo, state):
    each = recent_hours(repo)
    example = (f' For example, 24 trials with 5 starts, 2 at once: about {24 * each * 5 / 2:.0f} hours, finishing around {clock_in(24 * each * 5 / 2 * 3600)}.' if each else '')
    guess = (f'Lately one Train and test job took about {each:.1f} hours with one start. ' if each else '') + \
        'A trial with more starts takes that many times as long. Time to finish is roughly trials × hours per trial × starts ÷ trials at once.' + example
    choices = ''.join(f'<label class="seg-pick"><input type="radio" name="init" value="{k}"{" checked" if k == "random" else ""}> {ui.escape(v)}</label>'
                      for k, v in search.INIT_CHOICES.items())
    fields = ('<div class="fields two">'
              + ui.field('Trials (models to train and test)', ui.number('trials', 4, search.MOST_TRIALS, 24), 'Each trial is one Train and test job.')
              + ui.field('Trials at once', ui.number('parallel', 1, search.MOST_PARALLEL, 2), 'Also limited by the job slots in Settings > Jobs and by server memory.')
              + ui.field('Starts averaged in each trial', ui.number('starts', 1, 5, 1), 'More starts: steadier scores, longer trials.')
              + '</div>'
              + f'<div class="field"><span class="field-label">Starting weights</span><div class="seg-row" role="radiogroup" aria-label="Starting weights">{choices}</div></div>'
              + f'<p class="hint">{ui.escape(guess)}</p>')
    confirm = ('Start the settings search?', 'It trains and tests one model per trial, using the job slots until every trial is done. '
               'You can stop it at any time; trials already running finish and are scored.', 'Start search', False)
    locked = 'A settings search is already running.' if state and state.get('status') in ('running', 'stopping') else None
    return ui.form('search/start', token, 'Start search', fields, confirm=confirm, disabled_reason=locked)


def clock_in(seconds):
    """The local date and time that is this many seconds from now."""
    from datetime import datetime, timedelta, timezone
    return ui.when((datetime.now(timezone.utc) + timedelta(seconds=int(seconds))).isoformat())


def length(seconds):
    mins = max(1, round(seconds / 60))
    return f'{mins // 60} h {mins % 60} min' if mins >= 60 else f'{mins} min'


def running_left(ctx, state):
    """Seconds left for each trial that is training or testing now, from its job's progress."""
    out = {}
    for t in state['trials']:
        if t.get('status') not in ('training', 'testing') or not t.get('job'):
            continue
        job = ctx.find_job(t['job'])
        if job and job['process'].poll() is None:
            left = ctx.describe(job).get('eta_seconds')
            if left is not None:
                out[t['n']] = left
    return out


def trials_table(state, left=None, each=None):
    left = left or {}
    top = search.best(state)
    rows = []
    for t in reversed(state['trials']):
        if t.get('status') == 'lost':
            continue  # a trial a restart stopped runs again as a new row; the old row would only repeat it
        label, kind = STATUS.get(t.get('status'), (t.get('status', '—'), 'neutral'))
        d = t.get('details') or {}
        if t.get('objective') is not None:
            earlier = (f'{d["forecasts_every_period"]} of {d["forecasts"]} forecasts passed every period · {d["periods_passed"]} of {d["periods_possible"]} sections · '
                       f'LSTM {"beat" if d["beat_baseline_by"] >= 0 else "trailed"} the baseline by {abs(d["beat_baseline_by"]):.1f}% on average')
        else:
            earlier = ui.escape(d.get('reason', '—')) if d else '—'
        mark = ' <span class="tag ok">★ Best so far</span>' if top is not None and t is top else ''
        model = f'<a href="/admin/models/{t["version"]}/evidence">{t["version"][:8]}</a>' if t.get('version') else '—'
        if t['n'] in left:
            finish = f'{clock_in(left[t["n"]])}<br><small>about {length(left[t["n"]])} left</small>'
        elif t.get('status') == 'queued' and each:
            finish = f'<small>about {length(each)} once it starts</small>'
        elif t.get('finished_at'):
            finish = f'<small>took {length(t["finished_at"] - t.get("started_at", t["finished_at"]))}</small>'
        else:
            finish = '—'
        rows.append([f'{t["n"]}{mark}', ui.escape(settings_text(t.get('values') or {})), ui.escape(t.get('why', '—')), ui.status_tag(label, kind), finish,
                     earlier if t.get('objective') is None else ui.escape(earlier), '—' if t.get('objective') is None else f'{t["objective"]:.1f}', model])
    lost = len([t for t in state['trials'] if t.get('status') == 'lost'])
    restarted = f'<p class="hint">{lost} trial run{"s" if lost != 1 else ""} stopped by a server restart ran again from the start; they do not count toward the trials.</p>' if lost else ''
    return restarted + ui.table(['Trial', 'Settings tried', 'Why these', 'Status', 'Done around', 'Earlier periods (what the search chooses on)', 'Score', 'Model'], rows, 'Settings search trials')


def final_check(state, repo, token):
    """The winner's newest held-out months and housing downturn: shown only once the search has ended, because the search never chose on them."""
    top = search.best(state)
    if top is None:
        return '<p>No trial was scored, so there is no winner to check.</p>'
    record = next((m for m in repo.models() if m['id'] == top.get('version')), None)
    if record is None:
        return '<p>The winning trial\'s model was deleted, so its final check cannot be shown.</p>'
    meta = record['metadata_json'] or {}
    rows = []
    for key, r in (meta.get('methods') or {}).items():
        if not isinstance(r, dict):
            continue
        unit = ' pts' if key == 'stock' else '%'
        num = lambda v: '—' if v is None else f'{v:.2f}{unit}'
        used = {'lstm': ('LSTM passes', 'ok'), 'statistical': ('Baseline stays', 'warn')}.get(r.get('method'), ('Not forecast', 'bad'))
        rows.append([ui.escape(r.get('name') or key), num(r.get('lstm_error')), num(r.get('baseline_error')), num(r.get('error_limit')), ui.status_tag(*used)])
    down = (meta.get('downturn_evaluation') or {}).get('series') or {}
    drows = [[ui.escape(k), f'{v.get("lstm"):.2f}%' if v.get('lstm') is not None else '—', f'{v.get("statistical"):.2f}%' if v.get('statistical') is not None else '—']
             for k, v in down.items()]
    body = (f'<p>Winner: trial {top["n"]}, model <a href="/admin/models/{record["id"]}/evidence">{record["id"][:8]}</a> ({ui.escape(settings_text(top["values"]))}).</p>'
            + '<h3>Newest held-out months</h3>' + ui.table(['Forecast', 'LSTM miss', 'Baseline miss', 'Limit', 'Result'], rows, 'Newest held-out months')
            + ('<h3>Housing downturn</h3>' + ui.table(['Forecast', 'LSTM miss', 'Baseline miss'], drows, 'Housing downturn') if drows else ''))
    confirm = ('Train the winner with five starts?', 'The winning settings are trained from five seeds and their forecasts averaged, then tested like any model. '
               'It takes about five times as long as one trial.', 'Train with five starts', False)
    body += ui.form('search/confirm', token, 'Train the winner with five starts', '', confirm=confirm)
    return body


def register(router, ctx):
    @router.get('/admin/search')
    def search_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        state = search.load(ctx.root)
        if state and state.get('status') in ('running', 'stopping'):
            ctx.watch()
        t = row['csrf']
        body = ui.heading('Settings search', 'Trains a series of models and learns from each one which settings to try next (Bayesian optimization). '
                          'It chooses only on the earlier periods; the newest months and the housing downturn are the winner\'s final check. '
                          + ui.info('How the search works', '<p>The first six trials are spread evenly over the settings. After that, a Gaussian process predicts the '
                                    'score of settings not yet tried from the trials so far, and the next trial is the one expected to improve most on the best score.</p>'
                                    '<p>A trial\'s score rewards, in order: forecasts that pass every earlier period, then each earlier period passed, then how much the LSTM '
                                    'beat the baseline. Every trial is an ordinary model with its own seed, so any of them can be rebuilt exactly.</p>'))
        if state:
            status = state.get('status')
            words = {'running': ('Running', 'warn'), 'stopping': ('Stopping: running trials finish', 'warn'), 'done': ('Finished', 'ok'), 'stopped': ('Stopped', 'neutral')}.get(status, (status, 'neutral'))
            c = state['config']
            done = len([x for x in state['trials'] if x.get('status') in ('scored', 'failed', 'skipped')])
            left = running_left(ctx, state)
            each, total = search.estimate(state, left, recent_hours(repo)) if status in ('running', 'stopping') else (None, None)
            finish = (f'<p><strong>Estimated finish: {clock_in(total)}</strong> (about {length(total)} from now; one trial takes about {length(each)}). '
                      'Estimates firm up as trials finish.</p>') if total else ''
            summary = (f'<p>{done} of {c["trials"]} trials done · {c["parallel"]} at once · {c["starts"]} start{"s" if c["starts"] > 1 else ""} averaged in each · '
                       f'starting weights: {ui.escape(search.INIT_CHOICES.get(c["init"], c["init"]))}. <a href="/admin/search">Reload</a> to see the latest.</p>' + finish)
            failed = len([x for x in state['trials'] if x.get('status') == 'failed'])
            retry = ui.form('search/retry', t, f'Run the {failed} unfinished trial{"s" if failed != 1 else ""} again', style='secondary',
                            confirm=('Run the unfinished trials again?', 'Each trial that did not finish runs again and does not use up a trial. '
                                     'If its training had finished, only its test runs.', 'Run again', False)) if failed else ''
            stop = ui.form('search/stop', t, 'Stop search', style='danger', confirm=('Stop the settings search?', 'No new trials start. Trials already training or testing '
                                                                                  'finish and are scored.', 'Stop search', True)) if status == 'running' else ''
            controls = f'<div class="actions">{retry}{stop}</div>' if retry or stop else ''
            body += ui.card('This search', summary + controls + trials_table(state, left, each), 'search-now', status=words)
            if status in ('done', 'stopped'):
                body += ui.card('Final check of the winner', final_check(state, repo, t), 'search-final',
                                note='Shown only now: the search never looked at these months when it chose.')
        body += ui.card('Start a search', start_form(t, repo, state), 'search-start')
        return ctx.page('Search', body, row, active='search')

    @router.post('/admin/search/start')
    async def search_start(request: Request):
        _, data = await ctx.protected(request)
        try:
            state = search.start(ctx.root, {k: data.get(k) for k in ('trials', 'parallel', 'starts', 'init')})
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, str(exc) if str(exc) else 'Check the search settings.') from exc
        ctx.repo = request.app.state.repo
        request.app.state.repo.event('admin', f'Settings search {state["id"]} started: {state["config"]["trials"]} trials')
        with ctx.lock:
            search.advance(ctx, request.app.state.repo)
        ctx.watch()
        return ctx.back('/admin/search#search-now', stay=False)

    @router.post('/admin/search/retry')
    async def search_retry(request: Request):
        _, _data = await ctx.protected(request)
        try:
            count = search.retry_failed(ctx.root)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        ctx.repo = request.app.state.repo
        request.app.state.repo.event('admin', f'Settings search: {count} unfinished trial(s) run again')
        with ctx.lock:
            search.advance(ctx, request.app.state.repo)
        ctx.watch()
        return ctx.back('/admin/search#search-now', stay=False)

    @router.post('/admin/search/stop')
    async def search_stop(request: Request):
        _, _data = await ctx.protected(request)
        try:
            search.stop(ctx.root)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        request.app.state.repo.event('admin', 'Settings search stopped: running trials finish')
        return ctx.back('/admin/search#search-now', stay=False)

    @router.post('/admin/search/confirm')
    async def search_confirm(request: Request):
        _, _data = await ctx.protected(request)
        repo = request.app.state.repo
        state = search.load(ctx.root)
        top = search.best(state)
        if not state or state.get('status') not in ('done', 'stopped') or top is None:
            raise HTTPException(409, 'There is no finished search with a winner yet.')
        import json, secrets
        from marketmirror.forecasting.training_settings import load_saved
        from marketmirror.data import indicators
        base, epochs = load_saved(repo)
        settings = replace(search.settings_for(base, top['values'], dict(state['config'], starts=5)), starts=5)
        folder = ctx.root / 'runtime' / 'jobs'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'settings-{secrets.token_hex(8)}.json'
        name = f'Search {state["id"]} winner, 5 starts'
        path.write_text(json.dumps({'epochs': epochs, 'settings': asdict(settings), 'inputs': list(indicators.chosen(repo)), 'auto_test': True, 'name': name,
                                    'label': f'Training the settings search winner (trial {top["n"]}) with five starts'}), encoding='utf-8')
        ctx.start_job(f'Model training ({name})', ['train', f'settings={path}'], stoppable=True, repo=repo)
        repo.event('admin', f'Settings search {state["id"]}: winner trial {top["n"]} training with five starts')
        return ctx.back('/admin/models#train-model', stay=False)
