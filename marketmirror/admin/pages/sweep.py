# /marketmirror/admin/pages/sweep.py
"""Best settings scan page (FR-ADM-14): choose what to try and in what order, start, pause, resume or stop, and watch the best result so far.

The status, best result, finalists and latest trials refresh on their own every few seconds; the start form stays as the administrator left it.
"""
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from marketmirror.admin import ui
from marketmirror.forecasting import settings_sweep as sweep

NAME = 'Model Tuning'
STATUS = {'idle': ('Not started', 'neutral'), 'running': ('Running', 'ok'), 'paused': ('Paused', 'warn'), 'stopped': ('Stopped', 'neutral'),
          'finished': ('Finished', 'ok')}


def score_text(value):
    if value is None:
        return '—'
    return f'{value:.4f}' + (' (beats the baseline)' if value < 1 else ' (does not beat the baseline)')


def validation_rows(result):
    from marketmirror.data.public_data import SERIES
    names = {k: name for k, name, *_ in SERIES}
    rows = []
    for key, v in (result.get('validation') or {}).items():
        lstm, base = v.get('lstm'), v.get('statistical')
        rows.append([ui.escape(names.get(key, key)), f'{lstm:.3f}' if lstm is not None else '—', f'{base:.3f}' if base is not None else '—',
                     ui.status_tag('LSTM better', 'ok') if lstm is not None and base and lstm < base else ui.status_tag('Baseline better', 'warn')])
    return rows


