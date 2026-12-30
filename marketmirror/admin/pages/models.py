# /marketmirror/admin/pages/models.py
"""MODEL MANAGEMENT in the order it is used, each step with its own status: 1 DOWNLOAD THE DATA (verified data, link to Data updates), 2 TRAIN A NEW MODEL (TRAINING SETTINGS, SAVE SETTINGS, TRAIN MODEL with its output), 3 TEST THE MODEL AND APPROVE IT (RUN MODEL TESTS, REVIEW CANDIDATE, NOT ELIGIBLE, APPROVE MODEL / REJECT MODEL after confirmation), 4 APPROVED MODEL in use with the method for each series, 5 MODEL HISTORY."""
import re
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from marketmirror.admin.pages import start_values
from filelock import Timeout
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
        using = {'lstm': ui.status_tag('LSTM qualified', 'ok'), 'statistical': ui.status_tag('Baseline used', 'neutral'), 'none': ui.status_tag('Unavailable', 'bad')}.get(m.get('method'), '—')
        reason = str(m.get('reason', ''))
        short = reason.split(':')[0].split(';')[0].split(' (')[0]
        detail = ui.escape(reason)
        why = f'{ui.escape(short[:90])}{ui.info("Why: " + SERIES[key], detail)}' if reason else '—'
        rows.append([ui.escape(SERIES[key]), fmt(m.get('lstm_error')), fmt(m.get('baseline_error')), (fmt(m.get('error_limit')) + (f' (accepted to {fmt(m.get("error_allowance"))})' if m.get('error_allowance') else '')), using, why])
    legend = ('<p class="note"><strong>How to read this.</strong> Each error is how far off the 12-month-ahead forecasts were on months the model never saw. '
              'Home values and rent use <strong>MAPE</strong> (mean absolute percentage error: the average miss, in percent). '
              'Stock returns use <strong>MAE</strong> (mean absolute error: the average miss, in percentage points). Lower is better. '
              'The <strong>baseline</strong> is a simple trend forecast; the LSTM is used only when it beats the baseline and is within the allowed error. '
              '<a href="/admin/learn#accuracy">Learn more</a></p>')
    return (ui.table(['Series', 'LSTM error (MAPE or MAE)', 'Baseline error', 'Allowed error', 'Forecast method', 'Why'], rows, 'Evaluation results' + (f', {label}' if label else '')) + legend) if rows else '<p>Not tested yet. Select Run model tests.</p>'


# Every model belongs to one of these, everywhere it is listed (Saved models, the Clone list): what it can do now.
SECTIONS = (('approved', 'In use'), ('usable', 'Can be used'), ('untested', 'Not tested yet'), ('failed', 'Did not pass'), ('rejected', 'Rejected'))


def section_of(m):
    """Which of SECTIONS a model is in."""
    meta, state = m['metadata_json'], m['state']
    if state in ('approved', 'rejected'):
        return state
    if state == 'retired':
        return 'usable'  # used before: it passed, and can be put back in use
    if meta.get('protocol') != 'five-v1':
        return 'failed'  # an old format that can no longer be tested
    if not meta.get('admin_tested'):
        return 'untested'
    return 'usable' if meta.get('eligible') else 'failed'


def downturn_results(meta):
    """Each home value forecast's downturn test result, by the rule the test used (NFR-MOD-03): True passed, False failed; no test saved: empty."""
    down = meta.get('downturn_evaluation') or {}
    allowance = ((meta.get('test_settings') or {}).get('downturn_allowance') or 0)
    out = {}
    for key, v in (down.get('series') or {}).items():
        if not key.startswith('home'):
            continue  # only the three home value forecasts take the downturn test; the saved results also hold rent and stocks
        lstm, base = v.get('lstm'), v.get('statistical')
        out[key] = bool(v.get('coverage_passed') and isinstance(lstm, (int, float)) and isinstance(base, (int, float)) and lstm <= base * (1 + allowance / 100))
    if meta.get('admin_tested') and not down:
        out = {k: False for k in (meta.get('methods') or {}) if k.startswith('home')}  # no earlier downturn to test: missing evidence is not a pass
    return out


def two_scores(meta):
    """The two plain scores for a tested model: forecasts within the allowed error, and forecasts that beat the simple baseline (each out of 5)."""
    methods = [m for k, m in (meta.get('methods') or {}).items() if k in SERIES and isinstance(m, dict)]
    if not methods or not meta.get('admin_tested'):
        return ''
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    within = sum(1 for m in methods if num(m.get('lstm_error')) and num(m.get('error_limit')) and m['lstm_error'] <= max(m['error_limit'], m.get('error_allowance') or 0))
    beat = sum(1 for m in methods if num(m.get('lstm_error')) and num(m.get('baseline_error')) and m['lstm_error'] < m['baseline_error'])
    qualify = sum(1 for m in methods if m.get('method') == 'lstm')
    n = len(methods)
    down = downturn_results(meta)
    chip = lambda label, k, of=n: f'<span class="score-chip {"ok" if k == of else "warn" if k else "bad"}">{label}: <strong>{k} of {of}</strong></span>'
    about = ui.info('About these scores', '<p>Forecasts that qualify: the model is used for that forecast. It was within the allowed error and beat the simple baseline '
                    'on the held-out months, and for the three home value forecasts it also passed the housing downturn test.</p>'
                    '<p>The other scores count each test on its own, so a home value forecast can be within the allowed error and beat the baseline '
                    'but still not qualify because it failed the downturn test. A forecast that does not qualify uses the baseline when the baseline is accurate enough.</p>')
    turned = chip('Passed the downturn test', sum(down.values()), len(down)) if down else ''
    return f'<div class="score-chips">{chip("Forecasts that qualify", qualify)}{chip("Within the allowed error", within)}{chip("Beat the simple baseline", beat)}{turned}{about}</div>'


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


def preset_inputs(repo):
    """(months the model learns from, values fed in each month) for the size presets: the last 48 months are kept for checking and testing."""
    from marketmirror.data.prepared_market import published
    from marketmirror.data import indicators
    months = len((published(repo).get('verified') or {}).get('home') or {})
    return max(0, months - 48 - 12), 2 * (5 + len(indicators.chosen(repo)))


def exact_rows(recipe, preset):
    """A model's recipe as the Train form names it, in the form's order: the same labels and choice names, so the two can be compared line by line."""
    from marketmirror.forecasting.training_settings import FIELDS, ADVANCED, EXPERT, HAND_SET, RANGES
    from marketmirror.data import indicators
    values = dict(recipe['settings'], epochs=recipe['epochs'])

    def show(v):
        if isinstance(v, bool):
            return 'Yes' if v else 'No'
        if isinstance(v, float):
            return f'{v:.6g}'
        return f'{v:,}' if isinstance(v, int) else str(v)
    rows, used = [], {'epochs'}
    for name, label, *_ in training_fields():
        if name in values:
            shown = values.get('epochs', values[name]) if name == 'max_epochs' and not values[name] else values[name]  # older models saved 0, which meant the same as the fewest
            rows.append([ui.escape(label), ui.escape(show(shown))])
            used.add(name)
    rows.append(['Optimizer preset', ui.escape(preset)])
    for name, label, kind, *rest in ADVANCED:
        if name in values:
            value = rest[0].get(values[name], values[name]) if kind == 'choice' else values[name]
            rows.append([ui.escape(label), ui.escape(show(value))])
            used.add(name)
    for name, label, *_ in EXPERT:
        if name in values:
            rows.append([ui.escape(label), ui.escape(show(values[name]))])
            used.add(name)
    for kind, title in (('weight', 'Starting weights'), ('bias', 'Starting biases')):
        if kind == 'bias' and values.get('bias') is False:
            continue
        low, high = values.get(f'{kind}_min'), values.get(f'{kind}_max')
        hand = values.get(f'{kind}_mode') not in (None, 'random')
        rows.append([title, ui.escape(('Set by hand' if hand else 'Random') + (f' between {show(low)} and {show(high)}' if low is not None and high is not None else ''))])
    used |= set(HAND_SET) | {r[0] for r in RANGES}
    rows.append(['Extra inputs', ui.escape(', '.join(indicators.names(recipe['inputs'])) or 'none (the five market series only)')])
    rows += [[ui.escape(k.replace('_', ' ')), ui.escape(show(v))] for k, v in values.items() if k not in used]
    return rows



def training_fields():
    """The basic training settings as the forms show them; "Most epochs" is never below "Fewest epochs"."""
    from marketmirror.forecasting.training_settings import FIELDS, MIN_EPOCHS
    return tuple((n, 'Most epochs per round (at least the fewest)', MIN_EPOCHS, hi, st) if n == 'max_epochs' else (n, lab, lo, hi, st) for n, lab, lo, hi, st in FIELDS)


def most_shown(values):
    """A saved "Most epochs" of 0 or below the fewest is shown as the fewest, which is what training does with it."""
    try:
        values['max_epochs'] = max(int(values.get('max_epochs') or 0), int(values['epochs']))
    except (KeyError, TypeError, ValueError):
        pass
    return values


def most_fixed(data):
    """A training settings form with "Most epochs" left empty, 0 or below the fewest set to the fewest."""
    data = dict(data)
    try:
        fewest, most = int(data.get('epochs')), int(data.get('max_epochs') or 0)
        if most < fewest:
            data['max_epochs'] = str(fewest)
    except (TypeError, ValueError):
        pass
    return data


def fewest_checked(data):
    """Check a training settings form, with "Most epochs" never below the fewest."""
    from marketmirror.forecasting.training_settings import settings_from_form
    return settings_from_form(most_fixed(data))


