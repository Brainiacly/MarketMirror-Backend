# /marketmirror/forecasting/training_settings.py
"""Validated training controls shared by the administrator and automatic pipeline."""
from dataclasses import dataclass, asdict
import json
import math


OPTIMIZERS={"adam":"Adam (recommended)", "adamw":"AdamW (Adam with decoupled weight decay)", "nadam":"Nadam (Adam with Nesterov momentum)", "rmsprop":"RMSprop", "sgd":"SGD with momentum"}
OUTPUT_HEADS={"linear":"Direct linear", "relu":"ReLU", "leaky_relu":"Leaky ReLU", "tanh":"Tanh", "gelu":"GELU"}
START_FROM={"zero":"Zero (the network learns the whole forecast)", "baseline":"The simple baseline (the network learns only the difference)"}
# Optimizer presets: a few labeled sets of the optimizer constants, instead of raw fields. Each shows its exact values; Expert settings may override them.
OPTIMIZER_PRESETS = {
    'recommended': ('Recommended', 'Standard Adam constants. Steady and well tested.', dict(adam_beta1=.9, adam_beta2=.999, adam_epsilon=1e-8, weight_decay=0.0)),
    'smoother': ('Smoother steps', 'Remembers more of earlier steps, so the path is smoother but slower to turn.', dict(adam_beta1=.95, adam_beta2=.9999, adam_epsilon=1e-8, weight_decay=0.0)),
    'regularized': ('Keep weights small', 'Adds a little weight decay, which pulls weights toward zero and can reduce overfitting.', dict(adam_beta1=.9, adam_beta2=.999, adam_epsilon=1e-8, weight_decay=.01)),
}
PRESET_KEYS = ('adam_beta1', 'adam_beta2', 'adam_epsilon', 'weight_decay')
MOST_HIDDEN = 1024
MOST_LAYERS = 8
HEAVY_WEIGHTS = 2_000_000


def _flatten(values):
    if isinstance(values,dict):
        for v in values.values():yield from _flatten(v)
    elif isinstance(values,list):
        for v in values:yield from _flatten(v)
    else:yield values


def size_estimate(hidden, layers, lookback, inputs=5, rows=400, epochs=1000):
    """How big a network is and roughly how long a round takes, so heavy settings are chosen knowingly.
    Weights: each LSTM layer has 4 gates over its inputs and its own state; the output layer maps the last state to the five series.
    Time: roughly ten billion multiply-adds a second on the server's cores, three passes (forward, backward, update) per window. A rough guide only."""
    features = inputs * 2
    weights = 0
    for layer in range(layers):
        width = features if layer == 0 else hidden
        weights += 4 * (hidden * width + hidden * hidden + 2 * hidden)
    weights += hidden * 5 + 5
    work = 3 * weights * lookback * rows * epochs
    minutes = work / 1e10 / 60
    memory_mb = weights * 8 * 4 / 1e6 + hidden * lookback * rows * layers * 8 * 6 / 1e6
    return {'weights': weights, 'minutes': minutes, 'memory_mb': memory_mb, 'heavy': weights > HEAVY_WEIGHTS or memory_mb > 2000 or minutes > 240,
            'too_big': memory_mb > MOST_MEMORY_MB}


MOST_MEMORY_MB = 6000


def preset_of(settings):
    """The preset whose constants match these settings exactly, or 'custom'."""
    for key, (_, _, values) in OPTIMIZER_PRESETS.items():
        if all(getattr(settings, k) == v for k, v in values.items()):
            return key
    return 'custom'