def live_cards(repo, t):
    """The parts of the page that change while a scan runs."""
    current = sweep.state()
    status = current.get('status', 'idle')
    leader = sweep.best()
    per_epoch = sweep.seconds_per_epoch(repo)
    done = int(current.get('index', 0))
    total = int(current.get('total', 0))
    pct = f' ({done / total * 100:.1f}%)' if total else ''
    # The trial being worked on is never called the best; only the leader below is "Best so far".
    progress = (f'Evaluating trial {min(done + 1, total):,} of {total:,} · {done:,} finished{pct}' if status == 'running' and done < total
                else f'Paused before trial {min(done + 1, total):,} of {total:,} · {done:,} finished{pct}' if status == 'paused'
                else f'All {total:,} trials finished' if status == 'finished'
                else f'Stopped after {done:,} of {total:,} trials{pct}' if total else 'No tuning has run yet')
    remaining = sweep.estimate_text(max(0, total - done), int((current.get('plan') or {}).get('epochs') or 0), per_epoch) if total and status in ('running', 'paused') else ''
    buttons = []
    if status == 'running':
        buttons.append(ui.form('scan/pause', t, 'Pause', style='secondary'))
    if status == 'paused':
        buttons.append(ui.form('scan/resume', t, 'Resume'))
    if status in ('running', 'paused'):
        buttons.append(ui.form('scan/stop', t, 'Stop tuning', style='danger',
                               confirm=('Stop Model Tuning?', 'The trial in progress is not kept. The best so far stays on this page. Starting again begins a new run.', 'Stop tuning', True)))
    order = ', '.join(sweep.LABELS.get(k, k) for k in (current.get('plan') or {}).get('vary', []))
    mode = current.get('order', 'plan')
    if total and status in ('running', 'paused', 'stopped'):
        other = 'plan' if mode == 'random' else 'random'
        buttons.append(ui.form('scan/order', t, 'Switch to plan order' if mode == 'random' else 'Switch to random order', ui.hidden(mode=other), 'secondary'))
    data_bits = []
    if current.get('waiting'):
        data_bits.append(ui.message('Waiting: ' + ui.escape(current['waiting']) + ' <a href="/admin/held">Held revisions</a>', 'warn'))
    if current.get('snapshot'):
        data_bits.append(f'<p class="hint">Training data snapshot <code>{ui.escape(current["snapshot"][:12])}</code> since {ui.when(current.get("snapshot_at"))}.'
                         + (f' Restarted {int(current.get("restarts") or 0):,} time(s) on new verified data, most recently {ui.when(current.get("restarted_at"))}.' if current.get('restarts') else '')
                         + (f' The first {int(current["random_until"]):,} trials on this data run in random order, then plan order.' if current.get('random_until') else '') + '</p>')
    if total:
        data_bits.append('<p class="hint">' + ('Saving qualifying winners as candidates: on. A new leader that beats the model in use on validation keeps its exact weights '
                                               'and gets the official holdout tests; only 5 of 5 becomes a candidate.' if current.get('auto_candidate')
                                               else 'Saving qualifying winners as candidates: off for this run.') + '</p>')
    state_body = (''.join(data_bits) + f'<p><strong>{ui.escape(progress)}</strong>' + (f'. {ui.escape(remaining)}' if remaining else '') + '</p>'
                  + (f'<p class="hint">Trying in {"random order: the same trials, shuffled, none twice" if mode == "random" else "plan order"}. '
                     'Switching only changes which untried trial comes next; finished trials are never repeated and all results stay in one history.</p>' if total else '')
                  + (f'<p class="hint">Settings order: {ui.escape(order)}.</p>' if order else '')
                  + (f'<p class="hint">Started {ui.when(current.get("started_at"))}; last update {ui.when(current.get("updated_at"))}.</p>' if current.get('started_at') else '')
                  + (ui.actions(*buttons) if buttons else ''))
    out = ui.card('Tuning status', state_body, 'status', status=STATUS.get(status, (status, 'neutral')),
                  note='This part refreshes on its own. Pause, resume and stop survive a restart: tuning left running starts again on its own when Market Mirror restarts.')
    if leader:
        best_body = (f'<p>Trial {leader["index"] + 1:,}. Score {ui.escape(score_text(leader.get("score")))}. '
                     'The score is the LSTM error divided by the baseline error on the validation months, averaged over the five series; lower is better and below 1 beats the baseline.</p>'
                     f'<p>{ui.escape(sweep.describe(leader))}</p>'
                     + ui.table(['Series', 'LSTM validation error', 'Baseline validation error', 'Better'], validation_rows(leader), 'Best trial by series')
                     + '<p class="hint">Use these settings copies the recipe only. Training it again starts from a new seed and may score differently; '
                       'with Save qualifying winners on, a winner keeps its exact weights instead.</p>'
                     + ui.actions(ui.form('scan/use', t, 'Use these settings',
                                          confirm=('Use these settings in Training?', 'The training settings and model inputs are replaced with this trial\'s values. Nothing is trained or approved; train, test and approve as usual.', 'Use these settings', False))))
        out += ui.card('Best so far', best_body, 'best', status=('The leader, saved after every trial', 'ok'))
    out += winners_card()
    finalists = sweep.read_json(sweep.folder() / 'finalists.json', [])
    if finalists:
        rows = [[f'{f["index"] + 1:,}', ui.escape(score_text(f.get('score'))),
                 ui.escape(', '.join(f'{k} {v:.3f}' for k, v in (f.get('test_months') or {}).items() if v is not None)), ui.escape(sweep.describe(f))] for f in finalists]
        out += ui.card('Finalists on the test months', ui.table(['Trial', 'Validation score', 'Test-month error', 'What it changed'], rows, 'Finalists'),
                       note='Checked once, after the plan finished. This does not change the ranking; the Testing page still decides whether a trained model qualifies.')
    recent = list(reversed(sweep.results(limit=15)))
    if recent:
        rows = [[f'{r["index"] + 1:,}', ui.escape(score_text(r.get('score')) if r.get('score') is not None else r.get('error', '—')), ui.escape(sweep.describe(r)),
                 ui.when(r.get('finished_at'))] for r in recent]
        out += ui.card('Latest trials', ui.table(['Trial', 'Score', 'What it changed', 'Finished'], rows, 'Latest trials'))
    return status, out


def winners_card():
    """Leaders that beat the model in use: kept checkpoints, their official test result and the candidate they became."""
    from marketmirror.forecasting import scan_winners
    rows = list(reversed(scan_winners.read(sweep.folder())))
    if not rows:
        return ''
    kinds = {'candidate': 'ok', 'not_qualified': 'neutral', 'stale': 'neutral', 'failed': 'bad', 'waiting': 'warn', 'saved': 'warn', 'testing': 'warn'}
    table = []
    for w in rows[:20]:
        comparison = w.get('comparison') or {}
        live = comparison.get('live')
        trial_loss = (comparison.get('trial') or {}).get('validation_loss')
        versus = (f'{trial_loss:.6f} vs {live["validation_loss"]:.6f}' if isinstance(trial_loss, float) and live and isinstance(live.get('validation_loss'), float)
                  else (f'{trial_loss:.6f} (no model in use)' if isinstance(trial_loss, float) else '—'))
        official = w.get('official') or {}
        result = f'{official["lstm_qualified"]} of 5' if 'lstm_qualified' in official else '—'
        link = f' <a href="/admin/models/{ui.escape(w["version"])}">Open candidate</a>' if w.get('status') == 'candidate' and w.get('version') else ''
        table.append([f'{int(w.get("trial") or 0):,}', f'{int(w.get("epochs_completed") or 0):,}', ui.escape(versus), ui.escape(result),
                      ui.status_tag(scan_winners.STATUS.get(w.get('status'), w.get('status', '')), kinds.get(w.get('status'), 'neutral')) + link,
                      ui.escape(w.get('note') or '')])
    return ui.card('Winners kept for the official test', ui.table(['Trial', 'Epochs', 'Validation loss vs model in use', 'Official test', 'Status', 'Note'], table, 'Tuning winners'),
                   'winners', note='Only a new leader that completed more than 1,000 epochs and beat the model in use on validation loss and on all five outputs is kept. '
                                   'Its exact checkpoint gets the official holdout tests; 5 of 5 becomes a candidate with one alert. Nothing is made live automatically.')