def recipe_fields(repo, settings, epochs, inputs, exact=None, ident='clone'):
    """Every training setting of a model, filled in and editable, with its model inputs: the Clone window shows the whole recipe at once."""
    from marketmirror.forecasting.training_settings import FIELDS, ADVANCED, EXPERT, SAVED, form_value
    from marketmirror.data import indicators
    values = most_shown({'epochs': epochs, **{k: form_value(settings, k) for k in SAVED}})
    out = '<div class="fields two">' + ''.join(ui.field(label, ui.number(name, lo, hi, values[name], step)) for name, label, lo, hi, step in training_fields())
    for name, label, kind, *rest in ADVANCED:
        if kind in ('choice', 'yesno'):
            pairs = rest[0].items() if kind == 'choice' else (('true', 'Yes'), ('false', 'No'))
            out += ui.field(label, f'<select name="{name}">' + ''.join(f'<option value="{k}"{" selected" if str(values[name]) == k else ""}>{ui.escape(v)}</option>' for k, v in pairs) + '</select>')
        else:
            out += ui.field(label, ui.number(name, kind, rest[0], values[name], rest[1]))
    out += ''.join(ui.field(label, ui.number(name, lo, hi, values[name], step)) for name, label, lo, hi, step in EXPERT) + '</div>'
    out += start_values.editor(settings, 5 + len(inputs), ident, exact)
    have = indicators.choices(repo)
    picks = ''.join(f'<li>{ui.check("input_" + k, indicators.names([k])[0], k in inputs)}</li>' for k in list(indicators.MARKET_EXTRAS) + list(indicators.ACTIVE_KEYS) if k in have)
    gone = [k for k in inputs if k not in have]
    return (out + '<h3>Model inputs</h3><p class="note">The five market series are always used.'
            + (f' Not available now, so left out: {ui.escape(", ".join(indicators.names(gone)))}.' if gone else '') + '</p>'
            + (f'<ul class="input-list">{picks}</ul>' if picks else '<p>No extra inputs have data yet.</p>'))