@dataclass(frozen=True)
class TrainingSettings:
    learning_rate: float = .0001  # low alpha: slow, steady learning over at least 1,000 epochs
    hidden: int = 32
    layers: int = 1
    lookback: int = 24
    bias: bool = True
    bias_init: float = 0.0
    patience: int = 20  # consecutive epochs averaged when choosing the saved model; training runs every epoch
    max_epochs: int = 0  # 0 = stop at the minimum; otherwise keep training while ranges still improve, up to this many
    min_epochs: int = 100
    checkpoint_recent: int = 5
    checkpoint_best: int = 5
    recovery_attempts: int = 3
    recovery_factor: float = .5
    automatic: bool = True  # smart alpha: raise alpha when validation stops improving, lower it when it overshoots
    output_head: str = "linear"
    # About 1/sqrt(hidden units): with +/-1 the gates saturate and runs swing wildly (measured on the December data: home error 3-41% across seeds).
    weight_min: float = -0.18
    weight_max: float = 0.18
    bias_min: float = -0.18
    bias_max: float = 0.18
    optimizer: str = 'adam'  # how backpropagated gradients update the weights
    start_from: str = 'zero'  # 'baseline': forecasts start as the simple baseline and the network learns only the difference
    # Starting weights and biases: 'random' draws each within its range; 'set' gives them chosen values, for all, by node, or each one.
    weight_mode: str = 'random'
    weight_scope: str = 'all'
    weight_value: float = 0.0
    weight_nodes: str = ''   # JSON list: one value per hidden unit, then one per output
    weight_each: str = ''    # JSON object: parameter name -> nested list in its exact shape
    bias_mode: str = 'random'
    bias_scope: str = 'all'
    bias_value: float = 0.0
    bias_nodes: str = ''
    bias_each: str = ''
    adam_beta1: float = .9       # Adam: how much each step keeps of the previous direction
    adam_beta2: float = .999     # Adam: how much each step keeps of the previous step sizes
    adam_epsilon: float = 1e-8   # Adam: keeps steps finite when gradients are tiny
    weight_decay: float = 0.0    # Adam: pulls weights toward zero (0 = off)

    def __post_init__(self):
        for low,high in ((self.weight_min,self.weight_max),(self.bias_min,self.bias_max)):
            if not math.isfinite(low) or not math.isfinite(high) or not -10 <= low <= high <= 10 or round(low,5)!=low or round(high,5)!=high:raise ValueError("Initialization ranges must be ordered, within -10 to 10, with at most five decimal places")
        if self.output_head not in OUTPUT_HEADS:raise ValueError('Unknown output head activation')
        if not math.isfinite(self.learning_rate) or not .000001 <= self.learning_rate <= .1:
            raise ValueError('Alpha (learning rate) must be between 0.000001 and 0.1')
        for name, low, high in (('hidden', 8, MOST_HIDDEN), ('layers', 1, MOST_LAYERS), ('lookback', 2, 600), ('patience', 1, 2000), ('min_epochs', 1, 2000), ('checkpoint_recent',5,50), ('checkpoint_best',5,50), ('recovery_attempts',0,10)):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f'{name} must be an integer between {low} and {high}')
        if self.optimizer not in OPTIMIZERS:raise ValueError('Unknown optimizer')
        if self.start_from not in START_FROM:raise ValueError('Unknown starting point')
        for kind in ('weight','bias'):
            if getattr(self,kind+'_mode') not in ('random','set'):raise ValueError(f'Starting {kind}s must be random or set')
            if getattr(self,kind+'_scope') not in ('all','node','each'):raise ValueError(f'Set {kind}s for all, by node or each one')
            v=getattr(self,kind+'_value')
            if not isinstance(v,(int,float)) or not math.isfinite(v) or not -10<=v<=10:raise ValueError(f'Starting {kind} values must be from -10 to 10')
            for name in (kind+'_nodes',kind+'_each'):
                raw=getattr(self,name)
                if raw:
                    try:found=json.loads(raw)
                    except ValueError:raise ValueError(f'The {kind} values could not be read') from None
                    flat=[x for x in _flatten(found)]
                    if not flat or any(not isinstance(x,(int,float)) or isinstance(x,bool) or not math.isfinite(x) or not -10<=x<=10 for x in flat):
                        raise ValueError(f'Every starting {kind} value must be a number from -10 to 10')
        if not isinstance(self.max_epochs,int) or not 0<=self.max_epochs<=20000:raise ValueError('Most epochs must be from 0 to 20,000')
        for name,low,high in (('adam_beta1',0.,.9999),('adam_beta2',0.,.99999),('adam_epsilon',1e-12,1e-3),('weight_decay',0.,.1)):
            value=getattr(self,name)
            if not isinstance(value,(int,float)) or not math.isfinite(value) or not low<=value<=high:raise ValueError(f'{name} must be between {low:g} and {high:g}')
        if not .1 <= self.recovery_factor <= .9:
            raise ValueError('Recovery factor must be between 0.1 and 0.9')
        if type(self.automatic) is not bool:
            raise ValueError('Smart alpha must be on or off')
        if type(self.bias) is not bool:
            raise ValueError('Bias must be enabled or disabled')
        if not math.isfinite(self.bias_init) or not -1 <= self.bias_init <= 1:
            raise ValueError('Initial bias must be between -1 and 1')

    @classmethod
    def from_form(cls, data, epochs):
        defaults = cls()
        bias = data.get('bias', 'true')
        automatic=data.get('automatic','true')
        if automatic not in ('true','false'):raise ValueError('Invalid training mode')
        if bias not in ('true', 'false'):
            raise ValueError('Invalid bias setting')
        hand={}
        for kind in ('weight','bias'):
            hand[kind+'_mode']=data.get(kind+'_mode',defaults.weight_mode)
            hand[kind+'_scope']=data.get(kind+'_scope','all')
            hand[kind+'_value']=float(data.get(kind+'_value',0) or 0)
            nodes=data.get(kind+'_nodes','')
            if not nodes and any(k.startswith(kind+'_node_') for k in data):
                count=sum(1 for k in data if k.startswith(kind+'_node_'))
                nodes=json.dumps([float(data[f'{kind}_node_{i}']) for i in range(count)])
            hand[kind+'_nodes']=nodes
            hand[kind+'_each']=data.get(kind+'_each','')
        return cls(**hand,start_from=data.get('start_from',defaults.start_from),output_head=data.get('output_head',defaults.output_head),optimizer=data.get('optimizer',defaults.optimizer),automatic=automatic=='true',learning_rate=float(data.get('learning_rate', defaults.learning_rate)),
                   hidden=int(data.get('hidden', defaults.hidden)),
                   layers=int(data.get('layers', defaults.layers)),
                   lookback=int(data.get('lookback', defaults.lookback)),
                   bias=bias == 'true', bias_init=float(data.get('bias_init', defaults.bias_init)),
                   patience=int(data.get('patience', defaults.patience)),
                   max_epochs=int(data.get('max_epochs', defaults.max_epochs)),
                   min_epochs=int(data.get('min_epochs', min(defaults.min_epochs, epochs))),
                   checkpoint_recent=int(data.get('checkpoint_recent',defaults.checkpoint_recent)),
                   checkpoint_best=int(data.get('checkpoint_best',defaults.checkpoint_best)),
                   recovery_attempts=int(data.get('recovery_attempts',defaults.recovery_attempts)),
                   recovery_factor=float(data.get('recovery_factor',defaults.recovery_factor)),
                   **{k:float(data.get(k,getattr(defaults,k))) for k in ("weight_min","weight_max","bias_min","bias_max","adam_beta1","adam_beta2","adam_epsilon","weight_decay")})

    def train_kwargs(self, epochs):
        result = asdict(self)
        for key in ('weight_mode','weight_scope','weight_value','weight_nodes','weight_each','bias_mode','bias_scope','bias_value','bias_nodes','bias_each','start_from','checkpoint_recent','checkpoint_best','recovery_attempts','recovery_factor','output_head','weight_min','weight_max','bias_min','bias_max','adam_beta1','adam_beta2','adam_epsilon','weight_decay','optimizer'):result.pop(key)
        result['min_epochs'] = min(self.min_epochs, epochs)
        if not self.automatic:result.pop('automatic')
        return result