def start_card(repo, t):
    per_epoch = sweep.seconds_per_epoch(repo)
    sizes = sweep.choice_sizes(repo)
    rows = [[f'<input type="checkbox" name="vary_{key}" value="1" checked data-values="{sizes[key]}" aria-label="Try {ui.escape(sweep.LABELS[key])}">',
             f'<input type="number" name="order_{key}" min="1" max="{len(sweep.CHOICES)}" step="1" value="{i}" class="order" aria-label="Order for {ui.escape(sweep.LABELS[key])}">',
             ui.escape(sweep.LABELS[key]), f'{sizes[key]:,}'] for i, key in enumerate(sweep.CHOICES, 1)]
    singles, combos = sweep.plan_size([sizes[k] for k in sweep.CHOICES])
    text = sweep.estimate_text(singles + combos, sweep.DEFAULT_EPOCHS, per_epoch)
    body = (f'<form method="post" action="/admin/scan/start" id="sweepStart" data-per-epoch="{per_epoch or ""}" '
            f'data-confirm-title="Start Model Tuning?" data-confirm="{ui.escape(sweep.warning_text(text))}" data-confirm-action="Start scan">'
            f'<input type="hidden" name="token" value="{ui.escape(t)}">'
            '<fieldset><legend>What to try, and in what order</legend>'
            '<p class="hint">Every setting from Training is ticked to start with. Untick a setting to keep its Training value. The Order number decides what is tried first: '
            '1 goes first in the one-at-a-time trials, and the combinations of the settings numbered first are tried together before the others change. '
            'Equal numbers keep the order shown.</p>' + ui.table(['Try', 'Order', 'Setting', 'Options'], rows, 'What to try and in what order') + '</fieldset>'
            + '<div class="fields two">' + ui.field('Epochs per trial', ui.number('epochs', sweep.MIN_TRIAL_EPOCHS, sweep.MAX_TRIAL_EPOCHS, sweep.DEFAULT_EPOCHS),
                                                    'Each trial trains this many epochs. More epochs rank trials closer to a real training run but take longer.') + '</div>'
            + f'<p class="hint" id="sweepEstimate" role="status" aria-live="polite">{ui.escape(text)} '
            f'The first {singles:,} trials change one thing at a time; the rest try every combination.</p>'
            + ui.check('random_order', 'Random order: try the same trials shuffled instead of in plan order (no trial twice; you can switch while it runs)', False)
            + ui.check('auto_candidate', 'Save a qualifying winner as a candidate: keep the exact trained weights of a new leader that beats the model in use, give them the '
                       'official holdout tests, and save a 5 of 5 result for your review with one alert. It is never made live automatically. Needs at least 1,001 epochs per trial.', True)
            + '<p class="hint">Before trials start, a scheduled data download that is due or was missed runs first, and trials wait while data revisions are held for review. '
              'If accepted data changes the verified data, tuning restarts on it.</p>'
            + '<button class="btn btn-primary">Start tuning</button></form>')
    return ui.card('Start Model Tuning', body, 'start', note='The estimate updates as you tick boxes or change the epochs. Starting a new run sets the earlier results aside; they are kept in the runtime folder.')