def settings_form(repo, t, parts=False):
    """Training settings form: the basics, with every other setting under an expandable Advanced settings section."""
    from marketmirror.forecasting.training_settings import load_saved, FIELDS, EPOCHS, admin_defaults, ADVANCED, SAVED, form_value, OPTIMIZER_PRESETS, EXPERT, preset_of
    settings, epochs = load_saved(repo)
    values = most_shown({'epochs': epochs, **{k: form_value(settings, k) for k in SAVED}})
    defaults = most_shown({'epochs': EPOCHS, **{k: form_value(admin_defaults(), k) for k in SAVED}})
    controls = '<div class="fields four">' + ''.join(ui.field(label, ui.number(name, lo, hi, values[name], step)) for name, label, lo, hi, step in training_fields()) + '</div>'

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
    inputs_html, inputs_chosen = inputs_fieldset(repo)
    changed = sum(values[name] != defaults[name] for name, *_ in ADVANCED) + sum(values[name] != defaults[name] for name, *_ in EXPERT)
    changed += bool(inputs_chosen)
    controls += (f'<details class="review advanced"><summary>Advanced settings{f" ({changed} changed)" if changed else ""}</summary>'
                 '<p class="note">Weight update method, layer activation, smart alpha, an optimizer preset and the ranges for the random starting weights and biases. '
                 'Each weight and bias starts at its own random value within its range. The defaults suit most data. <a href="/admin/learn#settings">What each setting means</a></p>'
                 f'<div class="fields three">{fields}</div>' + start_values.editor(settings, 5 + len(inputs_chosen), 'train') +
                 f'<details class="review expert"><summary>Expert settings</summary><p class="note">Each optimizer constant on its own. Used when the preset is Custom.</p><div class="fields four">{expert}</div></details>'
                 f'{inputs_html}</details>')
    from marketmirror.forecasting.training_settings import size_presets
    presets = size_presets(*preset_inputs(repo))
    preset = ('<form method="post" action="/admin/models/settings/preset" class="preset-row">' + ui.hidden(token=t)
              + '<label>Start from a preset <select name="preset">' + ''.join(f'<option value="{k}">{ui.escape(label)}</option>' for k, (label, _, _) in presets.items())
              + '</select></label><button class="btn btn-secondary">Use this preset</button>'
              + '<details class="preset-why"><summary>About presets</summary><ul class="preset-notes">'
              + ''.join(f'<li><strong>{ui.escape(label)}:</strong> {ui.escape(why)}</li>' for label, why, _ in presets.values()) + '</ul></details></form>')
    from marketmirror.operations import automation as _auto
    auto_test = (_auto.load(repo, 'training_flow') or {}).get('auto_test', True)
    after = ui.field('After a scheduled retraining', '<select name="auto_test">'
                     f'<option value="true"{" selected" if auto_test else ""}>Test the new model right away</option>'
                     f'<option value="false"{"" if auto_test else " selected"}>Wait; I will test it on Test</option></select>')
    # Step 1 only saves; every training starts in step 2, Train new model (team review).
    go = '<div class="settings-actions"><button class="btn btn-primary" name="then" value="save">Save settings</button></div>'
    form = (preset + f'<form method="post" action="/admin/models/settings">{ui.hidden(token=t)}{controls}'
            f'<div class="fields three">{after}</div>{go}</form>')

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
            cells += (f'<td>{ui.number(name, .5, 100, ui.exact(getattr(current, name)), "any")}'
                      f'<small class="hint">Default: {tests_config.REPORT_LIMITS[g][h]:g}{"" if not looser else " (yours is looser)"}</small></td>')
        body += f'<tr><th scope="row">{tests_config.GROUP_NAMES[g]} ({"points" if g == "stock" else "%"})</th>{cells}</tr>'
    grid = (f'<table class="limits-grid"><caption>Largest average error allowed at each horizon. A forecast is used only when it meets the standard limit, '
            f'even if your setting is looser.</caption><thead><tr><th scope="col">Series</th>{head}</tr></thead><tbody>{body}</tbody></table>')
    others = ''.join(ui.field(label, ui.number(name, low, high, ui.exact(getattr(current, name)), step) + f'<small class="hint">{ui.escape(hint)}</small>')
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
    choices = tests_config.presets()
    preset = ui.form('models/test-settings/preset', t, 'Use this preset', ui.field('Start from a preset', '<select name="preset">' + ''.join(
                     f'<option value="{k}">{ui.escape(label)}</option>' for k, (label, _, _) in choices.items()) + '</select>')
                     + '<ul class="preset-notes">' + ''.join(f'<li><strong>{ui.escape(label)}:</strong> {ui.escape(why)}</li>' for label, why, _ in choices.values()) + '</ul>', 'secondary')
    form = (preset + '<details class="review"><summary>Custom rules</summary>'
            + ui.form('models/test-settings', t, 'Save test settings', grid + f'<div class="fields three">{others}</div>', 'secondary') + '</details>')
    return f'<p>Now using: {tag}</p>' + form, current


def register(router, ctx):
    def manage_buttons(m, t, locked, detail=False):
        """Restore (an earlier approved version) and Delete; on a model's own page also Use or Test, like its row in Saved models. Every model is trained from the start."""
        version, state = m['id'], m['state']
        ident = ui.hidden(version=version)
        out = []
        if detail and section_of(m) == 'usable' and state == 'candidate':
            out.append(ui.form('models/transition', t, 'Use this model', ident + ui.hidden(action='approve'), 'primary',
                               confirm=('Use this model?', f'{full_name(m)} becomes the model in use for every forecast on the public site.', 'Use this model', False),
                               disabled_reason=locked or ('This model is being tested.' if ctx.using(version) else None)))
        if detail and section_of(m) == 'untested':
            out.append(ui.form('models/test', t, 'Test', ident, 'secondary', land='test-model',
                               disabled_reason=ctx.model_lock_reason() or ('This model is being tested now.' if ctx.using(version) else None)))
        if state == 'retired':
            out.append(ui.form('models/transition', t, 'Restore model', ident + ui.hidden(action='rollback'), 'secondary',
                               confirm=('Restore this model?', f'{full_name(m)} replaces the approved model for all forecasts, and the data is republished.', 'Restore model', False),
                               disabled_reason=locked))
        if state != 'approved':
            # Any model not in use can be deleted, tested or not, even while another job runs; only the model the running job is using is locked.
            busy_with_it = ctx.using(version)
            out.append(ui.form('models/delete', t, 'Delete', ident, 'danger',
                               confirm=('Delete this model?', f'The files of {full_name(m)} are deleted and it leaves the model lists. Its past forecasts and their accuracy history are kept. This cannot be undone.', 'Delete', True),
                               disabled_reason='The running job is using this model.' if busy_with_it else None))
        return out

    def files_card(repo, t, locked):
        """Sizes, export, import, bulk delete, files with no model record, and the automatic cleanup."""
        from marketmirror.forecasting import model_files as mf
        stock = mf.inventory(repo)
        token = f'<input type="hidden" name="token" value="{ui.escape(t)}">'
        rows = []
        for m in stock['models']:
            pick = (f'<input type="checkbox" name="pick_{ui.escape(m["id"])}" value="1" data-pick="files"{" disabled" if m["protected"] else ""} aria-label="Select model {ui.escape(m["id"][:8])}">')
            rows.append([pick, f'<a href="/admin/models/{ui.escape(m["id"])}">{ui.escape(m.get("name") or m["id"][:8])}</a>', ui.status_tag(*STATES.get(m['state'], (m['state'], 'neutral'))),
                         ui.escape(mf.readable(m['bytes'])) if not m['missing'] else ui.status_tag('Files missing', 'bad'),
                         ui.status_tag('Kept: in use or previous', 'ok') if m['protected'] else '—'])
        bulk = (f'<form method="post" action="/admin/models/files/export">{token}'
                + (ui.table(['Select', 'Model', 'Status', 'Size on disk', 'Protected'], rows, 'Model files') if rows else '<p>No models yet.</p>')
                + f'<p><strong>Total model storage: {ui.escape(mf.readable(stock["total"]))}</strong></p>'
                + ui.check('confirm_delete', 'I understand deleting removes the selected models and their files (past forecasts and their accuracy history are kept), and cannot be undone', False)
                + ui.pick_tools('files')
                + '<div class="actions"><button class="btn btn-secondary">Export selected (.zip)</button>'
                + '<button class="btn btn-danger" formaction="/admin/models/files/delete">Delete selected</button></div></form>')
        orphans = ''
        if stock['orphans']:
            orows = [[f'<input type="checkbox" name="orphan_{i}" value="{ui.escape(o["name"])}" data-pick="orphans" aria-label="Select {ui.escape(o["name"])}">', ui.escape(o['name']), ui.escape(mf.readable(o['bytes']))]
                     for i, o in enumerate(stock['orphans'])]
            orphans = (f'<h3>Files with no model record</h3><p class="hint">These folders are left from deleted or failed models. No page or forecast uses them.</p>'
                       f'<form method="post" action="/admin/models/files/orphans">{token}' + ui.table(['Select', 'Folder', 'Size'], orows, 'Files with no model record')
                       + ui.pick_tools('orphans') + '<div class="actions"><button class="btn btn-danger">Delete selected folders</button></div></form>')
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
        return ui.card('Model files', bulk + orphans + importer + cleanup, 'files',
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
        if not versions:
            raise HTTPException(422, 'Select at least one model to delete.')
        if not data.get('confirm_delete'):
            raise HTTPException(422, 'Tick the box to confirm that deleting cannot be undone.')
        if any(ctx.using(v) for v in versions):
            raise HTTPException(409, 'The running job is using one of these models. Wait for it to finish.')
        try:
            mf.delete_many(request.app.state.repo, versions)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('admin', f'Deleted {len(versions)} model(s): ' + ', '.join(v[:8] for v in versions))
        back = data.get('back', '')
        return ctx.back('/admin/model-library' + (f'#section-{back}' if back in ('untested', 'failed', 'rejected') else '#history' if back == 'usable' else '#files'))

    @router.post('/admin/models/records/remove')
    async def records_remove(request: Request):
        _, data = await ctx.protected(request)
        versions = picked(data)
        if not versions:
            raise HTTPException(422, 'Select at least one record to remove.')
        try:
            request.app.state.repo.remove_deleted(versions)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('admin', f'Removed {len(versions)} deleted model record(s): ' + ', '.join(v[:8] for v in versions))
        return ctx.back('/admin/model-library#section-deleted')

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

    def test_problem(m):
        """Why the last test of this model stopped early, if it did after its last saved result (TestingSummary.txt keeps the error)."""
        import json as _json
        from marketmirror.forecasting.five_series import model_path
        from marketmirror.core.config import ROOT
        try:
            text = (model_path(ROOT, m['artifact']).parent / 'TestingSummary.txt').read_text(encoding='utf8')
            report = _json.loads(text.split('\n', 1)[1])
        except (OSError, ValueError, IndexError, KeyError, TypeError):
            return None
        if not report.get('error'):
            return None
        tested = m['metadata_json'].get('tested_at') or ''
        return report['error'] if str(report.get('tested_at', '')) > tested else None

    def result_words(m):
        """A model's test result in plain words, and the color of its tag."""
        meta = m['metadata_json']
        if ctx.using(m['id']):
            return 'Testing now…', 'warn'
        if test_problem(m):
            return 'Last test stopped with a problem', 'bad'
        if meta.get('protocol') != 'five-v1':
            return 'Old format: train a new model', 'bad'
        if not meta.get('admin_tested'):
            return 'Not tested yet', 'warn'
        return ('Tested: can be approved', 'ok') if meta.get('eligible') else ('Tested: cannot be approved', 'bad')

    def score_line(meta):
        methods = meta.get('methods') or {}
        lstm = sum(isinstance(v, dict) and v.get('method') == 'lstm' for v in methods.values())
        base = sum(isinstance(v, dict) and v.get('method') == 'statistical' for v in methods.values())
        return f'The model beat the simple baseline for {lstm} of 5 forecasts; the baseline is used for {base}.' if methods else ''

    def model_pages(request, part):
        """Models in three tabs: Train (settings, then train and watch), Test (rules, the candidates, watch a test) and Saved models."""
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        models = [dict(m, _repo=repo) for m in sorted(repo.models(), key=lambda m: m['metadata_json'].get('trained_at', ''), reverse=True)]
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        from marketmirror.admin.pages.training import training_dashboard, testing_dashboard
        if part == 'training':
            form = settings_form(repo, t)
            files = ('<details class="review"><summary>Settings file</summary><div class="settings-file">'
                     '<a class="btn btn-secondary" href="/admin/models/settings.json" download>Download</a>'
                     f'<form method="post" action="/admin/models/settings/import" enctype="multipart/form-data" class="inline-upload"><input type="hidden" name="token" value="{ui.escape(t)}">'
                     '<label>Settings file <input type="file" name="file" accept=".json,application/json" required></label>'
                     '<button class="btn btn-secondary">Load settings</button></form></div></details>')
            body = ui.heading('Train', 'Step 1: choose the settings. Step 2: press Train new model and watch it learn. The new model then appears on Test. '
                              '<a href="/admin/learn#training">How training works</a>')
            body += ui.card('1. Settings', form + files, 'train', note='The defaults work well. Training only uses verified data. '
                            'How missing months are filled is set in <a href="/admin/sources">Data updates, Sources and rules</a>.')
            body += ui.card('2. Train new model and watch', training_dashboard(ctx, request, row, start_panel(repo, models, t, request.query_params.get('clone', ''))), 'train-model')
            body += ('<p class="page-foot-link"><a class="btn btn-secondary" href="/admin/models/finder">Settings finder results</a> '
                     + ui.info('Settings finder results', '<p>What the settings finder on the server has tested, the best settings so far, and every run. '
                               'Any run\'s settings can be loaded into this form.</p>') + '</p>')
            return ctx.page('Train', body, row, active='models')
        if part == 'testing':
            test_form, rules = test_settings_form(repo, t)
            candidates = [m for m in models if m['state'] == 'candidate']
            rows = []
            for m in candidates:
                meta = m['metadata_json']
                words, kind = result_words(m)
                ident = ui.hidden(version=m['id'])
                job_reason = ctx.model_lock_reason() or ('This model is being tested now.' if ctx.using(m['id']) else None)
                ready = bool(meta.get('eligible') and meta.get('admin_tested'))
                scores = (ui.dialog('See the scores', 'Scores for model ' + str(m['id'])[:8], f'<p>{ui.escape(score_line(meta))}</p>{accuracy(meta)}')
                          if meta.get('admin_tested') and meta.get('protocol') == 'five-v1' else '')
                buttons = ui.actions(
                    ui.form('models/test', t, 'Test again' if meta.get('admin_tested') else 'Test', ident, 'secondary', disabled_reason=job_reason, land='test-model'),
                    ui.form('models/transition', t, 'Approve', ident + ui.hidden(action='approve'), 'primary',
                            confirm=('Approve this model?', f'{full_name(m)} will make the forecasts visitors see. The current model is kept so you can switch back.', 'Approve', False),
                            disabled_reason=None if ready else 'A model can be approved after it passes its test.'),
                    ui.form('models/transition', t, 'Reject', ident + ui.hidden(action='reject'), 'danger',
                            confirm=('Reject this model?', f'{full_name(m)} will not be used.', 'Reject', True)))
                when = f'<br><small>Tested {ui.when(meta["tested_at"])}</small>' if meta.get('tested_at') and not ctx.using(m['id']) else ''
                problem = test_problem(m)
                why = (f'<br><small>{ui.escape(problem)}. The scores below are from the test before.</small>' if problem
                       else f'<br><small>{ui.escape(meta.get("reason", ""))}</small>' if meta.get('admin_tested') and not meta.get('eligible') and meta.get('reason') else '')
                rows.append([f'<a href="/admin/models/{ui.escape(m["id"])}">{ui.escape(name_of(m))}</a>', ui.when(meta.get('trained_at')),
                             ui.status_tag(words, kind) + two_scores(meta) + when + why + scores, buttons])
            body = ui.heading('Test', 'Every new model is checked on months it never saw. Approve one that passes to use it for the forecasts. '
                              '<a href="/admin/learn#accuracy">How testing works</a>')
            # Three tabs, so only one part of testing shows at a time: the models to test, the live test, and the rules.
            rules = ui.card('Test rules', f'<p class="note">A forecast uses the model only when it is more accurate than the simple baseline and within the allowed error. '
                            f'Otherwise the baseline is used if it is accurate enough, or there is no forecast.</p>{test_form}', 'rules')
            new = ui.card('New models', ui.table(['Model', 'Trained', 'Result', 'Actions'], rows, 'New models') if rows
                          else '<p>No new models. Train one on <a href="/admin/models">Train</a>.</p>', 'candidates',
                          note='Testing the same model again gives the same scores: its weights and data are frozen, and the test checks they still match. Train a new model to get new scores. Models that pass also show on Saved models.')
            watch = ui.card('Watch a test', testing_dashboard(ctx, request, row), 'test-model')
            body += ui.tabs('testTabs', [('test-new', f'New models ({len(rows)})', new), ('test-watch', 'Watch a test', watch), ('test-rules', 'Test rules', rules)], 'Testing')
            return ctx.page('Test', body, row, active='testing')
        groups = {key: [m for m in models if section_of(m) == key] for key, _ in SECTIONS}
        in_use = ''
        for m in groups['approved']:
            meta = m['metadata_json']
            in_use += (f'<p><strong><a href="/admin/models/{ui.escape(m["id"])}">{ui.escape(full_name(m))}</a></strong> {ui.status_tag("In use", "ok")}'
                       f'{(" " + ui.status_tag("Testing now…", "warn")) if ctx.using(m["id"]) else ""}<br>'
                       f'Trained {ui.when(meta.get("trained_at"))}.</p>' + two_scores(meta))

        def use_button(m):
            ident = ui.hidden(version=m['id'])
            action = 'approve' if m['state'] == 'candidate' else 'rollback'
            return ui.form('models/transition', t, 'Use this model', ident + ui.hidden(action=action), 'primary',
                           confirm=('Use this model?', f'{full_name(m)} becomes the model in use for every forecast on the public site.', 'Use this model', False),
                           disabled_reason=locked or ('This model is being tested.' if ctx.using(m['id']) else None))

        def test_button(m):
            return ui.form('models/test', t, 'Test', ui.hidden(version=m['id']), 'secondary', land='test-model',
                           disabled_reason=ctx.model_lock_reason() or ('This model is being tested now.' if ctx.using(m['id']) else None))

        def kind(m):
            if ctx.using(m['id']):
                return ui.status_tag('Testing now…', 'warn')
            return {'usable': ui.status_tag('Tested', 'ok') if m['state'] == 'candidate' else ui.status_tag('Used before', 'neutral'),
                    'untested': ui.status_tag('Not tested yet', 'warn'), 'rejected': ui.status_tag('Rejected', 'bad'),
                    'failed': ui.status_tag('Did not pass', 'bad') if m['metadata_json'].get('protocol') == 'five-v1' else ui.status_tag('Old format', 'bad')}[section_of(m)]

        def qualify(meta):
            methods = [v for v in (meta.get('methods') or {}).values() if isinstance(v, dict)]
            if not methods:
                return ''
            k = sum(1 for v in methods if v.get('method') == 'lstm')
            return f'<span class="score-chip {"ok" if k == len(methods) else "warn" if k else "bad"}">Forecasts that qualify: <strong>{k} of {len(methods)}</strong></span>'

        def name_cell(m):
            # The name, with the full scores one click away so each row stays one line (team review: expandable rows).
            scores = two_scores(m['metadata_json'])
            return (f'<a href="/admin/models/{ui.escape(m["id"])}">{ui.escape(name_of(m))}</a>'
                    + (f'<details class="row-more"><summary>All scores</summary>{scores}</details>' if scores else ''))

        def lined_up(*buttons):
            return '<div class="model-actions">' + ''.join(buttons) + '</div>'
        first = {'usable': use_button, 'untested': test_button}

        from marketmirror.forecasting import model_files as mf
        keep = mf.protected(models)

        def pick_cell(m, key):
            blocked = m['id'] in keep or ctx.using(m['id'])
            why = ' title="In use, the previous approved model, or used by a running job: it cannot be deleted"' if blocked else ''
            return (f'<input type="checkbox" name="pick_{ui.escape(m["id"])}" value="1" form="del-{key}" data-pick="{key}"{" disabled" if blocked else ""}{why} '
                    f'aria-label="Select {ui.escape(name_of(m))}">')

        def delete_form(key):
            return (f'<form id="del-{key}" method="post" action="/admin/models/files/delete" data-confirm-title="Delete the selected models?" '
                    f'data-confirm-template="{{n}} model(s) and their files are deleted. Their past forecasts and accuracy history are kept. This cannot be undone." '
                    f'data-confirm="The selected models and their files are deleted. This cannot be undone." data-confirm-action="Delete" data-danger>'
                    f'<input type="hidden" name="token" value="{ui.escape(t)}">{ui.hidden(confirm_delete=1, back=key)}</form>' + ui.pick_tools(key, f'del-{key}'))

        def rows_of(key):
            return [[pick_cell(m, key), name_cell(m), kind(m) + ('' if section_of(m) == 'untested' else qualify(m['metadata_json'])), ui.when(m['metadata_json'].get('trained_at')),
                     lined_up(first[key](m) if key in first else '<span class="model-actions-gap" aria-hidden="true"></span>',
                              *[b for b in manage_buttons(m, t, locked) if 'Restore model' not in b])] for m in groups[key]]
        notes = {'untested': 'Trained but not tested yet. Test one to see its scores; it then moves to Can be used or Did not pass.',
                 'failed': 'Tested, but it cannot be used: see its scores for why. Its settings can still be cloned.',
                 'rejected': 'Rejected on the Test tab. It is never used; its settings can still be cloned.'}
        total = sum(len(v) for v in groups.values())
        body = ui.heading('Saved models', f'Every model ({total}), grouped by what it can do now.')
        body += ui.card('In use now', in_use or '<p>No model is in use yet. Train one, test it, then select Use this model.</p>', 'approved')
        body += ui.card(f'Can be used ({len(groups["usable"])})', delete_form('usable') + ui.table(['Select', 'Model', 'Result', 'Trained', 'Actions'], rows_of('usable'), 'Can be used') if groups['usable']
                        else '<p>None yet. Models show here once they pass their test.</p>', 'history',
                        note='Use this model puts it in use for every forecast. You can switch back at any time.')
        for key, label in SECTIONS[2:]:
            if groups[key]:
                body += (f'<details class="review model-section" id="section-{key}"><summary>{label} ({len(groups[key])})</summary><p class="note">{notes[key]}</p>'
                         + delete_form(key) + ui.table(['Select', 'Model', 'Result', 'Trained', 'Actions'], rows_of(key), label) + '</details>')
        from marketmirror.operations import record_view
        from marketmirror.admin.pages.recovery import models_table
        from marketmirror.core.config import ROOT
        gone = [m for m in record_view.models_on_record(record_view.from_database(repo), files_root=ROOT) if m['state'] == 'deleted']
        if gone:
            body += (f'<details class="review model-section" id="section-deleted"><summary>Deleted, kept on record ({len(gone)})</summary>'
                     '<p class="note">Their files were deleted, so they cannot be used again, but their record, size settings and test errors are kept. '
                     'An exported copy can bring one back: Model files, Import.</p>'
                     + f'<form id="del-records" method="post" action="/admin/models/records/remove" data-confirm-title="Remove these records?" '
                       f'data-confirm-template="{{n}} deleted model record(s) are removed for good, with their saved forecasts and test history. This cannot be undone." '
                       f'data-confirm="The selected records are removed for good. This cannot be undone." data-confirm-action="Remove" data-danger>'
                       f'<input type="hidden" name="token" value="{ui.escape(t)}"></form>' + ui.pick_tools('records', 'del-records', 'Remove from record')
                     + models_table(gone, 'Deleted models kept on record', pick=('del-records', 'records')) + '</details>')
        body += '<details class="review files-box"><summary>Model files</summary><p class="note">Export, import and clean up model files.</p>' + files_card(repo, t, locked) + '</details>'
        return ctx.page('Saved models', body, row, active='library')

    def start_training(request, settings_file=None):
        from marketmirror.operations.pipeline import held_message
        waiting = held_message(request.app.state.repo)
        if waiting:
            raise HTTPException(409, waiting)
        args = ['train'] + ([f'settings={settings_file}'] if settings_file else [])
        ctx.start_job('Model training (new candidate' + (', settings not saved)' if settings_file else ')'), args, stoppable=True, repo=request.app.state.repo)

    @router.post('/admin/models/settings')
    async def save_settings(request: Request):
        """Save, Save and train, or Train with these settings without saving them."""
        _, data = await ctx.protected(request)
        then = data.get('then', 'save')
        data = most_fixed(data)
        from marketmirror.forecasting.training_settings import save_from_form, settings_from_form, load_saved
        from marketmirror.forecasting.five_series import initial_values
        from marketmirror.data import indicators
        try:
            # The values the Training form showed: the saved settings' start with seed 1, as start_values.editor draws them.
            features = 5 + sum(1 for k, v in data.items() if k.startswith('input_') and v)
            start_values.expand(data, lambda: initial_values(5 + len(inputs_fieldset(request.app.state.repo)[1]), load_saved(request.app.state.repo)[0], 1),
                                lambda: initial_values(features, random_start(data), 1))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if then == 'train_once':
            import json, secrets as _secrets
            from dataclasses import asdict
            try:
                settings, epochs = fewest_checked(data)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            folder = ctx.root / 'runtime' / 'jobs'
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f'settings-{_secrets.token_hex(8)}.json'
            path.write_text(json.dumps({'epochs': epochs, 'settings': asdict(settings)}), encoding='utf-8')
            start_training(request, str(path))
            return ctx.back('/admin/models')
        try:
            start_values.check(fewest_checked(data)[0], 5 + sum(1 for k, v in data.items() if k.startswith('input_') and v))
            save_from_form(request.app.state.repo, data)
            before = indicators.chosen(request.app.state.repo)
            after = indicators.save_chosen(request.app.state.repo, [k[6:] for k, v in data.items() if k.startswith('input_') and v])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if 'auto_test' in data:
            from marketmirror.operations import automation
            automation.save(request.app.state.repo, 'training_flow', {'auto_test': str(data['auto_test']).lower() in ('1', 'true', 'on', 'yes')})
        request.app.state.repo.event('settings', 'Training settings saved' + ('' if before == after else '; model inputs changed to ' + (', '.join(after) or 'the five market series only') + ' (train a new model to use them)'))
        if then == 'save_train':
            start_training(request)
        return ctx.back('/admin/models')

    @router.post('/admin/models/settings/preset')
    async def use_preset(request: Request):
        """Fill the size settings from a preset (Default included) and save them; the other settings stay as they are."""
        _, data = await ctx.protected(request)
        from marketmirror.forecasting.training_settings import load_saved, settings_from_form, size_presets, form_value, SAVED, KEY
        presets = size_presets(*preset_inputs(request.app.state.repo))
        if data.get('preset') not in presets:
            raise HTTPException(422, 'Choose one of the presets.')
        settings, epochs = load_saved(request.app.state.repo)
        values = {'epochs': epochs, **{k: form_value(settings, k) for k in SAVED}}
        values.update(presets[data['preset']][2])
        try:
            checked, fewest = fewest_checked({k: str(v) for k, v in values.items()})
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        from marketmirror.operations import automation
        automation.save(request.app.state.repo, KEY, {'epochs': fewest, **{k: form_value(checked, k) for k in SAVED}})
        request.app.state.repo.event('settings', f'Training settings set from the preset: {presets[data["preset"]][0]}')
        return ctx.back('/admin/models')

    def one_off(settings, epochs, **extra):
        """A settings file for one training job only; the saved Training form is not changed."""
        import json, secrets as _secrets
        from dataclasses import asdict
        folder = ctx.root / 'runtime' / 'jobs'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'settings-{_secrets.token_hex(8)}.json'
        path.write_text(json.dumps({'epochs': epochs, 'settings': asdict(settings), **extra}), encoding='utf-8')
        return str(path)

    @router.post('/admin/models/start')
    async def start_from(request: Request):
        """Train new model: current, default or random settings start here; a clone choice without the script opens its window."""
        _, data = await ctx.protected(request)
        from marketmirror.forecasting.training_settings import load_saved, admin_defaults, EPOCHS
        from marketmirror.operations.pipeline import held_message
        from marketmirror.data import indicators
        repo = request.app.state.repo
        choice = str(data.get('from', 'current'))
        if choice.startswith('clone:'):
            return RedirectResponse(f'/admin/models?clone={choice[6:][:32]}#train-model', 303)
        if choice == 'random':
            return await random_runs(request, data)
        waiting = held_message(repo)
        if waiting:
            raise HTTPException(409, waiting)
        test_too = data.get('then') != 'train'
        if choice == 'default':
            settings, epochs, inputs, name = admin_defaults(), EPOCHS, [], 'default settings'
        elif data.get('from_form') == '1':
            # What is in the Settings form now, saved or not.
            from marketmirror.forecasting.training_settings import settings_from_form
            try:
                settings, epochs = fewest_checked(data)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            have = indicators.choices(repo)
            inputs, name = [k for k in list(indicators.MARKET_EXTRAS) + list(indicators.ACTIVE_KEYS) if data.get('input_' + k) and k in have], 'settings on this page'
            try:
                start_values.check(settings, 5 + len(inputs))
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        else:
            (settings, epochs), inputs, name = load_saved(repo), list(indicators.chosen(repo)), 'current settings'
        path = one_off(settings, epochs, inputs=inputs, auto_test=test_too, label=f'Training with the {name}')
        ctx.start_job(f'Model training ({name})', ['train', f'settings={path}'], stoppable=True, repo=repo)
        return RedirectResponse('/admin/models#train-model', 303)  # training runs first, so its charts are shown; the test follows on the Test page

    @router.post('/admin/models/random-runs')
    async def random_runs(request: Request, data=None):
        """Random models: train (and test) a number of models, each with its own random settings and inputs, queued by job slots and memory."""
        if data is None:
            _, data = await ctx.protected(request)
        import random as _random
        from marketmirror.forecasting.training_settings import random_settings, settings_from_form, coin_inputs
        from marketmirror.data import indicators
        from marketmirror.operations.pipeline import held_message
        repo = request.app.state.repo
        try:
            count = int(data.get('count', ''))
        except ValueError:
            raise HTTPException(422, 'Enter how many models, 1 to 20.') from None
        if not 1 <= count <= 20:
            raise HTTPException(422, 'Enter how many models, 1 to 20.')
        waiting = held_message(repo)
        if waiting:
            raise HTTPException(409, waiting)
        have = [k for k in list(indicators.MARKET_EXTRAS) + list(indicators.ACTIVE_KEYS) if k in indicators.choices(repo)]
        months, _ = preset_inputs(repo)
        test_too = data.get('then', 'train_test') != 'train'
        queued, seeds = 0, []
        for n in range(1, count + 1):
            # Each random model has its own seed: it decides every random setting, each coin flip and the training itself, so the seed remakes the model.
            seed = _random.SystemRandom().randrange(1, 2**31 - 1)
            rng = _random.Random(seed)
            inputs = coin_inputs(have, rng)
            try:
                settings, epochs = fewest_checked(random_settings(months, 2 * (5 + len(inputs)), rng))
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            path = one_off(settings, epochs, inputs=inputs, auto_test=test_too, seed=seed, **{'from': f'random seed {seed}'},
                           label=f'Random model {n} of {count} (seed {seed}): training with random settings')
            ctx.start_job(f'Model training (random {n} of {count}, seed {seed})', ['train', f'settings={path}'], stoppable=True, repo=repo)
            queued += 1
            seeds.append(str(seed))
        repo.event('admin', f'{queued} random model{"s" if queued != 1 else ""} queued' + (', each tested after training' if test_too else ', training only')
                   + f'; seeds {", ".join(seeds)}')
        return RedirectResponse('/admin/models#train-model', 303)  # training runs first, so its charts are shown; the test follows on the Test page

    @router.post('/admin/models/settings/random')
    async def random_training_settings(request: Request):
        """Beta: every training setting and the model inputs picked at random inside their allowed ranges (inputs only from those with
        downloaded data), kept to a network this server can train."""
        _, _ = await ctx.protected(request)
        import random as _random
        from marketmirror.forecasting.training_settings import random_settings, settings_from_form, form_value, SAVED, KEY, coin_inputs
        from marketmirror.data import indicators
        repo = request.app.state.repo
        seed = _random.SystemRandom().randrange(1, 2**31 - 1)
        rng = _random.Random(seed)  # the seed decides every value here and the next training, so the same seed fills the same form
        have = [k for k in list(indicators.MARKET_EXTRAS) + list(indicators.ACTIVE_KEYS) if k in indicators.choices(repo)]
        inputs = coin_inputs(have, rng)
        months, _ = preset_inputs(repo)
        try:
            checked, fewest = fewest_checked(random_settings(months, 2 * (5 + len(inputs)), rng))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        from marketmirror.operations import automation
        automation.save(repo, KEY, {'epochs': fewest, **{k: form_value(checked, k) for k in SAVED}})
        indicators.save_chosen(repo, inputs)
        automation.save(repo, 'next_training_seed', {'seed': seed, 'from': f'random seed {seed}'})
        repo.event('settings', f'Training settings and model inputs filled at random (Beta, seed {seed}); inputs: ' + (', '.join(indicators.names(inputs)) or 'the five market series only'))
        return ctx.back('/admin/models#train')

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

    @router.post('/admin/models/test-settings/preset')
    async def use_test_preset(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.forecasting import test_settings as tests_config
        try:
            tests_config.save_preset(request.app.state.repo, data.get('preset', ''))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Test rules set from the preset: ' + tests_config.presets()[data['preset']][0])
        return ctx.back('/admin/testing')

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
        from marketmirror.admin.context import CAME_FROM
        return ctx.back('/admin/model-library', stay=version not in CAME_FROM.get())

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

    def start_panel(repo, models, t, open_clone=''):
        """The one place training starts: which settings (current, default, a clone of a saved model, or random), then Train and test or Train."""
        from marketmirror.forecasting.training_settings import RANDOM_POLICY
        from marketmirror.operations.pipeline import held_message
        locked = held_message(repo) or ctx.model_lock_reason()
        clones = []
        for m in models:
            recipe = recipe_of(m['metadata_json']) if m['state'] != 'deleted' else None
            if recipe:
                clones.append((m, recipe))
        chosen = [(m, recipe) for m, recipe in clones if m['id'] == open_clone]
        # Only the window being opened is built: each one carries every starting weight, so building all of them made this page megabytes long.
        dialogs = ''.join(clone_dialog(dict(m, _repo=repo), recipe, t, opened=True) for m, recipe in chosen)
        if locked:
            go = ('<button class="btn btn-primary" name="then" value="train_test" disabled>Train and test</button>'
                  f'<button class="btn btn-secondary" name="then" value="train" disabled>Train</button><p class="why">{ui.escape(locked)}</p>')
        else:
            go = '<button class="btn btn-primary" name="then" value="train_test">Train and test</button><button class="btn btn-secondary" name="then" value="train">Train</button>'
        # Train uses whatever is in the Settings form above, saved or not (admin.mjs sends its fields along).
        go = go.replace('<button ', '<button title="Uses the settings above as they are now" ', 2)
        form = (f'<form method="post" action="/admin/models/start" class="start-train">{ui.hidden(token=t, **{"from": "current"})}'
                f'<div class="settings-actions">{go}</div></form>')
        clone = ''
        if clones:
            def option(m):
                return (f'<option value="clone:{ui.escape(m["id"])}" data-popover="clone-{ui.escape(m["id"][:12])}" data-href="/admin/models?clone={ui.escape(m["id"])}#train-model">'
                        f'{ui.escape(full_name(m))}</option>')
            # The same groups, in the same order and with the same names, as Saved models.
            options = '<option value="">Clone…</option>' + ''.join(
                f'<optgroup label="{label} ({len(group)})">' + ''.join(option(m) for m in group) + '</optgroup>'
                for key, label in SECTIONS if (group := [m for m, _ in clones if section_of(m) == key]))
            clone = (f'<form method="post" action="/admin/models/start" class="clone-pick">{ui.hidden(token=t)}'
                     f'<select name="from" data-open-choice aria-label="Clone a saved model">{options}</select>'
                     '<noscript><button class="btn btn-secondary">Open</button></noscript></form>')
        runs = ('<div class="fields two">' + ui.field('How many models', ui.number('count', 1, 20, 3, 1), '1 to 20. They wait in the queue for a free job slot and memory.') + '</div>'
                + ui.hidden(**{'from': 'random'}) + '<div class="settings-actions"><button class="btn btn-primary" name="then" value="train_test">Train and test</button>'
                '<button class="btn btn-secondary" name="then" value="train">Train</button></div>')
        random_box = ui.dialog('Random', 'Train models with random settings', f'<form method="post" action="/admin/models/start">{ui.hidden(token=t)}{runs}</form>',
                               intro=f'Each model gets its own seed, random settings and random inputs. Your saved settings are not changed. '
                                     f'{ui.info("How Random picks", "<p>" + ui.escape(RANDOM_POLICY) + "</p>")}')
        help_text = ui.info('How training starts', '<p>Train and test, and Train, use the settings above as they are now, saved or not. Reset to defaults there to train with the defaults.</p>'
                            '<p>Clone opens a saved model\'s whole recipe to change and train. Random trains several models with random settings; they wait for a free slot and memory.</p>')
        form = f'<div class="start-row">{form}{clone}{random_box}{help_text}</div>'
        return form + dialogs

    def clone_dialog(m, recipe, t, opened=False):
        """Clone: a window with this model's whole recipe, editable, then Train and test, Train, or Cancel. The saved Training form is not changed."""
        from marketmirror.forecasting.training_settings import TrainingSettings
        repo = m.get('_repo')
        settings = TrainingSettings(**{k: v for k, v in recipe['settings'].items() if k in TrainingSettings.__dataclass_fields__})
        seed = (m['metadata_json'].get('training_summary') or {}).get('seed')
        exact = None
        if isinstance(seed, int):
            from marketmirror.forecasting.five_series import initial_values
            try:
                exact = initial_values(5 + len(recipe['inputs']), settings, seed)  # the values this model started from, rebuilt from its seed
            except (ValueError, RuntimeError):
                exact = None
        same = (f'<p class="note">Starting weights and biases show the values this model started from (seed {int(seed)}). Change any of them, '
                'or switch to Random.</p>' + ui.hidden(same_start='1')) if exact else ''
        buttons = ('<div class="settings-actions"><button class="btn btn-primary" name="then" value="train_test">Train and test</button>'
                   '<button class="btn btn-secondary" name="then" value="train">Train</button>'
                   f'<button type="button" class="btn btn-secondary" popovertarget="{{dialog}}" popovertargetaction="hide">Cancel</button></div>')
        body = (f'<form method="post" action="/admin/models/{ui.escape(m["id"])}/clone">{ui.hidden(token=t)}'
                + recipe_fields(repo, settings, recipe['epochs'], recipe['inputs'], exact, 'clone-' + m['id'][:8]) + same + buttons + '</form>')
        ident = 'clone-' + m['id'][:12]
        intro = ('<p class="note">These are the settings this model was trained with. Change any of them, then choose Train and test, Train, or Cancel. '
                 'This model and your saved Training settings stay as they are.</p>')
        return (f'<div id="{ident}" popover class="action-dialog clone-dialog" role="dialog" aria-labelledby="{ident}-t"{" data-open-now" if opened else ""}>'
                f'<div class="dialog-head"><h2 id="{ident}-t">Clone {ui.escape(full_name(m))}</h2>'
                f'<button type="button" class="dialog-x" popovertarget="{ident}" popovertargetaction="hide" aria-label="Close">×</button></div>'
                + intro + body.replace('{dialog}', ident) + '</div>')

    @router.post('/admin/models/{version}/clone')
    async def clone_run(version: str, request: Request):
        """Train (and test) a new model from a clone window's settings, as a one-off job; Train and test lands on Test, Train on Train."""
        _, data = await ctx.protected(request)
        from marketmirror.forecasting.training_settings import settings_from_form
        from marketmirror.forecasting.five_series import initial_values
        from marketmirror.operations.pipeline import held_message
        from marketmirror.data import indicators
        repo = request.app.state.repo
        found = next((x for x in repo.models() if x['id'] == version), None)
        if found is None:
            raise HTTPException(404, 'That model is not saved.')
        seed = (found['metadata_json'].get('training_summary') or {}).get('seed')
        try:
            features = 5 + sum(1 for k, v in data.items() if k.startswith('input_') and v)
            start_values.expand(data, lambda: clone_start(found, seed), lambda: initial_values(features, random_start(data), 1))
            settings, epochs = fewest_checked(data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        have = indicators.choices(repo)
        inputs = [k for k in list(indicators.MARKET_EXTRAS) + list(indicators.ACTIVE_KEYS) if data.get('input_' + k) and k in have]
        try:
            start_values.check(settings, 5 + len(inputs))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        waiting = held_message(repo)
        if waiting:
            raise HTTPException(409, waiting)
        test_too = data.get('then') != 'train'
        extra = {'inputs': inputs, 'auto_test': test_too, 'from': version, 'label': f'Clone of {full_name(found)}: training with its settings'}
        if data.get('same_start') == '1' and isinstance(seed, int):
            extra['seed'] = seed
        path = one_off(settings, epochs, **extra)
        ctx.start_job(f'Model training (clone of {version[:8]})', ['train', f'settings={path}'], stoppable=True, repo=repo)
        repo.event('admin', f'Clone of model {version[:8]} queued' + (' with the same starting weights' if 'seed' in extra else '') + (', then tested' if test_too else ', training only'))
        return RedirectResponse('/admin/models#train-model', 303)  # training runs first, so its charts are shown; the test follows on the Test page

    def random_start(data):
        """The settings the form describes, with random starting values: the network to give fresh values to."""
        from marketmirror.forecasting.training_settings import settings_from_form
        return fewest_checked({**data, 'weight_mode': 'random', 'bias_mode': 'random'})[0]

    def clone_start(found, seed):
        """The starting values a model's Clone window shows: rebuilt from its seed when it has one, as clone_window draws them."""
        from marketmirror.forecasting.training_settings import TrainingSettings
        from marketmirror.forecasting.five_series import initial_values
        recipe = recipe_of(found['metadata_json']) or {'settings': {}, 'inputs': []}
        settings = TrainingSettings(**{k: v for k, v in recipe['settings'].items() if k in TrainingSettings.__dataclass_fields__})
        features = 5 + len(recipe['inputs'])
        if isinstance(seed, int):
            try:
                return initial_values(features, settings, seed)
            except (ValueError, RuntimeError):
                pass
        return initial_values(features, settings, 1)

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
            raise ValueError('These inputs have no downloaded data yet: ' + ', '.join(indicators.names(missing)) + '. Tick them under Update data on Data updates first.')
        save_from_form(repo, most_fixed({'epochs': str(recipe.get('epochs', 1000)), **values}))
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
        from marketmirror.operations import automation
        seed = (found['metadata_json'].get('training_summary') or {}).get('seed')
        exact = data.get('exact') == '1' and isinstance(seed, int)
        # Exact start: the next training (only) uses this model's seed, which makes the same starting weights.
        automation.save(repo, 'next_training_seed', {'seed': seed, 'from': found['id']} if exact else {})
        repo.event('settings', f'Training settings copied from model {found["id"][:8]} into a new draft' + (' with the same starting weights' if exact else '') + '; the model itself is unchanged')
        return ctx.back('/admin/models#train')

    @router.get('/admin/models/view')
    def view_training(request: Request):
        # Watching training is part of Train now.
        from fastapi.responses import RedirectResponse
        return RedirectResponse('/admin/models#train-model', 308)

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

    def finder_recipe_rows(r):
        """A finder run's settings, named and ordered as on the Train form."""
        from marketmirror.forecasting.training_settings import TrainingSettings, preset_of, OPTIMIZER_PRESETS
        from marketmirror.admin.pages import finder_results as fr
        rec = fr.recipe(r)
        if not rec:
            return '<p>No settings were saved for this run.</p>'
        try:
            preset = OPTIMIZER_PRESETS.get(preset_of(TrainingSettings(**{k: v for k, v in rec['settings'].items() if k in TrainingSettings.__dataclass_fields__})), ('Custom',))[0]
        except (TypeError, ValueError):
            preset = 'Custom'
        return ui.table(['Setting', 'Value'], exact_rows(rec, preset), 'Settings of this run')

    def finder_forecasts(window_list, label):
        """One row per forecast: pass or miss, and the numbers behind it, from the window where it did worst."""
        from marketmirror.admin.pages import finder_results as fr
        if not window_list:
            return '<p>No results: this run did not finish.</p>'
        rows = []
        for k in fr.TARGETS:
            worst = max(window_list, key=lambda w: w['forecasts'][k].get('score', 99))
            f = worst['forecasts'][k]
            unit = ' pts' if k == 'stock' else '%'
            num = lambda v: f'{v:.2f}{unit}' if isinstance(v, (int, float)) else '—'
            down = ('—' if not k.startswith('home') else f'{num(f.get("downturn_lstm"))} vs {num(f.get("downturn_baseline"))}'
                    if f.get('downturn_lstm') is not None else 'none found')
            passed = all(w['forecasts'][k].get('lstm_qualified') for w in window_list)
            months = worst.get('test_months') or ['?', '?']
            rows.append([ui.escape(fr.NAMES[k]), ui.status_tag('Pass', 'ok') if passed else ui.status_tag('Miss', 'bad'), num(f.get('lstm_error')), num(f.get('baseline_error')),
                         num(f.get('limit')), down, ui.escape(f'{months[0]} to {months[1]}')])
        return ui.table(['Forecast', 'Every window', 'LSTM error', 'Baseline', 'Limit', 'Downturn (LSTM vs baseline)', 'Worst window'], rows, label)

    def finder_use_buttons(r, t):
        from marketmirror.admin.pages import finder_results as fr
        if not fr.recipe(r):
            return ''
        return ui.actions(ui.form('models/finder/use', t, 'Use these settings', ui.hidden(id=r['id']), 'primary',
                                  confirm=('Use these settings?', 'The Train form is filled with this run\'s settings and inputs. Your current Train settings are replaced; no model changes.', 'Use these settings', False)),
                          f'<a class="btn btn-secondary" href="/admin/models/finder/settings.json?id={r["id"]}" download>Download</a>')

    def finder_inputs(r, empty='none'):
        """The run's extra inputs in plain names; — when a stopped run did not keep them."""
        from marketmirror.data import indicators
        if r.get('inputs_unknown'):
            return '—'
        return ui.escape(', '.join(indicators.names(r['input_list'])) or empty)

    def finder_label(r):
        from marketmirror.admin.pages import finder_results as fr
        return f'{fr.STAGES.get(r["stage"], r["stage"])} run {r["trial"]}'

    @router.get('/admin/models/finder')
    def finder_page(request: Request):
        """The settings finder's results: how much it has tested, the best settings so far, and every run."""
        row = ctx.require(request)
        t = row['csrf']
        from marketmirror.admin.pages import finder_results as fr
        from marketmirror.data import indicators
        runs = fr.load(ctx.root)
        body = ui.heading('Settings finder', '<a href="/admin/models">Back to Train</a> · A separate program on the server that searches for training settings '
                          'where all five forecasts pass. It uses Bayesian optimization (each new run is chosen from the results so far) and tests every run '
                          'the same way the Test page does. It never changes the model in use. '
                          + ui.info('About the settings finder', '<p>It trains each choice of settings on three earlier windows (0, 12 and 24 months back) and '
                                    'counts a forecast only if it passes in all three. A run that passes all five is checked again on the newest months, which '
                                    'the search never sees, with fresh seeds.</p><p>Start or stop it on the server: tools/tuner/README.md.</p>'))
        if not runs:
            there = (fr.home(ctx.root) / 'runs.sqlite').exists()
            body += ui.card('No results yet', '<p>' + ('The settings finder\'s results file is there but could not be read: check that the website may read runtime/tuner.'
                                                       if there else 'The settings finder has not run on this server yet. See tools/tuner/README.md to start it.') + '</p>', 'none')
            return ctx.page('Settings finder', body, row, active='models')
        p = fr.progress(ctx.root, runs)
        facts = [['Runs tested', f'{p["complete"]:,} search' + (f', {p["random"]:,} random' if p['random'] else '') + f', {p["checks"]:,} checks on the newest months'],
                 ['Stopped early, skipped or failed', f'{p["other"]:,}'], ['Training time', f'{p["hours"]:.1f} hours'],
                 ['Last run started', ui.when(p['last']) if p['last'] else '—'], ['Report updated', ui.when(p['report'].isoformat()) if p['report'] else '—']]
        if p['stopping']:
            facts.append(['Status', ui.status_tag('Stopping after its current run', 'warn')])
        if p['older']:
            facts.append(['Older runs', f'{p["older"]:,} scored under older rules are kept but not compared'])
        body += ui.card('Progress', ui.table(['Item', 'Value'], facts, 'Settings finder progress'), 'progress')
        top = fr.best(runs)
        if top:
            body += ui.card(f'Best settings so far: {finder_label(top)}',
                            f'<p><strong>{top["lstm_qualified"]} of 5</strong> forecasts passed with the LSTM in every window · score {top["value"]:.3f} '
                            f'(1.000 or less means every forecast passes) · extra inputs: {finder_inputs(top)}</p>'
                            + finder_forecasts(top['windows'], 'Best run, each forecast') + finder_use_buttons(top, t)
                            + f'<p><a href="/admin/models/finder/run?id={top["id"]}">See every setting and window</a></p>', 'best')
        sort = request.query_params.get('sort', 'best')
        show = fr.current(runs) if request.query_params.get('all') != '1' else runs
        ordered = sorted(show, key=fr.closeness) if sort == 'best' else show

        def cell(r):
            prm = r['params'] or {}
            lr = prm.get('learning_rate') or (prm.get('form') or {}).get('learning_rate')
            layers = prm.get('layers', '?')
            size = (f'{layers} layer{"" if layers == 1 else "s"} × {prm.get("hidden", "?")} units · {prm.get("lookback", "?")} months' + (f' · rate {float(lr):.6f}'.rstrip('0') if lr else ''))
            return [f'<a href="/admin/models/finder/run?id={r["id"]}">{ui.escape(finder_label(r))}</a>', ui.when(r['started']) if r['started'] else '—',
                    f'{r["value"]:.3f}' if r['status'] == 'complete' and r['value'] is not None else '—',
                    f'{r["lstm_qualified"]} of 5' if r['status'] == 'complete' else '—', ui.escape(size),
                    finder_inputs(r),
                    ui.status_tag('Done', 'ok') if r['status'] == 'complete' else ui.status_tag(str(r['status'])[:40], 'neutral')]
        switch = (f'<p class="note">Sorted {"closest to passing first" if sort == "best" else "newest first"}: '
                  + (f'<a href="?sort=newest">newest first</a>' if sort == 'best' else '<a href="?sort=best">closest first</a>')
                  + (f' · <a href="?sort={sort}&amp;all=1">include older rules</a>' if p['older'] and request.query_params.get('all') != '1' else '') + '</p>')
        switch += '<p class="note"><a href="/admin/models/finder/log">Every test, one row per window and forecast</a></p>'
        body += ui.card(f'All runs ({len(show):,})', switch + ui.table(['Run', 'Started', 'Score', 'Passed every window', 'Size · history · rate', 'Extra inputs', 'Status'],
                                                                     [cell(r) for r in ordered], 'All finder runs'), 'runs',
                        note='Score: 1.000 or less means every forecast passes. Passed every window: forecasts the LSTM passed in all three windows. Select a run for every setting and window.')
        return ctx.page('Settings finder', body, row, active='models')

    @router.get('/admin/models/finder/log')
    def finder_log_page(request: Request):
        """The finder's model test log (model_tests.csv) on screen: one row per run, window and forecast, filtered and in pages."""
        row = ctx.require(request)
        import csv as csvlib
        from marketmirror.admin.pages import finder_results as fr
        path = fr.home(ctx.root) / 'model_tests.csv'
        body = ui.heading('Finder test log', '<a href="/admin/models/finder">Back to the settings finder</a> · Every test the finder ran: one row per run, test window and forecast.')
        if not path.exists():
            body += ui.card('No log yet', '<p>The settings finder writes this log after each run.</p>', 'none')
            return ctx.page('Finder test log', body, row, active='models')
        q = request.query_params
        run, forecast, status = q.get('run', '').strip(), q.get('forecast', ''), q.get('status', '')
        try:
            page_no = max(1, int(q.get('page', '1')))
        except ValueError:
            page_no = 1
        with path.open(encoding='utf8', newline='') as f:
            all_rows = list(csvlib.DictReader(f))
        from marketmirror.forecasting.evidence import NAMES as FORECAST_NAMES
        forecasts = [k for k in FORECAST_NAMES if any(r.get('forecast') == k for r in all_rows)]
        rows = [r for r in all_rows if (not run or r.get('run') == run) and (not forecast or r.get('forecast') == forecast) and (not status or r.get('status') == status)]
        size = 100
        pages = max(1, (len(rows) + size - 1) // size)
        page_no = min(page_no, pages)
        shown = rows[(page_no - 1) * size:page_no * size]
        options = lambda items, chosen: ''.join(f'<option value="{ui.escape(v)}"{" selected" if v == chosen else ""}>{ui.escape(label)}</option>' for v, label in items)
        filters = (f'<form method="get" action="/admin/models/finder/log" class="fields three">'
                   f'<label class="field"><span class="field-label">Run</span><input type="text" name="run" value="{ui.escape(run)}" placeholder="All" inputmode="numeric"></label>'
                   f'<label class="field"><span class="field-label">Forecast</span><select name="forecast">{options([("", "All")] + [(x, FORECAST_NAMES[x]) for x in forecasts], forecast)}</select></label>'
                   f'<label class="field"><span class="field-label">Status</span><select name="status">{options([("", "All"), ("complete", "Done"), ("stopped early", "Stopped early")], status)}</select></label>'
                   f'{ui.actions("<button class=\"btn btn-primary\" type=\"submit\">Show</button>", "<a class=\"btn btn-secondary\" href=\"/admin/models/finder/log\">Clear</a>")}</form>')
        def cell(r):
            unit = ' pts' if r.get('unit') == 'points' else ('%' if r.get('unit') else '')
            num = lambda k: f'{float(r[k]):.4f}{unit}' if r.get(k) not in (None, '') else '—'
            return [ui.escape(r.get('run', '')), ui.escape(r.get('stage', '')), ui.escape(r.get('window_months_back', '')), ui.escape(f'{r.get("test_first_month", "")} to {r.get("test_last_month", "")}'.strip(' to') or '—'),
                    ui.escape(FORECAST_NAMES.get(r.get('forecast', ''), r.get('forecast', '')) or '—'), num('lstm_error'), num('baseline_error'), num('limit'),
                    (f'{float(r["downturn_lstm_error"]):.2f}% vs {float(r["downturn_baseline_error"]):.2f}%' if r.get('downturn_lstm_error') and r.get('downturn_baseline_error') else '—'),
                    ui.escape({'lstm': 'LSTM', 'statistical': 'Baseline', 'none': 'Not forecast'}.get(r.get('method_used', ''), r.get('method_used', '')) or r.get('status', '')), ui.status_tag('Pass', 'ok') if r.get('lstm_qualified') in ('yes', 'True') else (ui.status_tag('Miss', 'neutral') if r.get('forecast') else '—')]
        def link(n):
            params = '&amp;'.join(f'{k}={ui.escape(v)}' for k, v in (('run', run), ('forecast', forecast), ('status', status)) if v)
            return f'<a href="/admin/models/finder/log?{params}{"&amp;" if params else ""}page={n}">{"Previous" if n < page_no else "Next"}</a>'
        nav = ' · '.join(([link(page_no - 1)] if page_no > 1 else []) + [f'Page {page_no} of {pages}'] + ([link(page_no + 1)] if page_no < pages else []))
        body += ui.card(f'Rows ({len(rows):,} of {len(all_rows):,})', filters + f'<p class="note">{nav}</p>'
                        + ui.table(['Run', 'Stage', 'Months back', 'Test months', 'Forecast', 'LSTM error', 'Baseline', 'Limit', 'Downturn (LSTM vs baseline)', 'Used', 'LSTM'],
                                   [cell(r) for r in shown], 'Finder test log') + f'<p class="note">{nav}</p>'
                        + ui.actions('<a class="btn btn-secondary" href="/admin/models/finder/log.csv">Download</a>'), 'log',
                        note='Errors are averages over each window\'s 12-month forecasts. Home values and rent in percent, stock returns in points.')
        return ctx.page('Finder test log', body, row, active='models')

    @router.get('/admin/models/finder/log.csv')
    def finder_log_file(request: Request):
        ctx.require(request)
        from fastapi.responses import FileResponse
        from marketmirror.admin.pages import finder_results as fr
        path = fr.home(ctx.root) / 'model_tests.csv'
        if not path.exists():
            raise HTTPException(404, 'The finder has not written its log yet.')
        return FileResponse(path, media_type='text/csv', filename='model_tests.csv', headers={'Cache-Control': 'no-store'})

    @router.get('/admin/models/finder/run')
    def finder_run_page(request: Request):
        row = ctx.require(request)
        t = row['csrf']
        from marketmirror.admin.pages import finder_results as fr
        from marketmirror.data import indicators
        r = fr.one(ctx.root, request.query_params.get('id'))
        if r is None:
            raise HTTPException(404, 'That finder run was not found.')
        body = ui.heading(finder_label(r), '<a href="/admin/models/finder">Back to the settings finder</a>')
        facts = [['Status', ui.escape(str(r['status']))], ['Started', ui.when(r['started']) if r['started'] else '—'], ['Took', f'{(r["seconds"] or 0) / 60:.1f} minutes'],
                 ['Score', f'{r["value"]:.3f} (1.000 or less means every forecast passes)' if r['value'] is not None else '—'],
                 ['Passed with the LSTM in every window', f'{r["lstm_qualified"]} of 5'], ['Usable in every window (LSTM or baseline)', f'{r["accepted"]} of 5'],
                 ['Extra inputs', finder_inputs(r, 'none (the five market series only)')],
                 ['Seed', ui.escape(str(r['seed']))], ['Data version', f'<code>{ui.escape(str(r["data_version"]))}</code>'], ['Rules version', f'<code>{ui.escape(str(r["code_version"]))}</code>']]
        body += ui.card('This run', ui.table(['Item', 'Value'], facts, 'This run') + finder_use_buttons(r, t), 'run')
        body += ui.card('Each forecast', finder_forecasts(r['windows'], 'Each forecast'), 'forecasts',
                        note='Every window: the LSTM passed this forecast in all of the test windows. The numbers are from the window where it did worst.')
        for w in r['windows']:
            rows = []
            for k in fr.TARGETS:
                f = w['forecasts'][k]
                unit = ' pts' if k == 'stock' else '%'
                num = lambda v: f'{v:.2f}{unit}' if isinstance(v, (int, float)) else '—'
                rows.append([ui.escape(fr.NAMES[k]), ui.status_tag('Pass', 'ok') if f.get('lstm_qualified') else ui.status_tag('Miss', 'bad'), num(f.get('lstm_error')),
                             num(f.get('baseline_error')), num(f.get('limit')),
                             (f'{num(f.get("downturn_lstm"))} vs {num(f.get("downturn_baseline"))}' if f.get('downturn_lstm') is not None else 'none found') if k.startswith('home') else '—',
                             ui.escape(str(f.get('reason') or ''))[:220]])
            months = w.get('test_months') or ['?', '?']
            title = (f'Window ending {w.get("cut")} months back' if r['stage'] != 'final' else 'The newest months') + f': test months {months[0]} to {months[1]}'
            body += ui.card(ui.escape(title), ui.table(['Forecast', 'Result', 'LSTM error', 'Baseline', 'Limit', 'Downturn', 'Why'], rows, title), f'window-{w.get("cut")}')
        body += ui.card('Settings', finder_recipe_rows(r), 'settings', note='Named as on the Train form. Use these settings fills the Train form with them.')
        return ctx.page(finder_label(r), body, row, active='models')

    @router.get('/admin/models/finder/settings.json')
    def finder_settings_file(request: Request):
        import json as _json
        from fastapi.responses import Response
        ctx.require(request)
        from marketmirror.admin.pages import finder_results as fr
        r = fr.one(ctx.root, request.query_params.get('id'))
        rec = fr.recipe(r) if r else None
        if rec is None:
            raise HTTPException(404, 'That finder run has no saved settings.')
        return Response(_json.dumps(rec, indent=2), media_type='application/json',
                        headers={'Content-Disposition': f'attachment; filename="finder-{r["stage"]}-run-{r["trial"]}.json"'})

    @router.post('/admin/models/finder/use')
    async def finder_use(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.admin.pages import finder_results as fr
        r = fr.one(ctx.root, data.get('id'))
        rec = fr.recipe(r) if r else None
        if rec is None:
            raise HTTPException(404, 'That finder run has no saved settings.')
        try:
            apply_recipe(request.app.state.repo, rec)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', f'Train settings loaded from the settings finder ({finder_label(r)})')
        return ctx.back('/admin/models#train')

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
        body = ui.heading(ui.escape(name_of(m)), '<a href="/admin/model-library">Back to Models</a> · <a href="/admin/models">Training</a> · <a href="/admin/testing">Testing</a>'
                          + (f' · <a href="/admin/models/{ui.escape(m["id"])}/evidence">Check the scores</a>' if meta.get('admin_tested') else ''))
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
            body += ui.card('Exact settings and inputs', ui.table(['Setting', 'Value'], exact_rows(recipe, preset), 'Exact settings')
                            + ui.actions(f'<a class="btn btn-primary" href="/admin/models?clone={ui.escape(m["id"])}#train-model">Clone</a>',
                                         f'<a class="btn btn-secondary" href="/admin/models/{ui.escape(m["id"])}/settings.json" download>Download</a>'),
                            'recipe', note='Copying never overwrites this model; it only fills the Training form so you can adjust and train a new candidate.')
        body += ui.card('Summary', ui.table(['Item', 'Value'], facts, 'Model summary') + ui.actions(*manage_buttons(dict(m, _repo=repo), row['csrf'], 'Another job is running. Wait for it to finish.' if ctx.busy() else None, detail=True)), 'summary')
        body += ui.card('Accuracy against the test rules', accuracy(meta) if meta.get('protocol') == 'five-v1' else '<p>Older model format.</p>', 'accuracy',
                        note=ui.escape(str(meta.get('reason', ''))))
        if meta.get('admin_tested') and meta.get('protocol') == 'five-v1':
            from marketmirror.forecasting import evidence
            from marketmirror.admin.pages.audit import against_baseline, earlier, downturn_cell
            rules = meta.get('test_settings') or {}
            vs = []
            for key in evidence.TARGETS:
                v = (meta.get('methods') or {}).get(key) or {}
                d = ((meta.get('downturn_evaluation') or {}).get('series') or {}).get(key) or {}
                f = {'better_by': evidence.better_by(v.get('lstm_error'), v.get('baseline_error')), 'periods': evidence.periods_of(meta, key),
                     'downturn_passed': evidence.downturn_passed(key, d, rules)}
                vs.append([ui.escape(evidence.NAMES[key]), against_baseline(f), earlier(f), downturn_cell(f)])
            body += ui.card('LSTM against the baseline', ui.table(['Forecast', 'Test months', 'Earlier periods won', 'Downturn'], vs, 'LSTM against the baseline')
                            + f'<p><a href="/admin/models/{ui.escape(m["id"])}/evidence">See every forecast behind these numbers</a></p>', 'versus',
                            note='How much smaller or larger the LSTM\'s average miss is than the simple baseline\'s. Earlier periods: retrained on older data and tested the same way.')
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
            passed = downturn_results(meta)
            rows = [[ui.escape(SERIES.get(k, k)), f'{v["lstm"]:.2f}' if isinstance(v.get('lstm'), (int, float)) else '—', f'{v["statistical"]:.2f}' if isinstance(v.get('statistical'), (int, float)) else '—', 'Yes' if v.get('coverage_passed') else 'No',
                     (ui.status_tag('Passed', 'ok') if passed.get(k) else ui.status_tag('Failed', 'bad')) if k.startswith('home') else ui.status_tag('Not part of the test', 'neutral')]
                    for k, v in down.get('series', {}).items()]
            body += ui.card('Housing downturn test', ui.table(['Series', 'LSTM error', 'Baseline error', 'Enough data', 'Result'], rows, 'Downturn test'), 'downturn',
                            note=f'{ui.escape(str(down.get("first", "?")))} to {ui.escape(str(down.get("last", "?")))}, with the model refit on earlier data only. '
                                 'A home value forecast passes when the LSTM error is no more than the baseline error (plus the downturn allowance on Test settings), with enough data.')
        past = (meta.get('past_periods') or {}).get('periods') or []
        if past:
            keys = [k for k in ('home', 'rent', 'stock', 'home_lower', 'home_upper') if any(k in p['series'] for p in past)]

            def cell(v):
                if not v or v.get('lstm') is None or v.get('baseline') is None:
                    return '—'
                places = 2 if f'{v["lstm"]:.2f}' != f'{v["baseline"]:.2f}' else 4  # more places when two decimals would show a tie
                return f'{v["lstm"]:.{places}f} vs {v["baseline"]:.{places}f} ' + (ui.status_tag('LSTM better', 'ok') if v.get('lstm_better') else ui.status_tag('Baseline better', 'warn'))
            rows = [[f'{ui.escape(p["first"])} to {ui.escape(p["last"])}'] + [cell(p['series'].get(k)) for k in keys] for p in past]
            rows.append(['<strong>LSTM better in</strong>'] + [ui.escape(meta['past_periods']['beaten'].get(k, '—')) + ' periods' for k in keys])
            body += ui.card('Earlier test periods', ui.info('About earlier test periods', '<p>Each row is a two-year stretch from the past. The model\'s settings were trained '
                                                             'again using only the data before it, then asked to forecast it. The two numbers are the average miss of the model and of the '
                                                             'simple baseline (lower is better).</p><p>If the model wins in most rows, it really works; if it wins only once, that win may be luck.</p>') + ui.table(['Test period'] + [ui.escape(SERIES.get(k, k)) for k in keys], rows, 'Earlier test periods'), 'past',
                            note='The same settings were trained again for each earlier period, using only the data before it. '
                                 'Each was scored the same way as the holdout (LSTM error vs baseline error; lower is better). One test period can be luck; several show whether the setup really works. '
                                 'Which method each forecast uses is still decided on the holdout.')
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