# ---------- settings saved by the administrator (Model management > Training settings) ----------
KEY = 'training_settings'
EPOCHS = 1000  # every training round runs at least 1,000 epochs
MIN_EPOCHS = 1000
MAX_EPOCHS = 10000
DEFAULT_MOST = 3000  # keep improving past the minimum, up to 3,000 epochs
FIELDS = (('epochs', 'Fewest epochs per round (at least 1,000)', MIN_EPOCHS, MAX_EPOCHS, 1), ('max_epochs', 'Most epochs per round (0 = stop at the fewest)', 0, 20000, 1), ('learning_rate', 'Learning rate (alpha)', .000001, .1, 'any'),
          ('hidden', 'Hidden units per layer', 8, MOST_HIDDEN, 1), ('layers', 'LSTM layers', 1, MOST_LAYERS, 1),
          ('lookback', 'Months of history per forecast (lookback)', 2, 600, 1), ('patience', 'Consecutive passes averaged to choose the best model', 1, 2000, 1))


# Shown under "Advanced settings" on the Models page; the defaults suit most data.
ADVANCED = (('start_from', 'Forecasts start from: zero, or the simple baseline (the network learns only the difference)', 'choice', START_FROM),
            ('optimizer', 'Weight update method (optimizer)', 'choice', OPTIMIZERS), ('output_head', 'Activation function (output layer after the LSTM; the LSTM gates use sigmoid and tanh)', 'choice', OUTPUT_HEADS), ('automatic', 'Smart alpha: raise it when validation stops improving, lower it when it gets worse', 'yesno', None),
            ('recovery_factor', 'Alpha multiplier when lowered (it doubles when raised)', .1, .9, 'any'),
            ('bias', 'Use biases', 'yesno', None))
