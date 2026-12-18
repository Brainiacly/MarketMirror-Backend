# /marketmirror/admin/pages/models.py
"""MODEL MANAGEMENT: the approved model and the method used for each series, candidates with their evaluation
(REVIEW CANDIDATE, NOT ELIGIBLE), APPROVE MODEL / REJECT MODEL after confirmation, TRAINING SETTINGS with
SAVE SETTINGS, TRAIN MODEL with its output, and MODEL HISTORY."""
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
        from marketmirror.forecasting.training_settings import load_saved, FIELDS
        models = sorted(repo.rows(read.model_rows()), key=lambda m: m['metadata_json'].get('trained_at', ''), reverse=True)
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        approved = [m for m in models if m['state'] == 'approved']
        candidates = [m for m in models if m['state'] == 'candidate']
        body = ui.heading('Model management', 'A series uses the LSTM only when its tested error is below the baseline and within the limit: '
                          '5% for home values and 6% for rent 12 months ahead, and 4 percentage points for monthly stock returns (Table 10). '
                          'A candidate is used only after its tests pass and you approve it.')
        body += '<h2 class="section-title">Approved model</h2>' + (''.join(model_card(m, t, locked) for m in approved) or ui.message('No model is approved yet. Train a model, test it and approve it.', 'warn'))
        body += '<h2 class="section-title">Candidates</h2>' + (''.join(model_card(m, t, locked) for m in candidates) or '<p>No candidates. Select Train model to create one.</p>')
        settings, epochs = load_saved(repo)
        values = {'epochs': epochs, **{k: getattr(settings, k) for k in ('learning_rate', 'hidden', 'layers', 'lookback', 'patience')}}
        controls = '<div class="fields three">' + ''.join(ui.field(label, ui.number(name, lo, hi, values[name], step)) for name, label, lo, hi, step in FIELDS) + '</div>'
        body += ui.card('Training settings', ui.form('models/settings', t, 'Save settings', controls),
                        note='Used the next time a model is trained, by you or by the monthly schedule. The defaults suit most data.')
        body += ui.card('Train a new model', ui.actions(ui.form('job/train', t, 'Train model', disabled_reason=locked)),
                        note='Training uses a copy of the verified data and never uses estimated values. It can take several minutes; progress appears below.')
        body += ctx.job_panel(row)
        history = [[ui.escape(m['id'][:8]), ui.status_tag(*(candidate_state(m['metadata_json']) if m['state'] == 'candidate' else STATES.get(m['state'], (m['state'], 'neutral')))),
                    ui.when(m['metadata_json'].get('trained_at')), 'Yes' if m['metadata_json'].get('admin_tested') else 'No',
                    'Yes' if m['metadata_json'].get('eligible') else 'No'] for m in models]
        body += ui.card('Model history', ui.table(['Version', 'Status', 'Trained', 'Tested', 'Passed Table 10'], history, 'Model history') if history else '<p>No models yet.</p>',
                        'history', note='Previous approved versions can be restored from Backup &amp; recovery.')
        return ctx.page('Model management', body, row, active='models')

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