def limits_card(t):
    """Sliders for how much CPU the scan may use, normally and while training or testing runs. The running scan follows a change within seconds."""
    now = sweep.limits()

    def slider(name, label, value, note):
        return (f'<label class="field scan-slider"><span class="field-label"><span>{ui.escape(label)}: <output id="{name}Out" for="{name}">{value}%</output> of one CPU core</span></span>'
                f'<input type="range" id="{name}" name="{name}" min="10" max="100" step="5" value="{value}" '
                f'oninput="this.form.querySelector(\'#{name}Out\').value=this.value+\'%\'" aria-describedby="{name}Note">'
                f'<span class="note" id="{name}Note">{ui.escape(note)}</span></label>')
    body = ui.form('scan/limits', t, 'Save limits',
                   '<div class="fields two">'
                   + slider('cpu_share', 'Normally', now['cpu_share'], 'When no training or testing job is running.')
                   + slider('cpu_share_busy', 'While training or testing runs', now['cpu_share_busy'], 'Keeps the server free for regular model training and testing.')
                   + '</div>', 'secondary')
    return ui.card('Server resources', body, 'limits',
                   note='Model Tuning trains one trial at a time on one CPU thread at the lowest priority. These limits make it rest between epochs so it uses no more than this share of a core. '
                        'It also waits, without starting new work, while server RAM is at the 85% ceiling. Each trial\'s memory is small and fixed, so RAM is not a slider.')


def register(router, ctx):
    @router.get('/admin/scan')
    def scan_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        status, live = live_cards(repo, t)
        body = ui.heading(NAME, 'Finds good training settings for you. It tries settings and model inputs one trial at a time, in the background at low priority, '
                          'and always shows the best result so far. Trials are ranked on the validation months only; the three finalists are checked once on the test months '
                          'when the plan is finished. With Save a qualifying winner on, a leader that beats the model in use keeps its exact weights and is saved as a candidate only if all five '
                          'forecasts pass the official tests. It never approves a model: approving is always your decision.')
        body += f'<div id="scanLive" data-url="/admin/scan/live" data-status="{status}">{live}</div>'
        body += limits_card(t)
        if status not in ('running', 'paused'):
            body += start_card(repo, t)
        body += '<script type="module" src="/static/sweep.mjs?v=2"></script>'
        return ctx.page(NAME, body, row, active='scan')

    @router.get('/admin/scan/live')
    def scan_live(request: Request):
        row = ctx.require(request)
        status, live = live_cards(request.app.state.repo, row['csrf'])
        return HTMLResponse(live, headers={**ui.HEADERS, 'X-Scan-Status': status})

    @router.get('/admin/sweep')
    def old_address():
        return RedirectResponse('/admin/scan', 308)

    @router.post('/admin/scan/start')
    async def scan_start(request: Request):
        _, data = await ctx.protected(request)
        order = {}
        for key in sweep.CHOICES:
            try:
                order[key] = int(data.get(f'order_{key}', ''))
            except ValueError:
                pass
        vary = sweep.ordered([key for key in sweep.CHOICES if data.get(f'vary_{key}')], order)
        try:
            epochs = int(data.get('epochs', sweep.DEFAULT_EPOCHS))
            if data.get('auto_candidate') and epochs < sweep.WINNER_EPOCHS:
                raise ValueError(f'To save qualifying winners, each trial needs at least {sweep.WINNER_EPOCHS:,} epochs. Raise the epochs or untick Save a qualifying winner.')
            plan = sweep.start(request.app.state.repo, vary, epochs, order='random' if data.get('random_order') else 'plan', auto_candidate=bool(data.get('auto_candidate')))
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('admin', f'Model Tuning started: {plan.total:,} trials of {plan.epochs:,} epochs')
        return ctx.back('/admin/scan#status')

    def change(name):
        async def handler(request: Request):
            _, _ = await ctx.protected(request)
            try:
                sweep.command(name)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            request.app.state.repo.event('admin', f'Model Tuning {name}')
            return ctx.back('/admin/scan#status')
        return handler

    @router.post('/admin/scan/order')
    async def scan_order(request: Request):
        _, data = await ctx.protected(request)
        try:
            sweep.set_order(data.get('mode', ''))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('admin', 'Model Tuning now tries ' + ('random order' if data.get('mode') == 'random' else 'plan order'))
        return ctx.back('/admin/scan#status')

    @router.post('/admin/scan/limits')
    async def scan_limits(request: Request):
        _, data = await ctx.protected(request)
        try:
            chosen = sweep.set_limits(data.get('cpu_share'), data.get('cpu_share_busy'))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('admin', f"Model Tuning limits: {chosen['cpu_share']}% normally, {chosen['cpu_share_busy']}% while training or testing runs")
        return ctx.back('/admin/scan#limits')

    for name in ('pause', 'resume', 'stop'):
        router.add_api_route(f'/admin/scan/{name}', change(name), methods=['POST'])

    @router.post('/admin/scan/use')
    async def scan_use(request: Request):
        _, _ = await ctx.protected(request)
        try:
            sweep.use_best(request.app.state.repo)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return ctx.back('/admin/models#train')