# The starting ranges live in the Starting weights and Starting biases windows, beside the values set by hand.
RANGES = (('weight_min', 'Lowest', -10, 10, 'any'), ('weight_max', 'Highest', -10, 10, 'any'), ('bias_min', 'Lowest', -10, 10, 'any'), ('bias_max', 'Highest', -10, 10, 'any'))
# Expert settings: the optimizer constants one by one (the preset sets them otherwise).
EXPERT = (('adam_beta1', 'Beta 1 (momentum)', 0, .9999, 'any'), ('adam_beta2', 'Beta 2 (step-size memory)', 0, .99999, 'any'), ('adam_epsilon', 'Epsilon', 1e-12, 1e-3, 'any'),
          ('weight_decay', 'Weight decay (0 = off)', 0, .1, 'any'))
HAND_SET = ('weight_mode', 'weight_scope', 'weight_value', 'weight_nodes', 'weight_each', 'bias_mode', 'bias_scope', 'bias_value', 'bias_nodes', 'bias_each')
SAVED = HAND_SET + ('max_epochs', 'start_from', 'optimizer', 'learning_rate', 'hidden', 'layers', 'lookback', 'patience', 'output_head', 'automatic', 'recovery_factor', 'adam_beta1', 'adam_beta2',
         'adam_epsilon', 'weight_decay', 'bias', 'weight_min', 'weight_max', 'bias_min', 'bias_max')


def form_value(settings, name):
    value = getattr(settings, name)
    return ('true' if value else 'false') if isinstance(value, bool) else value


def admin_defaults():
    """The recommended settings the admin site starts with: alpha 0.0001 with smart alpha, 1,000 to 3,000 epochs."""
    return TrainingSettings(max_epochs=DEFAULT_MOST)


