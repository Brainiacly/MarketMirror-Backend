# /marketmirror/admin/pages/start_values.py
"""Train > Advanced (and the Clone window): Starting weights and Starting biases. Each opens a small window with a switch: random values within a
range, or values set by hand, for all of them, one per node, or each one. In a clone every value is shown in its own box to change by typing or arrows."""
import json
from marketmirror.admin import ui

OUTPUTS = ('home value', 'rent', 'stock return', 'lower-priced home', 'upper-priced home')
EACH_LIMIT = 20000  # beyond this many weights the page would carry every value and grow too large to open, so "Each one" is offered only up to it


def counts(settings, features):
    """How many weights and biases the network has, worked out from its size without building it."""
    h, layers = settings.hidden, settings.layers
    weights = sum(4 * h * ((2 * features if n == 0 else h) + h) for n in range(layers)) + 5 * h
    biases = layers * 8 * h + 5
    if settings.output_head != 'linear':
        weights += h * h
        biases += h
    return weights, (biases if settings.bias else 0)
SCOPES = (('all', 'All to one value'), ('node', 'By node'), ('each', 'Each one'))


def editor(settings, features, ident, exact=None):
    """Both windows for a form. features: number of model inputs (5 market series plus extras). exact: {'weight': {...}, 'bias': {...}} to show
    every value (a clone shows the values its model started from)."""
    from marketmirror.forecasting.five_series import initial_values
    from marketmirror.forecasting.training_settings import RANGES
    weights, biases = counts(settings, features)
    small = exact is not None or weights <= EACH_LIMIT
    start = exact or (initial_values(features, settings, 1) if small else {'weight': {}, 'bias': {}})
    hidden = settings.hidden
    parts = ''
    for kind, title in (('weight', 'Starting weights'), ('bias', 'Starting biases')):
        mode = 'set' if exact else getattr(settings, kind + '_mode')
        scope = 'each' if exact else getattr(settings, kind + '_scope')
        modes = (('random', 'Random in a range'), ('xavier', 'Sized to each layer (Xavier)'), ('set', 'Set values')) if kind == 'weight' else (('random', 'Random'), ('set', 'Set values'))
        switch = ''.join(f'<label class="seg-pick"><input type="radio" name="{kind}_mode" value="{v}"{" checked" if mode == v else ""} data-switch="{ident}-{kind}"> {label}</label>'
                         for v, label in modes)
        low, high = [r for r in RANGES if r[0].startswith(kind)]
        random_part = ('<div class="fields two">' + ''.join(ui.field(f'{label} {kind}', ui.number(name, lo, hi, getattr(settings, name), step)) for name, label, lo, hi, step in (low, high))
                       + '</div><p class="hint">Each one starts at its own random value between these, on a grid of 0.00001.</p>')
        nodes = json.loads(getattr(settings, kind + '_nodes') or '[]') or [0.0] * (hidden + 5)
        if len(nodes) != hidden + 5:
            nodes = (nodes + [0.0] * (hidden + 5))[:hidden + 5]
        node_fields = ''.join(ui.field(f'Hidden unit {i + 1}' if i < hidden else f'Output: {OUTPUTS[i - hidden]}', ui.number(f'{kind}_node_{i}', -10, 10, nodes[i], 'any'))
                              for i in range(hidden + 5))
        each = start[kind]
        scopes = SCOPES if small else SCOPES[:2]
        if not small and scope == 'each':
            scope = 'all'
        set_part = (ui.field('Set', f'<select name="{kind}_scope" data-scope="{ident}-{kind}">' + ''.join(f'<option value="{v}"{" selected" if scope == v else ""}>{label}</option>' for v, label in scopes) + '</select>')
                    + f'<div data-when="{ident}-{kind}=all">' + ui.field(f'Every {kind}', ui.number(f'{kind}_value', -10, 10, getattr(settings, kind + '_value'), 'any')) + '</div>'
                    + f'<div data-when="{ident}-{kind}=node"><p class="hint">One value for each node: every {kind} leading into that node starts at it (all layers and gates of a hidden unit share it).</p>'
                    + f'<div class="fields four">{node_fields}</div></div>'
                    + ((f'<div data-when="{ident}-{kind}=each"><p class="hint">Every {kind}, one box each. Type a value or use the arrows.</p>'
                        + f'<input type="hidden" name="{kind}_each" value=""><input type="hidden" name="{kind}_changes" value=""><div class="each-grid" data-each-grid="{kind}"></div>'
                        + f'<script type="application/json" data-each-values="{kind}">{json.dumps(each).replace("</", "<\\/")}</script></div>') if small else
                       f'<p class="hint">Each one is offered for networks up to {EACH_LIMIT:,} weights; this one has {weights:,}, too many to show one box each.</p>'))
        xavier_part = ('<p class="hint">Each weight starts at its own random value, and the range depends on the layer: the more connections into and out of a layer, '
                       'the narrower it is (Xavier, or Glorot, uniform: plus or minus √(6 ÷ (inputs + outputs))). The seed makes it repeatable, and values sit on the same 0.00001 grid.</p>')
        body = (f'<div class="seg-row" role="radiogroup" aria-label="{title}">{switch}</div>'
                + f'<div data-mode="{ident}-{kind}=random">{random_part}</div>'
                + (f'<div data-mode="{ident}-{kind}=xavier">{xavier_part}</div>' if kind == 'weight' else '')
                + f'<div data-mode="{ident}-{kind}=set">{set_part}</div>')
        count = sum(len(v) * (len(v[0]) if v and isinstance(v[0], list) else 1) for v in each.values()) if small else (weights if kind == 'weight' else biases)
        plural = 'weights' if kind == 'weight' else 'biases'
        intro = (f'{count:,} {plural} for {hidden} hidden units, {features} inputs and 5 outputs. Random gives each its own value in the range; Set values fixes them.'
                 if count else 'This model has no biases (Bias was off when it was trained). Turn Bias on in the settings to give it some.')
        parts += ui.dialog(title, title, body, 'secondary', intro=intro)
    return f'<div class="start-values">{parts}</div>'


