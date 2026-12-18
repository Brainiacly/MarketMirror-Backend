# /marketmirror/admin/pages/models.py
"""MODEL MANAGEMENT in the order it is used, each step with its own status: 1 DOWNLOAD THE DATA (verified data,
link to Data updates), 2 TRAIN A NEW MODEL (TRAINING SETTINGS, SAVE SETTINGS, TRAIN MODEL with its output), 3 TEST THE
MODEL AND APPROVE IT (RUN MODEL TESTS, REVIEW CANDIDATE, NOT ELIGIBLE, APPROVE MODEL / REJECT MODEL after confirmation),
4 APPROVED MODEL in use with the method for each series, 5 MODEL HISTORY. Program tests are on Tests and logs."""
import re
from fastapi import HTTPException, Request
from filelock import FileLock, Timeout
from marketmirror.database import read
from marketmirror.admin import ui
from marketmirror.admin.pages.data import SERIES

STATES = {'approved': ('Approved — in use', 'ok'), 'retired': ('Previous version', 'neutral'), 'rejected': ('Rejected', 'bad')}


def candidate_state(meta):
    if meta.get('eligible'):
        return 'Ready to approve', 'ok'
    return ('Not eligible', 'bad') if meta.get('admin_tested') else ('Waiting for tests', 'warn')


def accuracy(meta):
    methods = meta.get('methods') or {}
    rows = []
    for key in ('home_lower', 'home', 'home_upper', 'rent', 'stock'):
        m = methods.get(key)
        if not isinstance(m, dict):
            continue
        unit = ' pts' if key == 'stock' else '%'
        fmt = lambda v: f'{v:.2f}{unit}' if isinstance(v, (int, float)) else '—'
        using = {'lstm': ui.status_tag('LSTM', 'ok'), 'statistical': ui.status_tag('Baseline', 'neutral'), 'none': ui.status_tag('Unavailable', 'bad')}.get(m.get('method'), '—')
        rows.append([ui.escape(SERIES[key]), fmt(m.get('lstm_error')), fmt(m.get('baseline_error')), fmt(m.get('error_limit')), using, ui.escape(str(m.get('reason', '')))])
    return ui.table(['Series', 'LSTM error', 'Baseline error', 'Allowed error', 'Forecast method', 'Why'], rows, 'Evaluation results') if rows else '<p>Not tested yet. Select Run model tests.</p>'