def load_saved(repo):
    """Return (TrainingSettings, epochs) from the saved administrator settings, or the defaults."""
    from marketmirror.operations import automation
    saved = automation.load(repo, KEY) or {}
    try:
        epochs = int(saved.get('epochs', EPOCHS))
        if not MIN_EPOCHS <= epochs <= MAX_EPOCHS:
            raise ValueError  # settings saved before the 1,000-epoch minimum: use the current defaults
        saved.setdefault('max_epochs', DEFAULT_MOST)
        return TrainingSettings.from_form({k: (('true' if v else 'false') if isinstance(v, bool) else str(v)) for k, v in saved.items() if k != 'epochs'}, epochs), epochs
    except (TypeError, ValueError):
        return admin_defaults(), EPOCHS


def save_from_form(repo, data):
    """Validate and save the training settings; raises ValueError with a plain message."""
    from marketmirror.operations import automation
    settings, epochs = settings_from_form(data)
    values = {'epochs': epochs, **{k: form_value(settings, k) for k in SAVED}}
    automation.save(repo, KEY, values)
    return values


def settings_from_form(data):
    """Check the training settings form and return (TrainingSettings, fewest epochs) without saving; raises ValueError with a plain message."""
    try:
        epochs = int(data.get('epochs', EPOCHS))
    except (TypeError, ValueError):
        raise ValueError(f'Epochs must be a whole number from {MIN_EPOCHS:,} to {MAX_EPOCHS:,}') from None
    if not MIN_EPOCHS <= epochs <= MAX_EPOCHS:
        raise ValueError(f'Epochs must be a whole number from {MIN_EPOCHS:,} to {MAX_EPOCHS:,}')
    data = dict(data)
    preset = data.get('optimizer_preset')
    if preset in OPTIMIZER_PRESETS:
        data.update({k: str(v) for k, v in OPTIMIZER_PRESETS[preset][2].items()})
    try:
        settings = TrainingSettings.from_form({k: data[k] for k in data if k in SAVED or k.startswith(('weight_node_', 'bias_node_'))}, epochs)
    except (TypeError, ValueError) as exc:
        raise ValueError(str(exc) if 'must' in str(exc) else 'Check the training settings: each value must be a number in its range') from None
    size = size_estimate(settings.hidden, settings.layers, settings.lookback, epochs=max(epochs, settings.max_epochs or epochs))
    if size['too_big']:
        raise ValueError(f'These settings need about {size["memory_mb"]:,.0f} MB of memory, more than this server can give one training job '
                         f'({MOST_MEMORY_MB:,} MB). Use fewer units, layers or months of history.')
    return settings, epochs