def shapes(values):
    return {kind: {name: (len(rows), len(rows[0]) if rows and isinstance(rows[0], list) else 0) for name, rows in part.items()} for kind, part in values.items()}


def expand(data, base, fresh=None):
    """The form sends only the boxes that were changed ({kind}_changes: {name: [[position, value], ...]}), so it stays small for any model.
    With Set values and Every one chosen, this rebuilds the full values into {kind}_each from base() (the values the form showed) plus those changes.
    fresh(): values for the network the form now describes; used instead when its size was changed, so the boxes no longer fit."""
    shown = None
    for kind in ('weight', 'bias'):
        if data.get(kind + '_mode') != 'set' or data.get(kind + '_scope') != 'each' or data.get(kind + '_each'):
            continue
        if shown is None:
            shown = base()
            if fresh is not None:
                now = fresh()
                if shapes(now) != shapes(shown):
                    shown = now
        values = json.loads(json.dumps(shown[kind]))
        try:
            changes = json.loads(data.get(kind + '_changes') or '{}')
            pairs = [(name, int(i), float(v)) for name, items in changes.items() for i, v in items]
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError(f'The changed starting {kind}s could not be read. Reload the page and try again.') from exc
        for name, i, v in pairs:
            rows = values.get(name)
            if not rows:
                continue
            if isinstance(rows[0], list):
                r, c = divmod(i, len(rows[0]))
                if 0 <= r < len(rows):
                    rows[r][c] = v
            elif 0 <= i < len(rows):
                rows[i] = v
        data[kind + '_each'] = json.dumps(values)
    return data


def check(settings, features):
    """Refuse hand-set values that do not fit the network, before a job starts."""
    from marketmirror.forecasting.five_series import FiveOutputNet, apply_initial
    if settings.weight_mode in ('random', 'xavier') and settings.bias_mode == 'random':
        return
    apply_initial(FiveOutputNet(features, settings.hidden, settings.layers, settings.bias, settings.bias_init, settings.output_head, seed=1), settings)
