# /marketmirror/admin/pages/models.py
"""MODEL MANAGEMENT in the order it is used, each step with its own status: 1 DOWNLOAD THE DATA (verified data, link to Data updates), 2 TRAIN A NEW MODEL (TRAINING SETTINGS, SAVE SETTINGS, TRAIN MODEL with its output), 3 TEST THE MODEL AND APPROVE IT (RUN MODEL TESTS, REVIEW CANDIDATE, NOT ELIGIBLE, APPROVE MODEL / REJECT MODEL after confirmation), 4 APPROVED MODEL in use with the method for each series, 5 MODEL HISTORY."""
import re
from fastapi import HTTPException, Request
from filelock import FileLock, Timeout
from marketmirror.database import read
from marketmirror.admin import ui
from marketmirror.core.model_names import name_of, full_name
from marketmirror.admin.pages.data import SERIES

STATES = {'approved': ('Approved — in use', 'ok'), 'retired': ('Previous version', 'neutral'), 'rejected': ('Rejected', 'bad')}


def candidate_state(meta):
    if meta.get('eligible'):
        return 'Ready to approve', 'ok'
    return ('Not eligible', 'bad') if meta.get('admin_tested') else ('Waiting for tests', 'warn')


def accuracy(meta, label=''):
    methods = meta.get('methods') or {}
    rows = []
    for key in ('home_lower', 'home', 'home_upper', 'rent', 'stock'):
        m = methods.get(key)
        if not isinstance(m, dict):
            continue
        unit = ' pts' if key == 'stock' else '%'
        fmt = lambda v: f'{v:.2f}{unit}' if isinstance(v, (int, float)) else '—'
        from marketmirror.forecasting.blend import label as blend_label
        using = {'lstm': ui.status_tag('LSTM qualified', 'ok'), 'statistical': ui.status_tag('Baseline used', 'neutral'), 'none': ui.status_tag('Unavailable', 'bad'),
                 'blend': ui.status_tag(blend_label(m['blend_weight']) if m.get('blend_weight') is not None else 'Blend', 'warn')}.get(m.get('method'), '—')
        reason = str(m.get('reason', ''))
        short = reason.split(':')[0].split(';')[0].split(' (')[0]
        detail = ui.escape(reason) + (f'<br>Blend tried: {ui.escape(str(m.get("blend_reason", "")))}' if m.get('blend_tried') and m.get('method') != 'blend' else '')
        why = f'<details class="why-detail"><summary>{ui.escape(short[:90])}</summary><p>{detail}</p></details>' if reason else '—'
        rows.append([ui.escape(SERIES[key]), fmt(m.get('lstm_error')), fmt(m.get('baseline_error')), (fmt(m.get('error_limit')) + (f' (accepted to {fmt(m.get("error_allowance"))})' if m.get('error_allowance') else '')), using, why])
    legend = ('<p class="note"><strong>How to read this.</strong> Each error is how far off the 12-month-ahead forecasts were on months the model never saw. '
              'Home values and rent use <strong>MAPE</strong> (mean absolute percentage error: the average miss, in percent). '
              'Stock returns use <strong>MAE</strong> (mean absolute error: the average miss, in percentage points). Lower is better. '
              'The <strong>baseline</strong> is a simple trend forecast; the LSTM is used only when it beats the baseline and is within the allowed error. '
              'A <strong>blend</strong> mixes the two, mostly LSTM, and must pass the same rules; it never counts as an LSTM pass. '
              '<a href="/admin/learn#accuracy">Learn more</a></p>')
    return (ui.table(['Series', 'LSTM error (MAPE or MAE)', 'Baseline error', 'Allowed error', 'Forecast method', 'Why'], rows, 'Evaluation results' + (f', {label}' if label else '')) + legend) if rows else '<p>Not tested yet. Select Run model tests.</p>'


def scan_origin_html(origin, meta):
    """The scan trial a candidate came from, and how it compared with the model in use on the same validation months."""
    from marketmirror.data.public_data import SERIES
    names = {k: name for k, name, *_ in SERIES}
    comparison = origin.get('comparison') or {}
    trial, live = comparison.get('trial') or {}, comparison.get('live')
    months = comparison.get('validation_months') or ['?', '?']

    def num(value, places=4):
        return f'{value:.{places}f}' if isinstance(value, (int, float)) else '—'
    facts = [['Tuning trial', f'{int(origin.get("trial") or 0):,}'], ['Tuning started', ui.when((origin.get('scan') or {}).get('started_at'))],
             ['Data snapshot', f'<code>{ui.escape(str(origin.get("snapshot", ""))[:12])}</code>'], ['Seed', ui.escape(str(meta.get('seed', '—')))],
             ['Epochs completed', f'{int(trial.get("epochs_completed") or 0):,}'], ['Validation months', f'{ui.escape(str(months[0]))} to {ui.escape(str(months[1]))}']]
    rows = [['Validation loss (shared scale)', num(trial.get('validation_loss'), 6), num((live or {}).get('validation_loss'), 6) if live else 'No model in use']]
    for key in ('home_lower', 'home', 'home_upper', 'rent', 'stock'):
        mine, theirs = (trial.get('series') or {}).get(key), ((live or {}).get('series') or {}).get(key)
        rows.append([ui.escape(names.get(key, key)) + ' validation error', num(mine, 3), num(theirs, 3) if live else '—'])
    against = f'Model in use ({ui.escape(live["id"][:8])})' if live else 'Model in use'
    return (ui.table(['Item', 'Value'], facts, 'Model Tuning origin')
            + ui.table(['Measure (lower is better)', 'This candidate', against], rows, 'Candidate compared with the model in use')
            + '<p class="hint">Both models were judged on the same data, split, horizons and scoring rules. The holdout months were not used for this comparison; '
              'they were used once, in the official tests shown above.</p>')


def inputs_fieldset(repo):
    """Model inputs: the five market series always; extra inputs only once their data has been downloaded."""
    from marketmirror.data import indicators
    from marketmirror.forecasting.five_series import TARGETS
    have = indicators.choices(repo)
    chosen = set(indicators.chosen(repo))
    options = list(indicators.MARKET_EXTRAS) + list(indicators.ACTIVE_KEYS)
    items = ''
    for key in options:
        name = indicators.names([key])[0]
        if key in have:
            items += f'<li>{ui.check("input_" + key, name, key in chosen)}</li>'
        else:
            where = '<a href="/admin/data#tab-indicators">download it first</a>' if key in indicators.BY_KEY else 'no data yet'
            items += f'<li class="unavailable"><span aria-hidden="true">✕</span> {ui.escape(name)} <small>(not available: {where})</small></li>'
    approved = next((m for m in repo.models() if m['state'] == 'approved'), None)
    using = (approved['metadata_json'].get('features') or [])[5:] if approved else None
    gone = [k for k in (using or []) if k in indicators.BY_KEY and k not in indicators.ACTIVE_KEYS]
    current = ('' if approved is None else '<p class="note">The approved model uses: ' + ui.escape(', '.join(indicators.names(using)) if using else 'the five market series only') + '.'
               + (f' {ui.escape(", ".join(indicators.names(gone)))} {"is" if len(gone) == 1 else "are"} no longer downloaded or offered, so the next model you train will not use '
                  f'{"it" if len(gone) == 1 else "them"}. The model in use keeps working with its stored data until it is replaced.' if gone else '') + '</p>')
    html = ('<fieldset class="model-inputs"><legend>Model inputs</legend>'
            '<p class="message warn" role="note"><strong>Changing the inputs means training a completely new model.</strong> A model is built for the exact inputs it was trained with: '
            'a saved model always keeps the inputs it was trained with, and testing checks those inputs. Inputs that have not been downloaded cannot be chosen.</p>'
            f'<p class="note">Always used: {ui.escape(", ".join(("Home values (middle, lower, upper)", "rent", "stock returns")))}. Extra inputs help the model read the economy; they are never forecast for comparisons and never change a comparison\'s own calculations.</p>'
            f'<ul class="input-list">{items}</ul>{current}</fieldset>')
    return html, chosen