def size_presets(training_months, inputs, outputs=5):
    """Size presets from rules of thumb, Default first; inputs counts each series and its "has data" flag, outputs the five forecasts."""
    clamp = lambda n: max(8, min(MOST_HIDDEN, int(round(n))))
    raw_data = training_months / (5 * (inputs + outputs))   # Ns / (alpha (Ni + No)), alpha = 5 (middle of the usual 2 to 10)
    raw_two = 2 / 3 * inputs + outputs                      # two-thirds of the inputs plus the outputs (Heaton)
    by_data, two_thirds = clamp(raw_data), clamp(raw_two)
    each = max(8, by_data // 2)

    def worked(raw, used):
        # Show the real arithmetic, and say so when the result is raised to the smallest size (8) or lowered to the largest.
        text = f' = {raw:.2f}'
        return text + (f', raised to the smallest allowed size, {used} units.' if used > round(raw) else
                       f', lowered to the largest allowed size, {used} units.' if used < round(raw) else f', so {used} units.')
    base = {'epochs': EPOCHS, 'max_epochs': DEFAULT_MOST, 'learning_rate': .0001, 'patience': 20}
    return {
        'default': ('Default (recommended)', 'The settings Market Mirror starts with: 32 units, 1 layer, 24 months of history.',
                    dict(base, hidden=32, layers=1, lookback=24)),
        'data': (f'Sized to the data ({by_data} units)', f'Units = months to learn from ÷ (5 × (inputs + outputs)) = {training_months} ÷ (5 × ({inputs} + {outputs}))'
                 + worked(raw_data, by_data) + ' Keeps the model small enough for the data it has, which helps it avoid memorizing. One year of history per step.',
                 dict(base, hidden=by_data, layers=1, lookback=12)),
        'two_thirds': (f'Two-thirds rule ({two_thirds} units)', f'Units = two-thirds of the inputs plus the outputs = ⅔ × {inputs} + {outputs}' + worked(raw_two, two_thirds)
                       + ' A small, quick model.', dict(base, hidden=two_thirds, layers=1, lookback=12)),
        'two_layers': (f'Two layers ({each} units each)', f'Two layers of {each} units (half of "Sized to the data", at least 8), with two years of history per step. '
                       'Two layers have more weights than one layer of the same width.', dict(base, hidden=each, layers=2, lookback=24)),
    }


# BEGIN random models (beta): picks settings for new models; not training or scoring code (the settings finder leaves it out of its fingerprint)
RANDOM_POLICY = ('Every setting in the list gets a random value between its own lowest and highest allowed value (for alpha and epsilon, which '
                 'span many powers of ten, each power of ten is equally likely). Every choice is picked at random, and every on or off setting, '
                 'including each downloaded input, is a 50% coin flip. Each model has its own seed, which decides all of this and its training, '
                 'so the same seed makes the same model. Draws too big for this server, or with a lookback longer than the data, are drawn again.')
LOG_SCALE = ('learning_rate', 'adam_epsilon')


def coin_inputs(have, rng=None):
    """Beta: each downloaded input is on or off by its own coin flip (a 50% chance each), so every mix of inputs, from none to all, is equally likely."""
    import random
    rng = rng or random.SystemRandom()
    return sorted(k for k in have if rng.random() < 0.5)


def random_settings(months, inputs, rng=None, tries=20000):
    """Beta: every setting on the Train form at random between its own lowest and highest value (FIELDS, ADVANCED, EXPERT, RANGES), every
    choice at random and every yes/no a fair coin; draws the server cannot train, or that the data cannot fill, are drawn again.
    Returns the form values (strings) ready for settings_from_form; the model inputs are not touched."""
    import math
    import random
    rng = rng or random.SystemRandom()
    rows = max(24, months)

    def number(name, lo, hi, step):
        if name in LOG_SCALE:
            return f'{math.exp(rng.uniform(math.log(lo), math.log(hi))):.6g}'
        return rng.randint(int(lo), int(hi)) if step == 1 else round(rng.uniform(lo, hi), 6)
    for _ in range(tries):
        values = {name: number(name, lo, hi, step) for name, _, lo, hi, step in FIELDS}
        if values['max_epochs'] and values['max_epochs'] < values['epochs']:
            continue  # "most" is 0 (stop at the fewest) or at least the fewest
        if values['lookback'] > rows // 2:
            continue  # longer than the data can fill
        for name, _, kind, extra, *rest in ADVANCED:
            if kind == 'choice':
                values[name] = rng.choice(list(extra))
            elif kind == 'yesno':
                values[name] = rng.choice(('true', 'false'))
            else:
                values[name] = number(name, kind, extra, rest[0])
        for name, _, lo, hi, step in EXPERT:
            values[name] = number(name, lo, hi, step)
        for kind in ('weight', 'bias'):
            low, high = sorted(round(rng.uniform(-10, 10), 5) for _ in range(2))  # the form keeps five decimal places
            values[f'{kind}_min'], values[f'{kind}_max'] = low, high
        values['optimizer_preset'] = 'custom'  # the optimizer constants above are used one by one
        size = size_estimate(int(values['hidden']), int(values['layers']), int(values['lookback']), inputs=inputs // 2 or 5, rows=rows,
                             epochs=max(int(values['epochs']), int(values['max_epochs'])))
        if size['heavy'] or size['too_big']:
            continue
        values = {k: str(v) for k, v in values.items()}
        try:
            settings_from_form(values)
        except ValueError:
            continue
        return values
    raise ValueError('No random settings fit the server; try again.')
# END random models (beta)
