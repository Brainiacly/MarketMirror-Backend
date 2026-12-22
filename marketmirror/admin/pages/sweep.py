# /marketmirror/admin/pages/sweep.py
"""Settings sweep page (FR-ADM-14): choose what to try, start, pause, resume or stop, and see the best result so far."""
from fastapi import HTTPException, Request
from marketmirror.admin import ui
from marketmirror.forecasting import settings_sweep as sweep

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
                     ui.status_tag('AI better', 'ok') if lstm is not None and base and lstm < base else ui.status_tag('Baseline better', 'warn')])
    return rows


def register(router, ctx):
    @router.get('/admin/sweep')
    def sweep_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        current = sweep.state()
        status = current.get('status', 'idle')
        leader = sweep.best()
        per_epoch = sweep.seconds_per_epoch(repo)
        body = ui.heading('Settings sweep', 'Tries training settings and model inputs one trial at a time, in the background at low priority, and always shows the best result so far. '
                          'Trials are ranked on the validation months only; the three finalists are checked once on the test months when the plan is finished. '
                          'The sweep never saves or approves a model. Use the best settings in Training, then train, test and approve as usual. '
                          '<a href="/admin/models">Back to Training</a>')

        done = int(current.get('index', 0))
        total = int(current.get('total', 0))
        progress = f'{done:,} of {total:,} trials' + (f' ({done / total * 100:.1f}%)' if total else '')
        remaining = sweep.estimate_text(max(0, total - done), int((current.get('plan') or {}).get('epochs') or 0), per_epoch) if total and status in ('running', 'paused') else ''
        buttons = []
        if status == 'running':
            buttons.append(ui.form('sweep/pause', t, 'Pause', style='secondary'))
        if status == 'paused':
            buttons.append(ui.form('sweep/resume', t, 'Resume'))
        if status in ('running', 'paused'):
            buttons.append(ui.form('sweep/stop', t, 'Stop', style='danger',
                                   confirm=('Stop the settings sweep?', 'The trial in progress is not kept. The best result so far stays on this page. A new sweep starts over.', 'Stop sweep', True)))
        state_body = (f'<p><strong>{ui.escape(progress)}</strong>' + (f'. {ui.escape(remaining)}' if remaining else '') + '</p>'
                      + (f'<p class="hint">Started {ui.when(current.get("started_at"))}; last update {ui.when(current.get("updated_at"))}.</p>' if current.get('started_at') else '')
                      + (ui.actions(*buttons) if buttons else ''))
        body += ui.card('Sweep status', state_body, 'status', status=STATUS.get(status, (status, 'neutral')),
                        note='Pause, resume and stop survive a restart: a sweep left running starts again on its own when Market Mirror restarts.')

        if leader:
            best_body = (f'<p>Trial {leader["index"] + 1:,}. Score {ui.escape(score_text(leader.get("score")))}. '
                         'The score is the AI error divided by the baseline error on the validation months, averaged over the five series; lower is better and below 1 beats the baseline.</p>'
                         f'<p>{ui.escape(sweep.describe(leader))}</p>'
                         + ui.table(['Series', 'AI validation error', 'Baseline validation error', 'Better'], validation_rows(leader), 'Best trial by series')
                         + ui.actions(ui.form('sweep/use', t, 'Use these settings',
                                              confirm=('Use these settings in Training?', 'The training settings and model inputs are replaced with this trial\'s values. Nothing is trained or approved; train, test and approve as usual.', 'Use these settings', False))))
            body += ui.card('Best result so far', best_body, 'best', status=('Saved after every trial', 'ok'))
        finalists = sweep.read_json(sweep.folder() / 'finalists.json', [])
        if finalists:
            rows = [[f'{f["index"] + 1:,}', ui.escape(score_text(f.get('score'))),
                     ui.escape(', '.join(f'{k} {v:.3f}' for k, v in (f.get('test_months') or {}).items() if v is not None)), ui.escape(sweep.describe(f))] for f in finalists]
            body += ui.card('Finalists on the test months', ui.table(['Trial', 'Validation score', 'Test-month error', 'What it changed'], rows, 'Finalists'),
                            note='Checked once, after the plan finished. This does not change the ranking; the Testing page still decides whether a trained model qualifies.')
        recent = list(reversed(sweep.results(limit=15)))
        if recent:
            rows = [[f'{r["index"] + 1:,}', ui.escape(score_text(r.get('score')) if r.get('score') is not None else r.get('error', '—')), ui.escape(sweep.describe(r)),
                     ui.when(r.get('finished_at'))] for r in recent]
            body += ui.card('Latest trials', ui.table(['Trial', 'Score', 'What it changed', 'Finished'], rows, 'Latest trials'))

        if status not in ('running', 'paused'):
            boxes = ''.join(ui.check(f'vary_{key}', sweep.LABELS[key], True) for key in sweep.CHOICES)
            everything = len(sweep.make_plan(repo, sweep.CHOICES, sweep.DEFAULT_EPOCHS).first) if repo else 0
            plan_total = sweep.make_plan(repo, sweep.CHOICES, sweep.DEFAULT_EPOCHS).total
            warning = ('This can take weeks or longer. ' + sweep.estimate_text(plan_total, sweep.DEFAULT_EPOCHS, per_epoch)
                       + ' Choosing fewer settings or fewer epochs makes it shorter. It runs in the background at low priority; the site, data updates and training keep working.')
            start_body = (f'<form method="post" action="/admin/sweep/start" data-confirm-title="Start the settings sweep?" data-confirm="{ui.escape(warning)}" data-confirm-action="Start sweep">'
                          f'<input type="hidden" name="token" value="{ui.escape(t)}">'
                          '<fieldset><legend>What to try (every setting from Training is chosen to start with)</legend>' + boxes + '</fieldset>'
                          + '<div class="fields two">' + ui.field('Epochs per trial', ui.number('epochs', sweep.MIN_TRIAL_EPOCHS, sweep.MAX_TRIAL_EPOCHS, sweep.DEFAULT_EPOCHS),
                                                                  'Each trial trains this many epochs. More epochs rank trials closer to a real training run but take longer.') + '</div>'
                          + f'<p class="hint">With everything chosen and {sweep.DEFAULT_EPOCHS:,} epochs: {ui.escape(sweep.estimate_text(plan_total, sweep.DEFAULT_EPOCHS, per_epoch))} '
                          f'The first {everything:,} trials change one thing at a time; the rest try every combination.</p>'
                          '<button class="btn btn-primary">Start sweep</button></form>')
            body += ui.card('Start a sweep', start_body, 'start', note='Starting a new sweep sets the earlier results aside; they are kept in the runtime folder.')
        return ctx.page('Settings sweep', body, row, active='models')

    @router.post('/admin/sweep/start')
    async def sweep_start(request: Request):
        _, data = await ctx.protected(request)
        vary = [key for key in sweep.CHOICES if data.get(f'vary_{key}')]
        try:
            plan = sweep.start(request.app.state.repo, vary, int(data.get('epochs', sweep.DEFAULT_EPOCHS)))
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('admin', f'Settings sweep started: {plan.total:,} trials of {plan.epochs:,} epochs')
        return ctx.back('/admin/sweep#status')

    def change(name):
        async def handler(request: Request):
            _, _ = await ctx.protected(request)
            try:
                sweep.command(name)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            request.app.state.repo.event('admin', f'Settings sweep {name}')
            return ctx.back('/admin/sweep#status')
        return handler

    for name in ('pause', 'resume', 'stop'):
        router.add_api_route(f'/admin/sweep/{name}', change(name), methods=['POST'])

    @router.post('/admin/sweep/use')
    async def sweep_use(request: Request):
        _, _ = await ctx.protected(request)
        try:
            sweep.use_best(request.app.state.repo)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return ctx.back('/admin/models#train')