def settings_form(repo, t, parts=False):
    """Training settings form: the basics, with every other setting under an expandable Advanced settings section."""
    from marketmirror.forecasting.training_settings import load_saved, FIELDS, EPOCHS, admin_defaults, ADVANCED, SAVED, form_value, OPTIMIZER_PRESETS, EXPERT, TARGET, preset_of
    settings, epochs = load_saved(repo)
    values = {'epochs': epochs, **{k: form_value(settings, k) for k in SAVED}}
    defaults = {'epochs': EPOCHS, **{k: form_value(admin_defaults(), k) for k in SAVED}}
    controls = '<div class="fields three">' + ''.join(ui.field(label, ui.number(name, lo, hi, values[name], step)) for name, label, lo, hi, step in FIELDS) + '</div>'

    def control(name, kind, options, lo, hi, step):
        if kind in ('choice', 'yesno'):
            pairs = options.items() if kind == 'choice' else (('true', 'Yes'), ('false', 'No'))
            return f'<select name="{name}">' + ''.join(f'<option value="{k}"{" selected" if values[name] == k else ""}>{ui.escape(v)}</option>' for k, v in pairs) + '</select>'
        return ui.number(name, lo, hi, values[name], step)
    fields = ''
    for name, label, kind, *rest in ADVANCED:
        if kind in ('choice', 'yesno'):
            fields += ui.field(label, control(name, kind, rest[0], None, None, None))
        else:
            fields += ui.field(label, control(name, 'number', None, kind, rest[0], rest[1]))
    chosen = preset_of(settings)
    exact = lambda v: ', '.join(f'{k.replace("adam_", "").replace("_", " ")} {x:g}' for k, x in v.items())
    fields += ui.field('Optimizer constants', '<select name="optimizer_preset">' + ''.join(
        f'<option value="{k}"{" selected" if chosen == k else ""}>{ui.escape(label)}</option>' for k, (label, _, _) in OPTIMIZER_PRESETS.items())
        + f'<option value="custom"{" selected" if chosen == "custom" else ""}>Custom (Expert settings)</option></select>',
        ' '.join(f'{label}: {why} ({exact(v)}).' for label, why, v in OPTIMIZER_PRESETS.values()))
    expert = ''.join(ui.field(label, ui.number(name, lo, hi, values[name], step)) for name, label, lo, hi, step in EXPERT)
    target = (ui.check('train_to_target', 'Train to target: stop as soon as one checkpoint meets every target that is on (after the fewest epochs)', values['train_to_target'] == 'true')
              + '<div class="fields three">' + ''.join(ui.field(label, ui.number(name, lo, hi, values[name], step)) for name, label, lo, hi, step in TARGET) + '</div>'
              + '<p class="hint">Only validation months are used; the final test months stay untouched. At a plateau the best checkpoint is kept and alpha is lowered within its limits; '
                'each change and the reason training stopped (targets met, or the budget ran out) are recorded with the model. Nothing is published automatically.</p>')
    changed = sum(values[name] != defaults[name] for name, *_ in ADVANCED) + sum(values[name] != defaults[name] for name, *_ in EXPERT)
    inputs_html, inputs_chosen = inputs_fieldset(repo)
    changed += bool(inputs_chosen)
    controls += (f'<details class="review advanced"><summary>Advanced settings{f" ({changed} changed)" if changed else ""}</summary>'
                 '<p class="note">Weight update method, layer activation, smart alpha, an optimizer preset and the ranges for the random starting weights and biases. '
                 'Each weight and bias starts at its own random value within its range. The defaults suit most data. <a href="/admin/learn#settings">What each setting means</a></p>'
                 f'<div class="fields three">{fields}</div>'
                 f'<details class="review expert"><summary>Expert settings (optimizer constants one by one; used when the preset is Custom)</summary><div class="fields four">{expert}</div></details>'
                 f'{inputs_html}</details>'
                 f'<details class="review target"><summary>Train to target{" (on)" if values["train_to_target"] == "true" else ""}</summary>{target}</details>')
    form = ('<div class="settings-forms">' + ui.form('models/settings', t, 'Save settings', controls, 'secondary')
            + ui.form('models/settings/reset', t, 'Reset to defaults', '', 'secondary',
                      confirm=('Reset the training settings?', 'Every training setting goes back to its recommended default, and the model inputs go back to the five market series only. Saved models are not changed.', 'Reset to defaults', False))
            + '</div>')
    return (form, values, defaults) if parts else form