def register(router, ctx):
    def model_card(m, t, locked):
        from marketmirror.forecasting.five_series import BASELINE_POLICY
        meta, state = m['metadata_json'], m['state']
        label, kind = candidate_state(meta) if state == 'candidate' else STATES.get(state, (state, 'neutral'))
        version = ui.escape(m['id'])
        current = meta.get('protocol') == 'five-v1'
        ident = ui.hidden(version=m['id'])
        buttons = []
        if state == 'candidate' and current:
            buttons.append(ui.form('models/test', t, 'Run model tests', ident, 'secondary', disabled_reason=locked))
            ready = meta.get('eligible') and meta.get('admin_tested') and meta.get('baseline_policy') == BASELINE_POLICY
            buttons.append(ui.form('models/transition', t, 'Approve model', ident + ui.hidden(action='approve'), 'primary',
                                   confirm=('Approve this model?', f'Model {version[:8]} replaces the approved model for all forecasts, and the data is republished. The current model is kept as a previous version you can restore.', 'Approve model', False),
                                   disabled_reason=None if ready else 'Available after the model tests pass (Table 10).'))
            buttons.append(ui.form('models/transition', t, 'Reject model', ident + ui.hidden(action='reject'), 'danger',
                                   confirm=('Reject this model?', f'Model {version[:8]} will not be used. The approved model stays in use.', 'Reject model', True)))
        details = (f'<p>Trained {ui.when(meta.get("trained_at"))}. Data {ui.escape(str(meta.get("first_month", "?")))} to {ui.escape(str(meta.get("last_month", "?")))}.</p>'
                   + (accuracy(meta) if current else ui.message('Older model format. It cannot be approved; train a new model.', 'warn'))
                   + (f'<p class="note">{ui.escape(str(meta["reason"]))}</p>' if meta.get('reason') else ''))
        review = f'<details class="review"{" open" if state != "retired" else ""}><summary>Review candidate</summary>{details}</details>' if state == 'candidate' else details
        return (f'<article class="card model"><div class="card-head"><h3>Model {version[:8]} {ui.status_tag(label, kind)}</h3></div>{review}'
                f'{ui.actions(*buttons) if buttons else ""}</article>')

    @router.get('/admin/models')
    def models_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        from marketmirror.forecasting.training_settings import load_saved, FIELDS, EPOCHS, TrainingSettings
        models = sorted(repo.rows(read.model_rows()), key=lambda m: m['metadata_json'].get('trained_at', ''), reverse=True)
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        approved = [m for m in models if m['state'] == 'approved']
        candidates = [m for m in models if m['state'] == 'candidate']
        body = ui.heading('Models', 'A series uses the LSTM only when its tested error is below the baseline and within the limit: '
                          '5% for home values and 6% for rent 12 months ahead, and 4 percentage points for monthly stock returns (Table 10). '
                          'A candidate is used only after its tests pass and you approve it. Work through the steps in order: download, train, test, approve.')
        # 1. Download: the verified data the model learns from (Data updates downloads it)
        from marketmirror.data.prepared_market import published
        verified = published(repo).get('verified', {})
        latest = [max(verified[k]) for k in ('home', 'rent', 'stock') if verified.get(k)]
        data_status = (f'Data through {ui.when(min(latest))}', 'ok') if len(latest) == 3 else ('No data yet', 'warn')
        body += ui.card('1. Download the data', f'<p>Home values, rent and stock returns are downloaded and checked on Data updates, monthly or when you select Update data. '
                        f'Training uses only verified values.</p>' + ui.actions('<a class="btn btn-secondary" href="/admin/data">Open Data updates</a>'),
                        'data', status=data_status)
        # 2. Train: settings and the Train model button, with the job output right below
        settings, epochs = load_saved(repo)
        values = {'epochs': epochs, **{k: getattr(settings, k) for k in ('learning_rate', 'hidden', 'layers', 'lookback', 'patience')}}
        defaults = {'epochs': EPOCHS, **{k: getattr(TrainingSettings(), k) for k in ('learning_rate', 'hidden', 'layers', 'lookback', 'patience')}}
        controls = '<div class="fields three">' + ''.join(ui.field(label, ui.number(name, lo, hi, values[name], step)) for name, label, lo, hi, step in FIELDS) + '</div>'
        job = ctx.running()
        training = bool(job) and 'train' in str(job.get('label', '')).lower()
        train_status = ('Training now', 'warn') if training else (('Waiting for another job', 'warn') if locked else ('Ready to train', 'ok'))
        body += ui.card('2. Train a new model',
                        '<h3>Training settings ' + (ui.status_tag('Default values') if values == defaults else ui.status_tag('Your values saved', 'ok')) + '</h3>'
                        + ui.form('models/settings', t, 'Save settings', controls, 'secondary')
                        + '<h3>Start training</h3>' + ui.actions(ui.form('job/train', t, 'Train model', disabled_reason=locked)), 'train',
                        note='Settings are used the next time a model is trained, by you or by the monthly schedule; the defaults suit most data. '
                             'Training uses a copy of the verified data and never uses estimated values. It can take several minutes; progress appears below.',
                        status=train_status)
        body += ctx.job_panel(row)
        # 3. Test and approve candidates
        states = [candidate_state(m['metadata_json']) for m in candidates]
        if not candidates:
            review_status = ('No candidates', 'neutral')
        elif any(label == 'Ready to approve' for label, _ in states):
            review_status = ('Ready to approve', 'ok')
        elif any(label == 'Waiting for tests' for label, _ in states):
            review_status = ('Waiting for tests', 'warn')
        else:
            review_status = ('Not eligible', 'bad')
        body += ui.card('3. Test the model and approve it', ''.join(model_card(m, t, locked) for m in candidates) or '<p>No candidates. Select Train model in step 2 to create one.</p>',
                        'candidates', note='Model tests are here, not on Tests and logs: Run model tests measures each candidate\'s forecast error against the baseline '
                        'and the Table 10 limits. Then approve or reject the candidate.', status=review_status)
        # 4. Approved model in use
        body += ui.card('4. Approved model', ''.join(model_card(m, t, locked) for m in approved) or '<p>No model is approved yet. Train a model, test it and approve it.</p>',
                        'approved', note='Forecasts use this model. Each series shows the method it uses (Table 10).',
                        status=('In use', 'ok') if approved else ('None approved', 'warn'))
        # 5. Model history
        history = [[ui.escape(m['id'][:8]), ui.status_tag(*(candidate_state(m['metadata_json']) if m['state'] == 'candidate' else STATES.get(m['state'], (m['state'], 'neutral')))),
                    ui.when(m['metadata_json'].get('trained_at')), 'Yes' if m['metadata_json'].get('admin_tested') else 'No',
                    'Yes' if m['metadata_json'].get('eligible') else 'No'] for m in models]
        body += ui.card('5. Model history', ui.table(['Version', 'Status', 'Trained', 'Tested', 'Passed Table 10'], history, 'Model history') if history else '<p>No models yet.</p>',
                        'history', note='Previous approved versions can be restored from Backup and restore.',
                        status=(f'{len(models)} version{"s" if len(models) != 1 else ""}', 'neutral'))
        return ctx.page('Models', body, row, active='models')

    @router.post('/admin/models/settings')
    async def save_settings(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.forecasting.training_settings import save_from_form
        try:
            save_from_form(request.app.state.repo, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Training settings saved')
        return ctx.back('/admin/models')

    @router.post('/admin/models/test')
    async def model_test(request: Request):
        _, data = await ctx.protected(request)
        version = data.get('version', '')
        if not re.fullmatch(r'[0-9a-f]{32}', version):
            raise HTTPException(422, 'Choose a saved candidate.')
        ctx.start_job(f'Model tests for {version[:8]}', ['test', version])
        return ctx.back('/admin/models#job')

    @router.post('/admin/models/transition')
    async def model_transition(request: Request):
        _, data = await ctx.protected(request)
        repo = request.app.state.repo
        operation, version = data.get('action', ''), data.get('version', '')
        if operation not in ('approve', 'reject', 'rollback'):
            raise HTTPException(422, 'Unknown model action.')
        if ctx.running():
            raise HTTPException(409, 'Wait for the current job to finish.')
        try:
            with FileLock(str(ctx.root / 'runtime' / 'model-pipeline.lock'), timeout=0):
                if operation in ('approve', 'rollback'):
                    from marketmirror.forecasting.five_series import BASELINE_POLICY
                    from marketmirror.data.prepared_market import preflight_candidate, prepare
                    target = next((m for m in repo.rows(read.model_rows()) if m['id'] == version), None)
                    meta = target['metadata_json'] if target else {}
                    if not target or meta.get('protocol') != 'five-v1' or meta.get('baseline_policy') != BASELINE_POLICY or not meta.get('admin_tested') or not meta.get('eligible'):
                        raise ValueError('Only tested models that passed Table 10 can be approved or restored.')
                    preflight_candidate(repo, target, progress=lambda message: None)
                    repo.transition(version, operation)
                    prepare(repo, progress=lambda message: None)
                else:
                    repo.transition(version, operation)
            repo.event('admin', f'Model {version[:8]}: {operation}')
        except Timeout as exc:
            raise HTTPException(409, 'Wait for the current job to finish.') from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return ctx.back(ctx.same_site(request, '/admin/models'))