def test_settings_form(repo, t):
    """Test settings: the pass rules (Table 10 limits at each horizon, the baseline rule and margin, tolerance, downturn allowance), apart from training."""
    from marketmirror.forecasting import test_settings as tests_config
    current = tests_config.load(repo)
    head = ''.join(f'<th scope="col">{h} months</th>' for h in tests_config.HORIZONS)
    body = ''
    for g in tests_config.GROUPS:
        cells = ''
        for h in tests_config.HORIZONS:
            name = f'limit_{g}_{h}'
            looser = current.looser_than_report(g, h)
            cells += (f'<td>{ui.number(name, .5, 100, f"{getattr(current, name):g}", .1)}'
                      f'<small class="hint">Default: {tests_config.REPORT_LIMITS[g][h]:g}{"" if not looser else " (yours is looser)"}</small></td>')
        body += f'<tr><th scope="row">{tests_config.GROUP_NAMES[g]} ({"points" if g == "stock" else "%"})</th>{cells}</tr>'
    grid = (f'<table class="limits-grid"><caption>Largest average error allowed at each horizon. A forecast is used only when it meets the standard limit, '
            f'even if your setting is looser.</caption><thead><tr><th scope="col">Series</th>{head}</tr></thead><tbody>{body}</tbody></table>')
    others = ''.join(ui.field(label, ui.number(name, low, high, f'{getattr(current, name):g}', step) + f'<small class="hint">{ui.escape(hint)}</small>')
                     for name, label, hint, low, high, step in tests_config.OTHER_FIELDS)
    beat = (f'<select name="beat_baseline"><option value="true"{" selected" if current.beat_baseline else ""}>Yes (the standard rule)</option>'
            f'<option value="false"{"" if current.beat_baseline else " selected"}>No, the limit is enough (below the standard)</option></select>')
    others += ui.field('LSTM must beat the baseline', beat + '<small class="hint">Beating the baseline is the main test.</small>')
    if tests_config.is_default(current):
        tag = ui.status_tag('Default values')
    elif tests_config.meets_report(current):
        tag = ui.status_tag('Your values, within the standard limits', 'ok')
    else:
        tag = ui.status_tag('Looser than the standard limits', 'warn')
    form = ('<div class="settings-forms">' + ui.form('models/test-settings', t, 'Save test settings', grid + f'<div class="fields three">{others}</div>', 'secondary')
            + ui.form('models/test-settings/reset', t, 'Restore defaults', '', 'secondary',
                      confirm=('Reset the test settings?', 'The limits, margin, tolerance and downturn allowance go back to the defaults. Models already tested keep their results until tested again.', 'Reset', False))
            + '</div>')
    return f'<h3>Test settings {tag}</h3>' + form, current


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
            job_reason = ctx.model_lock_reason() or ('A job is already running or waiting for this model.' if ctx.using(m['id']) else None)
            buttons.append(ui.form('models/test', t, 'Run model tests', ident, 'secondary', disabled_reason=job_reason))
            ready = meta.get('eligible') and meta.get('admin_tested') and meta.get('baseline_policy') == BASELINE_POLICY
            buttons.append(ui.form('models/transition', t, 'Approve model', ident + ui.hidden(action='approve'), 'primary',
                                   confirm=('Approve this model?', f'{full_name(m)} replaces the approved model for all forecasts, and the data is republished. The current model is kept as a previous version you can restore.', 'Approve model', False),
                                   disabled_reason=None if ready else 'Available after the model tests pass.'))
            from marketmirror.forecasting.blend import candidates_for_blend
            blendable = meta.get('admin_tested') and candidates_for_blend(meta)
            if blendable:
                names = ', '.join(SERIES.get(k, k) for k in blendable)
                buttons.append(ui.form('models/blend', t, 'Try a blend', ident, 'secondary', disabled_reason=job_reason,
                                       confirm=('Try a blended forecast?', f'For {names}, where the LSTM did not qualify, Market Mirror picks a mix that is mostly LSTM using the validation months, '
                                                'then tests it on the held-out months by the same rules. A blend that passes is used for that series once you approve the model; '
                                                'it is labeled as a blend everywhere and never counts as an LSTM pass.', 'Try a blend', False)))
            buttons.append(ui.form('models/transition', t, 'Reject model', ident + ui.hidden(action='reject'), 'danger',
                                   confirm=('Reject this model?', f'{full_name(m)} will not be used. The approved model stays in use.', 'Reject model', True)))
        details = (f'<p>Trained {ui.when(meta.get("trained_at"))}. Data {ui.escape(str(meta.get("first_month", "?")))} to {ui.escape(str(meta.get("last_month", "?")))}.</p>'
                   + (accuracy(meta, name_of(m)) if current else ui.message('Older model format. It cannot be approved; train a new model.', 'warn'))
                   + (f'<p class="note">{ui.escape(str(meta["reason"]))}</p>' if meta.get('reason') else ''))
        methods=meta.get('methods') or {}
        counts={method:sum(isinstance(v,dict) and v.get('method')==method for v in methods.values()) for method in ('lstm','statistical','blend')}
        summary=meta.get('training_summary') or {}
        loss=summary.get('best_validation_loss')
        loss_text=f'{loss:.5f}' if isinstance(loss,(int,float)) and __import__('math').isfinite(loss) else 'Unavailable'
        metrics=(f'<p class="model-metrics">{int(meta.get("total_epochs") or meta.get("epochs") or 0):,} epochs · Validation loss {loss_text} · '
                 f'LSTM {counts["lstm"]}/5 · Baseline {counts["statistical"]}/5 · Blend {counts["blend"]}/5</p>')
        review = metrics + f'<details class="review"><summary>Evidence and actions</summary>{details}{ui.actions(*buttons, *manage_buttons(m, t, locked))}</details>'
        return (f'<article class="card model"><div class="card-head"><h3><a href="/admin/models/{version}">{ui.escape(name_of(m))}</a> {ui.status_tag(label, kind)}</h3>{f'<p class="hint">Version {version[:8]}</p>' if meta.get('display_name') else ''}</div>{review}'
                '</article>')

    def manage_buttons(m, t, locked):
        """Restore (an earlier approved version) and Delete. Every model is trained from the start; none is continued from another."""
        version, state = m['id'], m['state']
        ident = ui.hidden(version=version)
        out = []
        if state == 'retired':
            out.append(ui.form('models/transition', t, 'Restore model', ident + ui.hidden(action='rollback'), 'secondary',
                               confirm=('Restore this model?', f'{full_name(m)} replaces the approved model for all forecasts, and the data is republished.', 'Restore model', False),
                               disabled_reason=locked))
        if state != 'approved':
            # Any model not in use can be deleted, tested or not, even while another job runs; only the model the running job is using is locked.
            busy_with_it = ctx.using(version)
            out.append(ui.form('models/delete', t, 'Delete model', ident, 'danger',
                               confirm=('Delete this model?', f'{full_name(m)}, its forecasts and its files are deleted. This cannot be undone.', 'Delete model', True),
                               disabled_reason='The running job is using this model.' if busy_with_it else None))
        return out

    def files_card(repo, t, locked):
        """Sizes, export, import, bulk delete, files with no model record, and the automatic cleanup."""
        from marketmirror.forecasting import model_files as mf
        stock = mf.inventory(repo)
        token = f'<input type="hidden" name="token" value="{ui.escape(t)}">'
        rows = []
        for m in stock['models']:
            pick = (f'<input type="checkbox" name="pick_{ui.escape(m["id"])}" value="1" aria-label="Select model {ui.escape(m["id"][:8])}">')
            rows.append([pick, f'<a href="/admin/models/{ui.escape(m["id"])}">{ui.escape(m.get("name") or m["id"][:8])}</a>', ui.status_tag(*STATES.get(m['state'], (m['state'], 'neutral'))),
                         ui.escape(mf.readable(m['bytes'])) if not m['missing'] else ui.status_tag('Files missing', 'bad'),
                         ui.status_tag('Kept: in use or previous', 'ok') if m['protected'] else '—'])
        bulk = (f'<form method="post" action="/admin/models/files/export">{token}'
                + (ui.table(['Select', 'Model', 'Status', 'Size on disk', 'Protected'], rows, 'Model files') if rows else '<p>No models yet.</p>')
                + f'<p><strong>Total model storage: {ui.escape(mf.readable(stock["total"]))}</strong></p>'
                + ui.check('confirm_delete', 'I understand deleting removes the selected models, their forecasts and their files, and cannot be undone', False)
                + '<div class="actions"><button class="btn btn-secondary">Export selected (.zip)</button>'
                + '<button class="btn btn-danger" formaction="/admin/models/files/delete">Delete selected</button></div></form>')
        orphans = ''
        if stock['orphans']:
            orows = [[f'<input type="checkbox" name="orphan_{i}" value="{ui.escape(o["name"])}" aria-label="Select {ui.escape(o["name"])}">', ui.escape(o['name']), ui.escape(mf.readable(o['bytes']))]
                     for i, o in enumerate(stock['orphans'])]
            orphans = (f'<h3>Files with no model record</h3><p class="hint">These folders are left from deleted or failed models. No page or forecast uses them.</p>'
                       f'<form method="post" action="/admin/models/files/orphans">{token}' + ui.table(['Select', 'Folder', 'Size'], orows, 'Files with no model record')
                       + '<div class="actions"><button class="btn btn-danger">Delete selected folders</button></div></form>')
        importer = (f'<h3>Import models</h3><form method="post" action="/admin/models/files/import" enctype="multipart/form-data">{token}'
                    + ui.field('Market Mirror model export (.zip)', '<input type="file" name="file" accept=".zip,application/zip" required>',
                               'Each model is checked against its checksums and saved as a candidate. It must pass the model tests again before it can be approved.')
                    + '<div class="actions"><button class="btn btn-secondary">Import</button></div></form>')
        settings = mf.cleanup_settings(repo)
        cleanup = (f'<h3>Automatic cleanup</h3><form method="post" action="/admin/models/files/cleanup">{token}'
                   + '<div class="fields two">'
                   + ui.field('Automatic cleanup', f'<select name="enabled"><option value="false"{"" if settings["enabled"] else " selected"}>Off</option>'
                              f'<option value="true"{" selected" if settings["enabled"] else ""}>On</option></select>')
                   + ui.field('Always keep this many of the newest other models', ui.number('keep', 1, 500, settings['keep']))
                   + ui.field('Delete only models older than (days)', ui.number('older_than_days', 1, 3650, settings['older_than_days']))
                   + ui.field('Run every (days)', ui.number('every_days', 1, 365, settings['every_days']))
                   + '</div>'
                   + f'<p class="hint">Last run: {ui.when(settings["last_run"]) if settings.get("last_run") else "never"}. The model in use and the previous approved model are never removed.</p>'
                   + '<div class="actions"><button class="btn btn-primary">Save cleanup settings</button></div></form>')
        return ui.card('3. Model files', bulk + orphans + importer + cleanup, 'files',
                       note='How much space each model uses. Export models to a .zip, for example to keep on a USB drive, and import them again later. '
                            'Delete several models at once, remove files no model uses, or turn on the automatic cleanup (off unless you turn it on).',
                       status=(mf.readable(stock['total']), 'neutral'))

    def picked(data):
        return [k[5:] for k, v in data.items() if k.startswith('pick_') and v]

    @router.post('/admin/models/files/export')
    async def files_export(request: Request):
        _, data = await ctx.protected(request)
        from fastapi.responses import Response
        from marketmirror.forecasting import model_files as mf
        try:
            payload = mf.export_zip(request.app.state.repo, picked(data))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        name = 'market-mirror-models-' + mf.datetime.now(mf.timezone.utc).strftime('%Y-%m-%d') + '.zip'
        request.app.state.repo.event('admin', f'Exported {len(picked(data))} model(s)')
        return Response(payload, media_type='application/zip', headers={'Content-Disposition': f'attachment; filename="{name}"', 'Cache-Control': 'no-store'})

    @router.post('/admin/models/files/delete')
    async def files_delete(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.forecasting import model_files as mf
        versions = picked(data)
        if not data.get('confirm_delete'):
            raise HTTPException(422, 'Tick the box to confirm that deleting cannot be undone.')
        if any(ctx.using(v) for v in versions):
            raise HTTPException(409, 'The running job is using one of these models. Wait for it to finish.')
        try:
            mf.delete_many(request.app.state.repo, versions)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('admin', f'Deleted {len(versions)} model(s): ' + ', '.join(v[:8] for v in versions))
        return ctx.back('/admin/model-library#files')

    @router.post('/admin/models/files/orphans')
    async def files_orphans(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.forecasting import model_files as mf
        names = [v for k, v in data.items() if k.startswith('orphan_') and v]
        removed = mf.remove_orphan_folders(request.app.state.repo, names)
        request.app.state.repo.event('admin', f'Removed {len(removed)} model folder(s) with no model record')
        return ctx.back('/admin/model-library#files')

    @router.post('/admin/models/files/import')
    async def files_import(request: Request):
        import secrets as _secrets
        from marketmirror.forecasting import model_files as mf
        row = ctx.require(request)
        form = await request.form(max_files=1, max_fields=4, max_part_size=mf.MAX_IMPORT_BYTES)
        if not _secrets.compare_digest(str(form.get('token', '')), row['csrf']):
            raise HTTPException(403, 'This form has expired. Reload the page and try again.')
        upload = form.get('file')
        if upload is None or not hasattr(upload, 'read'):
            raise HTTPException(422, 'Choose a model export (.zip) to import.')
        try:
            versions = mf.import_zip(request.app.state.repo, await upload.read())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('admin', f'Imported {len(versions)} model(s) as candidates: ' + ', '.join(v[:8] for v in versions))
        return ctx.back('/admin/testing#candidates')

    @router.post('/admin/models/files/cleanup')
    async def files_cleanup(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.forecasting import model_files as mf
        try:
            values = mf.save_cleanup(request.app.state.repo, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Automatic model cleanup ' + ('on' if values['enabled'] else 'off'))
        return ctx.back('/admin/model-library#files')

    @router.get('/admin/models')
    def models_page(request: Request):
        return model_pages(request, 'training')

    @router.get('/admin/testing')
    def testing_page(request: Request):
        return model_pages(request, 'testing')

    @router.get('/admin/model-library')
    def library_page(request: Request):
        return model_pages(request, 'library')

    @router.post('/admin/models/flow')
    async def save_flow(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.operations import automation
        auto = str(data.get('auto_test', 'true')).lower() in ('1', 'true', 'on', 'yes')
        automation.save(request.app.state.repo, 'training_flow', {'auto_test': auto})
        request.app.state.repo.event('settings', 'Automatic testing after training ' + ('on' if auto else 'off'))
        return ctx.back(ctx.same_site(request, '/admin/models') + '#train-model')

    def scan_banner():
        """One line under the Training heading that leads to the Best settings scan and says how it is doing."""
        from marketmirror.forecasting import settings_sweep as _sweep
        current = _sweep.state()
        status = current.get('status', 'idle')
        leader = _sweep.best()
        done, total = int(current.get('index', 0)), int(current.get('total', 0))
        if status in ('running', 'paused'):
            text = (f'Model Tuning is evaluating trial {min(done + 1, total):,} of {total:,}.' if status == 'running'
                    else f'Model Tuning is paused before trial {min(done + 1, total):,} of {total:,}.')
        elif leader:
            text = 'Model Tuning has a best-so-far result ready to use.'
        else:
            text = 'Not sure which settings to use? Model Tuning tries them for you in the background.'
        return f'<span class="scan-banner"> {ui.escape(text)} <a href="/admin/scan">Open Model Tuning</a></span>'

    def model_pages(request, part):
        """Training (download, train, history) and Testing (test settings and dashboard, approve, model in use) are separate pages."""
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        models = sorted(repo.models(), key=lambda m: m['metadata_json'].get('trained_at', ''), reverse=True)
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        models = [dict(m, _repo=repo) for m in models]
        approved = [m for m in models if m['state'] == 'approved']
        candidates = [m for m in models if m['state'] == 'candidate']
        from marketmirror.admin.pages.training import training_dashboard, testing_dashboard
        test_form, rules = test_settings_form(repo, t)
        rules_text = (f'Beating the baseline is the main test. A series uses the LSTM only when its error is {rules.rule_text()} and within the 12-month limit: '
                      f'{rules.effective_limit("home"):g}% for home values, {rules.effective_limit("rent"):g}% for rent and {rules.effective_limit("stock"):g} points for stock returns; '
                      'otherwise the baseline is used if it meets the limit. Each forecast is supported as far ahead as every tested horizon (12, 24, 36, 60 and 120 months) passes. '
                      'A candidate is used only after its tests pass and you approve it.')
        if part == 'library':
            body = ui.heading('Models', 'Every model in one place: the one in use, earlier versions and candidates. Select a version for its details, '
                              'restore an earlier approved version, export or import model files, or delete models you no longer need.')
        elif part == 'training':
            body = ui.heading('Training', 'Set how the model learns, then train. Training uses the verified data from Data updates. Training stops early once it is past the fewest epochs and has not improved for a while; '
                              'the new model is then tested (you can turn that off below) and you approve it on <a href="/admin/testing">Testing</a>. <a href="/admin/learn#training">Learn how training works</a>'
                              + scan_banner())
        else:
            body = ui.heading('Testing', rules_text + ' <a href="/admin/learn#accuracy">Learn how testing works</a>')
        tbody = ''
        # 2. Train: settings and the Train model button, with the job output right below
        form, values, defaults = settings_form(repo, t, parts=True)
        training = bool(ctx.active(('train',)))
        queued_train = any(q['kind'] == 'train' for q in ctx.queue)
        train_status = (('Training now', 'warn') if training else ('Waiting in the queue', 'warn') if queued_train
                        else ('Waiting for the data update', 'warn') if ctx.model_lock_reason() else ('Ready to train', 'ok'))
        from marketmirror.operations import automation as _auto
        auto_test = (_auto.load(repo, 'training_flow') or {}).get('auto_test', True)
        flow = ui.form('models/flow', t, 'Save', '<div class="fields two">' + ui.field('When training finishes', '<select name="auto_test">'
                       f'<option value="true"{" selected" if auto_test else ""}>Test the new model automatically</option>'
                       f'<option value="false"{"" if auto_test else " selected"}>Stop; I will test it on the Testing page</option></select>') + '</div>', 'secondary')
        lr = values.get('learning_rate') if isinstance(values, dict) else None
        recipe = ', '.join(x for x in (
            f'{values.get("layers")} layer{"s" if values.get("layers") != 1 else ""}' if isinstance(values, dict) and values.get('layers') else '',
            f'{values.get("hidden")} units' if isinstance(values, dict) and values.get('hidden') else '',
            f'{values.get("lookback")}-month lookback' if isinstance(values, dict) and values.get('lookback') else '',
            f'learning rate {float(lr):.6g}' if isinstance(lr, (int, float, str)) and str(lr).replace('.', '', 1).replace('e-', '', 1).isdigit() else '') if x)
        from marketmirror.forecasting.training_settings import size_estimate
        try:
            size = size_estimate(int(values['hidden']), int(values['layers']), int(values['lookback']), epochs=max(int(values['epochs']), int(values.get('max_epochs') or 0)))
            sized = (f'<p class="hint">Size: {size["weights"]:,} weights, about {size["memory_mb"]:,.0f} MB of memory; a round takes roughly '
                     + (f'{size["minutes"]:,.0f} minutes' if size['minutes'] < 120 else f'{size["minutes"] / 60:,.1f} hours') + ' (a rough guide; it depends on the server).'
                     + (' <strong>This is a heavy setup.</strong>' if size['heavy'] else '') + '</p>')
        except (TypeError, ValueError, KeyError):
            sized = ''
        summary = (f'<p class="recipe"><strong>Saved recipe:</strong> {ui.escape(recipe) or "the default settings"} '
                   + (ui.status_tag('Default values') if values == defaults else ui.status_tag('Your values saved', 'ok'))
                   + ' <a href="#train">Change the settings</a></p>' + sized)
        tbody += ui.card('Train a model', summary + flow + training_dashboard(ctx, request, row), 'train-model',
                        note=('When training finishes, the new model is tested automatically: the bar at the top switches to "Testing model …" and follows its five steps.'
                              if auto_test else 'When training finishes, the new model waits on the Testing page until you test it.'), status=train_status)
        tbody += ui.card('Training settings',
                        '<details class="review" id="trainSettings"><summary>Show and change how the model learns '
                        + (ui.status_tag('Default values') if values == defaults else ui.status_tag('Your values saved', 'ok')) + '</summary>'
                        + form + '<p class="hint">How missing months are filled is set under Schedule and missing data on <a href="/admin/data#schedule">Data updates</a>.</p>'
                        + '<div class="settings-file"><a class="btn btn-secondary" href="/admin/models/settings.json" download>Download these settings</a>'
                        + f'<form method="post" action="/admin/models/settings/import" enctype="multipart/form-data" class="inline-upload"><input type="hidden" name="token" value="{ui.escape(t)}">'
                        + '<label>Load settings from a file <input type="file" name="file" accept=".json,application/json" required></label>'
                        + '<button class="btn btn-secondary">Load settings</button></form></div></details>', 'train',
                        note='Training settings shape how the model learns. They are used the next time a model is trained, by you or by the monthly schedule; the defaults suit most data. '
                             'Training uses a copy of the verified data and never uses estimated values.')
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
        testing = bool(ctx.active(('test',)))
        # The editable test settings sit right below the live chart, still collapsible.
        settings_block = (f'<details class="review test-settings-inline" id="test-settings"><summary>Test settings: show and change the pass rules</summary>'
                          '<p class="note">Test settings decide whether a model is good enough to use; they do not change how it learns. '
                          f'After you change one, select Test selected model to judge a model by the new rules.</p>{test_form}</details>')
        xbody = ui.card('Test a model', testing_dashboard(ctx, request, row, settings_block), 'test-model',
                        note='Each new model is tested automatically when training finishes. Model tests are here, not on Tests and logs. Live charts update without changing your selection. Refresh results explicitly when you are ready.',
                        status=('Testing now', 'warn') if testing else None)
        xbody += ui.card('Approve or reject', ''.join(model_card(m, t, locked) for m in candidates) or '<p>No candidates. Train a model on <a href="/admin/models">Training</a> to create one.</p>',
                         'candidates', note='Review each candidate against the test settings, then approve it to put it in use or reject it. Approving changes the forecasts visitors see.',
                         status=review_status)
        # Models page: the model in use and every version
        lbody = ''
        lbody += ui.card('1. Model in use', ''.join(model_card(m, t, locked) for m in approved) or '<p>No model is approved yet. Train a model, test it and approve it.</p>',
                        'approved', note='Forecasts use this model. Each series shows the method it uses.',
                        status=('In use', 'ok') if approved else ('None approved', 'warn'))
        def lstm_count(meta):
            methods = meta.get('methods') or {}
            used = sum(1 for v in methods.values() if isinstance(v, dict) and v.get('method') == 'lstm')
            return f'{used} of {len(methods)}' if meta.get('admin_tested') and methods else '—'
        history = [[f'<a href="/admin/models/{ui.escape(m["id"])}">{ui.escape(name_of(m))}</a>' + (f'<br><small class="hint">{ui.escape(m["id"][:8])}</small>' if m['metadata_json'].get('display_name') else ''), ui.status_tag(*(candidate_state(m['metadata_json']) if m['state'] == 'candidate' else STATES.get(m['state'], (m['state'], 'neutral')))),
                    ui.when(m['metadata_json'].get('trained_at')), 'Yes' if m['metadata_json'].get('admin_tested') else 'No',
                    'Yes' if m['metadata_json'].get('eligible') else 'No', lstm_count(m['metadata_json']), f'{int(m["metadata_json"].get("total_epochs", m["metadata_json"].get("epochs", 0)) or 0):,}',
                    ui.actions(*manage_buttons(m, t, locked), *(['<a class="btn btn-secondary" href="/admin/testing#candidates">Review on Testing</a>'] if m['state'] == 'candidate' else []))] for m in models if m['state'] != 'approved']
        counts = {}
        for m in models:
            counts[m['state']] = counts.get(m['state'], 0) + 1
        summary = ''.join(f'<span class="model-count">{ui.status_tag(label, kind)} <strong>{counts.get(state, 0)}</strong></span>'
                          for state, label, kind in (('approved', 'In use', 'ok'), ('candidate', 'Candidates', 'warn'), ('retired', 'Earlier versions', 'neutral'), ('rejected', 'Rejected', 'bad')))
        lbody += ui.card('Other saved models', f'<div class="model-counts">{summary}</div>'
                         + (ui.table(['Model', 'Status', 'Trained', 'Tested', 'Passed the tests', 'Series using the LSTM', 'Epochs', 'Actions'], history, 'Other saved models') if history else '<p>No models yet.</p>'),
                         'history', note='Select a model to see its details or give it a name. Restore puts an earlier approved version back in use; Delete removes a model that is not in use.',
                         status=(f'{len(models)} version{"s" if len(models) != 1 else ""}', 'neutral'))
        if part == 'library':
            return ctx.page('Models', body + lbody + files_card(repo, t, locked), row, active='library')
        if part == 'training':
            return ctx.page('Training', body + tbody, row, active='models')
        return ctx.page('Testing', body + xbody, row, active='testing')

    @router.post('/admin/models/settings')
    async def save_settings(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.forecasting.training_settings import save_from_form
        try:
            save_from_form(request.app.state.repo, data)
            from marketmirror.data import indicators
            before = indicators.chosen(request.app.state.repo)
            after = indicators.save_chosen(request.app.state.repo, [k[6:] for k, v in data.items() if k.startswith('input_') and v])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Training settings saved' + ('' if before == after else '; model inputs changed to ' + (', '.join(after) or 'the five market series only') + ' (train a new model to use them)'))
        return ctx.back(ctx.same_site(request, '/admin/models'))

    @router.post('/admin/models/test-settings')
    async def save_test_settings(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.forecasting import test_settings as tests_config
        try:
            tests_config.save_from_form(request.app.state.repo, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Model test settings saved')
        return ctx.back(ctx.same_site(request, '/admin/models') + '#candidates')

    @router.post('/admin/models/test-settings/reset')
    async def reset_test_settings(request: Request):
        _, _ = await ctx.protected(request)
        from marketmirror.forecasting import test_settings as tests_config
        tests_config.reset(request.app.state.repo)
        request.app.state.repo.event('settings', 'Model test settings restored to the defaults')
        return ctx.back(ctx.same_site(request, '/admin/models') + '#candidates')

    @router.post('/admin/models/settings/reset')
    async def reset_settings(request: Request):
        _, _ = await ctx.protected(request)
        from marketmirror.forecasting.training_settings import KEY
        from marketmirror.operations import automation
        automation.save(request.app.state.repo, KEY, {})
        from marketmirror.data import indicators
        automation.save(request.app.state.repo, indicators.INPUTS_KEY, {'extra': []})
        request.app.state.repo.event('settings', 'Training settings reset to the defaults (model inputs: the five market series only)')
        return ctx.back(ctx.same_site(request, '/admin/models'))

    @router.post('/admin/models/delete')
    async def model_delete(request: Request):
        _, data = await ctx.protected(request)
        version = data.get('version', '')
        if not re.fullmatch(r'[0-9a-f]{32}', version):
            raise HTTPException(422, 'Choose a saved model.')
        if ctx.using(version):
            raise HTTPException(409, 'A running or waiting job is using this model. Wait for it to finish.')
        from marketmirror.forecasting.five_series import delete_model
        try:
            delete_model(request.app.state.repo, version)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('admin', f'Model {version[:8]} deleted')
        return ctx.back('/admin/model-library#history')

    @router.post('/admin/models/rename')
    async def model_rename(request: Request):
        _, data = await ctx.protected(request)
        version = data.get('version', '')
        if not re.fullmatch(r'[0-9a-f]{32}', version):
            raise HTTPException(422, 'Choose a saved model.')
        try:
            name = request.app.state.repo.rename_model(version, data.get('name', ''))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('admin', f'Model {version[:8]} ' + (f'named "{name}"' if name else 'name cleared'))
        return ctx.back(f'/admin/models/{version}#name')

    def recipe_of(meta):
        """A model's exact training settings and inputs, in the shape the Training form saves."""
        from marketmirror.forecasting.training_settings import SAVED
        used = (meta.get('training_summary') or {}).get('settings') or {}
        if not used:
            return None
        values = {k: used[k] for k in SAVED if k in used}
        return {'format': 'market-mirror-training-settings', 'version': 1, 'epochs': int(meta.get('epochs') or 1000), 'settings': values,
                'inputs': list((meta.get('features') or [])[5:])}

    def apply_recipe(repo, recipe):
        """Load a recipe into the Training form as the saved draft. Saved models are never changed."""
        from marketmirror.forecasting.training_settings import save_from_form, SAVED
        from marketmirror.data import indicators
        if not isinstance(recipe, dict) or recipe.get('format') != 'market-mirror-training-settings' or not isinstance(recipe.get('settings'), dict):
            raise ValueError('This file is not a Market Mirror training settings file.')
        values = {k: (('true' if v else 'false') if isinstance(v, bool) else str(v)) for k, v in recipe['settings'].items() if k in SAVED}
        inputs = [str(x) for x in recipe.get('inputs') or []]
        unknown = [x for x in inputs if x not in indicators.KEYS and x not in indicators.MARKET_EXTRAS and x not in indicators.NAMES_ALSO]
        if unknown:
            raise ValueError('The file names inputs this site does not have: ' + ', '.join(unknown))
        missing = [x for x in inputs if x not in indicators.choices(repo)]
        if missing:
            raise ValueError('These inputs have no downloaded data yet: ' + ', '.join(indicators.names(missing)) + '. Download them on Data updates > Economic indicators first.')
        save_from_form(repo, {'epochs': str(recipe.get('epochs', 1000)), **values})
        return indicators.save_chosen(repo, inputs)

    @router.post('/admin/models/clone')
    async def clone_settings(request: Request):
        _, data = await ctx.protected(request)
        repo = request.app.state.repo
        found = next((m for m in repo.models() if m['id'] == data.get('version')), None)
        recipe = recipe_of(found['metadata_json']) if found else None
        if recipe is None:
            raise HTTPException(422, 'This model has no recorded settings to copy.')
        try:
            apply_recipe(repo, recipe)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        repo.event('settings', f'Training settings copied from model {found["id"][:8]} into a new draft; the model itself is unchanged')
        return ctx.back('/admin/models#train')

    @router.get('/admin/models/view')
    def view_training(request: Request):
        """View training: the live training graph, its progress and the latest finished rounds, apart from the settings."""
        row = ctx.require(request)
        repo = request.app.state.repo
        from marketmirror.admin.pages.training import training_dashboard
        recent = sorted((m for m in repo.models() if m['metadata_json'].get('training_summary')), key=lambda m: m['metadata_json'].get('trained_at', ''), reverse=True)[:5]
        rows = [[f'<a href="/admin/models/{ui.escape(m["id"])}">{ui.escape(name_of(m))}</a>', ui.when(m['metadata_json'].get('trained_at')),
                 f'{int(m["metadata_json"]["training_summary"].get("epochs_completed") or 0):,}', ui.escape(str(m['metadata_json']['training_summary'].get('stop_reason', '—'))),
                 f'<a href="/admin/testing#candidates">Test or review</a>' if m['state'] == 'candidate' else ui.escape(STATES.get(m['state'], (m['state'],))[0])]
                for m in recent]
        body = ui.heading('View training', 'The live graph while a model trains: epoch, elapsed time, learning rate and losses. The settings are on Train a model.')
        body += ui.card('Training now', training_dashboard(ctx, request, row), 'train-model')
        body += ui.card('Latest training rounds', ui.table(['Model', 'Trained', 'Epochs', 'Why it stopped', 'Next'], rows, 'Latest training rounds') if rows
                        else '<p>No model has been trained yet.</p>', 'rounds')
        body += ctx.job_panel(row)
        return ctx.page('View training', body, row, active='view')

    @router.get('/admin/models/settings.json')
    def current_settings_file(request: Request):
        ctx.require(request)
        from fastapi.responses import JSONResponse
        from marketmirror.forecasting.training_settings import load_saved, SAVED, form_value
        from marketmirror.data import indicators
        settings, epochs = load_saved(request.app.state.repo)
        body = {'format': 'market-mirror-training-settings', 'version': 1, 'epochs': epochs, 'settings': {k: getattr(settings, k) for k in SAVED},
                'inputs': list(indicators.chosen(request.app.state.repo))}
        return JSONResponse(body, headers={'Content-Disposition': 'attachment; filename="training-settings.json"', 'Cache-Control': 'no-store'})

    @router.post('/admin/models/settings/import')
    async def import_settings(request: Request):
        import secrets as _secrets, json
        row = ctx.require(request)
        form = await request.form(max_files=1, max_fields=4, max_part_size=200_000)
        if not _secrets.compare_digest(str(form.get('token', '')), row['csrf']):
            raise HTTPException(403, 'This form has expired. Reload the page and try again.')
        upload = form.get('file')
        if upload is None or not hasattr(upload, 'read'):
            raise HTTPException(422, 'Choose a training settings file (.json) to load.')
        try:
            recipe = json.loads((await upload.read()).decode('utf-8'))
            apply_recipe(request.app.state.repo, recipe)
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(422, str(exc) if isinstance(exc, ValueError) and 'JSON' not in type(exc).__name__ else 'The file could not be read as training settings.') from exc
        request.app.state.repo.event('settings', 'Training settings loaded from a file; review them, then train')
        return ctx.back('/admin/models#train')

    @router.get('/admin/models/{version}/settings.json')
    def model_settings_file(version: str, request: Request):
        ctx.require(request)
        from fastapi.responses import JSONResponse
        found = next((m for m in request.app.state.repo.models() if m['id'] == version), None)
        recipe = recipe_of(found['metadata_json']) if found else None
        if recipe is None:
            raise HTTPException(404, 'This model has no recorded settings.')
        return JSONResponse(recipe, headers={'Content-Disposition': f'attachment; filename="model-{version[:8]}-settings.json"', 'Cache-Control': 'no-store'})

    @router.get('/admin/models/{version}')
    def model_detail(version: str, request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        if not re.fullmatch(r'[0-9a-f]{32}', version):
            raise HTTPException(404, 'Model not found')
        m = next((x for x in repo.models() if x['id'] == version), None)
        if m is None:
            raise HTTPException(404, 'Model not found')
        return ctx.page(name_of(m), detail_page(m, row, repo), row, active='library')

    def detail_page(m, row, repo):
        from marketmirror.forecasting.artifact_paths import model_path
        meta, state = m['metadata_json'], m['state']
        label, kind = candidate_state(meta) if state == 'candidate' else STATES.get(state, (state, 'neutral'))
        summary = meta.get('training_summary') or {}
        facts = [['Name', ui.escape(meta.get('display_name') or 'No name yet')], ['Status', ui.status_tag(label, kind)], ['Version', f'<code>{ui.escape(m["id"])}</code>'],
                 ['Trained', ui.when(meta.get('trained_at'))], ['Tested', ui.when(meta.get('tested_at')) if meta.get('admin_tested') else 'Not yet'],
                 ['Data', f'{ui.escape(str(meta.get("first_month", "?")))} to {ui.escape(str(meta.get("last_month", "?")))}'],
                 ['Training, validation and test periods', f'through {ui.escape(str(meta.get("train_through", "?")))}, through {ui.escape(str(meta.get("validation_through", "?")))}, then to {ui.escape(str(meta.get("last_month", "?")))}'],
                 ['Epochs this round (ran / fewest)', f'{int(summary.get("epochs_completed", meta.get("epochs", 0)) or 0):,} / {int(meta.get("epochs", 0) or 0):,}'],
                 ['Why training stopped', ui.escape(str(summary.get('stop_reason', '—')))], ['Total epochs', f'{int(meta.get("total_epochs", meta.get("epochs", 0)) or 0):,}'],
                 ['Chosen epoch', f'{summary.get("best_epoch", meta.get("best_epoch", "—"))} (middle of the best {summary.get("stable_window", "—")} consecutive epochs)'],
                 ['Validation loss at chosen epoch', f'{summary["best_validation_loss"]:.6f}' if isinstance(summary.get('best_validation_loss'), (int, float)) else '—'],
                 ['Inputs', ui.escape(', '.join(__import__('marketmirror.data.indicators', fromlist=['names']).names((meta.get('features') or [])[5:])) or 'The five market series only')],
                 ['Learning rate (alpha)', f'{meta["learning_rate"]:.6g}' if isinstance(meta.get('learning_rate'), (int, float)) else '—'], ['Hidden units, layers, lookback', f'{meta.get("hidden", "—")}, {meta.get("layers", "—")}, {meta.get("lookback", "—")} months'],
                 ['Training time', f'{summary["duration_seconds"] / 60:.1f} minutes' if isinstance(summary.get('duration_seconds'), (int, float)) else '—']]
        body = ui.heading(ui.escape(name_of(m)), '<a href="/admin/model-library">Back to Models</a> · <a href="/admin/models">Training</a> · <a href="/admin/testing">Testing</a>')
        rename = ui.form('models/rename', row['csrf'], 'Save name',
                         ui.hidden(version=m['id']) + ui.field('Model name', f'<input type="text" name="name" maxlength="60" value="{ui.escape(meta.get("display_name") or "")}" '
                                                                 f'placeholder="Model {ui.escape(m["id"][:8])}" autocomplete="off">',
                                                                 'Up to 60 characters. Leave it empty to go back to the version number. Only the name changes; the model, its tests and its forecasts stay the same.'),
                         'secondary')
        body += ui.card('Name', rename, 'name')
        recipe = recipe_of(meta)
        if recipe:
            from marketmirror.forecasting.training_settings import preset_of, TrainingSettings, OPTIMIZER_PRESETS
            try:
                preset = OPTIMIZER_PRESETS.get(preset_of(TrainingSettings(**{k: v for k, v in (meta.get('training_summary') or {}).get('settings', {}).items() if k in TrainingSettings.__dataclass_fields__})), ('Custom',))[0]
            except (TypeError, ValueError):
                preset = 'Custom'
            shown = [[ui.escape(k.replace('_', ' ')), ui.escape(f'{v:.6g}' if isinstance(v, float) else str(v))] for k, v in recipe['settings'].items()]
            targets = (meta.get('training_summary') or {}).get('targets') or {}
            body += ui.card('Exact settings and inputs', ui.table(['Setting', 'Value'], [['Fewest epochs', f'{recipe["epochs"]:,}'], ['Optimizer preset', ui.escape(preset)],
                                                                                    ['Extra inputs', ui.escape(', '.join(recipe['inputs']) or 'none')]] + shown, 'Exact settings')
                            + (f'<p class="note">Train to target: {"targets met at epoch " + format(targets.get("met_at"), ",") if targets.get("met") else "targets not met"}; '
                               f'{targets.get("restarts", 0)} restart(s).</p>' if targets.get('on') else '')
                            + ui.actions(ui.form('models/clone', row['csrf'], 'Start a new candidate from these settings', ui.hidden(version=m['id']), 'secondary',
                                                 confirm=('Copy these settings?', 'The Training form gets these exact settings and inputs as a new draft. This model is not changed. Review them, then select Train new model.', 'Copy settings', False)),
                                         f'<a class="btn btn-secondary" href="/admin/models/{ui.escape(m["id"])}/settings.json" download>Download these settings</a>'),
                            'recipe', note='Copying never overwrites this model; it only fills the Training form so you can adjust and train a new candidate.')
        body += ui.card('Summary', ui.table(['Item', 'Value'], facts, 'Model summary') + ui.actions(*manage_buttons(dict(m, _repo=repo), row['csrf'], 'Another job is running. Wait for it to finish.' if ctx.busy() else None)), 'summary')
        body += ui.card('Accuracy against the test rules', accuracy(meta) if meta.get('protocol') == 'five-v1' else '<p>Older model format.</p>', 'accuracy',
                        note=ui.escape(str(meta.get('reason', ''))))
        origin = meta.get('scan_origin')
        if isinstance(origin, dict):
            body += ui.card('From Model Tuning', scan_origin_html(origin, meta), 'scan-origin', status=('Exact trained weights', 'ok'),
                            note='These are the weights Model Tuning trained, byte for byte, not a retrained copy. They passed the official holdout tests before being saved. '
                                 'Approving is still your decision.')
        ranges = summary.get('ranges') or []
        if ranges:
            chosen = summary.get('best_epoch')
            best = sorted(ranges, key=lambda r: r['average'])[:5]
            def range_row(r):
                mark = ui.status_tag('Chosen', 'ok') if isinstance(chosen, int) and r['first'] <= chosen <= r['last'] else ''
                return [f'{r["first"]:,}–{r["last"]:,}', f'{r["average"]:.6f}', f'{r["lowest"]:.6f} to {r["highest"]:.6f}', f'{r["alpha"]:g}', mark]
            head = ['Epochs', 'Average validation loss', 'Range (lowest to highest)', 'Alpha', '']
            body += ui.card('Where training did well', ui.table(head, [range_row(r) for r in best], 'Best ranges')
                            + f'<details class="review"><summary>All {len(ranges):,} ranges</summary>' + ui.table(head, [range_row(r) for r in ranges], 'All ranges') + '</details>', 'ranges',
                            note='Training is split into ranges of consecutive epochs. A range with a low average and a narrow spread was consistently good, not lucky once. '
                                 'The saved model is the middle epoch of the best range. Validation loss is the balanced mean squared error on held-out months (lower is better). '
                                 '<a href="/admin/learn#training">Learn more</a>')
        tests_in = meta.get('input_tests') or {}
        extra = (meta.get('features') or [])[5:]
        if extra or tests_in.get('inputs'):
            from marketmirror.data import indicators
            def effect(v):
                return '—' if not isinstance(v, (int, float)) else f'{v:+.2f}'
            rows = [[ui.escape(indicators.names([r['input']])[0]), f"{r['holdout_months_with_data']} of {r['holdout_months']}",
                     'Yes' if r['available_now'] else 'No', effect(r['error_without_it_minus_with_it'].get('home')), effect(r['error_without_it_minus_with_it'].get('rent')),
                     effect(r['error_without_it_minus_with_it'].get('stock')), ui.status_tag('Passed', 'ok') if r['passed'] else ui.status_tag('Failed', 'bad')]
                    for r in tests_in.get('inputs', [])]
            body += ui.card('Model inputs test', (ui.table(['Input', 'Holdout months with data', 'In today\'s data', 'Home: error change if hidden', 'Rent', 'Stock', 'Result'], rows, 'Model inputs test')
                            if rows else ui.message('Trained with ' + ui.escape(', '.join(indicators.names(extra))) + '. Run the test to check these inputs.', 'info')), 'inputs',
                            note='Testing checks the inputs this model was trained with. Each must have data in the holdout months and in today\'s data. '
                                 'The error change is holdout error with the input hidden minus with it: positive means the input helps. To use different inputs, train a new model.')
        down = meta.get('downturn_evaluation') or {}
        if down:
            rows = [[ui.escape(SERIES.get(k, k)), f'{v["lstm"]:.2f}' if isinstance(v.get('lstm'), (int, float)) else '—', f'{v["statistical"]:.2f}' if isinstance(v.get('statistical'), (int, float)) else '—', 'Yes' if v.get('coverage_passed') else 'No'] for k, v in down.get('series', {}).items()]
            body += ui.card('Housing downturn test', ui.table(['Series', 'LSTM error', 'Baseline error', 'Enough data'], rows, 'Downturn test'), 'downturn',
                            note=f'{ui.escape(str(down.get("first", "?")))} to {ui.escape(str(down.get("last", "?")))}, with the model refit on earlier data only.')
        try:
            folder = model_path(ctx.root, m['artifact']).parent
        except ValueError:
            folder = None  # model files are missing or stored elsewhere: show the database details only
        for name, title in (('TrainingSummary.txt', 'Training report'), ('TestingSummary.txt', 'Testing report')):
            path = folder / name if folder else None
            if path and path.is_file():
                body += ui.card(title, ui.output(name.split('.')[0], path.read_text(encoding='utf-8', errors='replace')[-20000:], title))
        epochs_file = folder / 'TrainingEpochs.csv' if folder else None
        if epochs_file and epochs_file.is_file():
            lines = epochs_file.read_text(encoding='utf-8').splitlines()
            body += ui.card('Training by epoch', ui.output('epochs', '\n'.join(lines[:1] + lines[-200:]), 'Training by epoch'), note='The last 200 epochs: training loss, validation loss, gradient and learning rate.')
        return body

    @router.post('/admin/models/test')
    async def model_test(request: Request):
        _, data = await ctx.protected(request)
        version = data.get('version', '')
        if not re.fullmatch(r'[0-9a-f]{32}', version):
            raise HTTPException(422, 'Choose a saved candidate.')
        ctx.start_job(f'Model tests for {version[:8]}', ['test', version], stoppable=True, repo=request.app.state.repo)
        return ctx.back('/admin/testing?model=' + version)

    @router.post('/admin/models/blend')
    async def model_blend(request: Request):
        _, data = await ctx.protected(request)
        version = data.get('version', '')
        if not re.fullmatch(r'[0-9a-f]{32}', version):
            raise HTTPException(422, 'Choose a tested candidate.')
        from marketmirror.forecasting.blend import candidates_for_blend
        found = next((m for m in request.app.state.repo.models() if m['id'] == version and m['state'] == 'candidate'), None)
        if found is None or not found['metadata_json'].get('admin_tested') or not candidates_for_blend(found['metadata_json']):
            raise HTTPException(422, 'A blend can be tried only for a tested candidate with a series whose LSTM did not qualify.')
        ctx.start_job(f'Blend test for {version[:8]}', ['blend', version], stoppable=True, repo=request.app.state.repo)
        return ctx.back(ctx.same_site(request, '/admin/testing') + '#job')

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
            from marketmirror.operations.pipeline import exclusive
            with exclusive(ctx.root):
                if operation in ('approve', 'rollback'):
                    from marketmirror.forecasting.five_series import BASELINE_POLICY
                    from marketmirror.data.prepared_market import preflight_candidate, prepare
                    target = next((m for m in repo.models() if m['id'] == version), None)
                    meta = target['metadata_json'] if target else {}
                    if not target or meta.get('protocol') != 'five-v1' or meta.get('baseline_policy') != BASELINE_POLICY or not meta.get('admin_tested') or not meta.get('eligible'):
                        raise ValueError('Only tested models that passed the tests can be approved or restored.')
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
