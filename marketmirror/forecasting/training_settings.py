# /marketmirror/forecasting/training_settings.py
"""Validated training controls shared by the administrator and automatic pipeline."""
from dataclasses import dataclass, asdict
import math


OPTIMIZERS={"adam":"Adam (recommended)", "adamw":"AdamW (Adam with decoupled weight decay)", "nadam":"Nadam (Adam with Nesterov momentum)", "rmsprop":"RMSprop", "sgd":"SGD with momentum"}
OUTPUT_HEADS={"linear":"Direct linear", "relu":"ReLU", "leaky_relu":"Leaky ReLU", "tanh":"Tanh", "gelu":"GELU"}
# Optimizer presets: a few labeled sets of the optimizer constants, instead of raw fields. Each shows its exact values; Expert settings may override them.
OPTIMIZER_PRESETS = {
    'recommended': ('Recommended', 'Standard Adam constants. Steady and well tested.', dict(adam_beta1=.9, adam_beta2=.999, adam_epsilon=1e-8, weight_decay=0.0)),
    'smoother': ('Smoother steps', 'Remembers more of earlier steps, so the path is smoother but slower to turn.', dict(adam_beta1=.95, adam_beta2=.9999, adam_epsilon=1e-8, weight_decay=0.0)),
    'regularized': ('Keep weights small', 'Adds a little weight decay, which pulls weights toward zero and can reduce overfitting.', dict(adam_beta1=.9, adam_beta2=.999, adam_epsilon=1e-8, weight_decay=.01)),
}
PRESET_KEYS = ('adam_beta1', 'adam_beta2', 'adam_epsilon', 'weight_decay')
TARGET_METRIC = 'validation MAPE, middle home values (%)'
MOST_HIDDEN = 1024
MOST_LAYERS = 8
HEAVY_WEIGHTS = 2_000_000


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
    weight_min: float = -1.0
    weight_max: float = 1.0
    bias_min: float = -1.0
    bias_max: float = 1.0
    optimizer: str = 'adam'  # how backpropagated gradients update the weights
    adam_beta1: float = .9       # Adam: how much each step keeps of the previous direction
    adam_beta2: float = .999     # Adam: how much each step keeps of the previous step sizes
    adam_epsilon: float = 1e-8   # Adam: keeps steps finite when gradients are tiny
    weight_decay: float = 0.0    # Adam: pulls weights toward zero (0 = off)
    # Train to target (optional): stop once one checkpoint meets both targets, after the fewest epochs. 0 turns a target off.
    train_to_target: bool = False
    target_loss: float = 0.0          # validation loss (shared scale)
    target_error: float = 0.0         # TARGET_METRIC, in percent
    min_improvement: float = 0.0      # a new best must beat the last by this share (0.001 = 0.1%)
    stale_epochs: int = 200           # epochs without such an improvement count as a plateau
    time_cap_minutes: int = 0         # hard time cap for the round (0 = none)
    max_restarts: int = 0             # on a plateau: back to the best checkpoint with a lower alpha, this many times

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
        if not isinstance(self.max_epochs,int) or not 0<=self.max_epochs<=20000:raise ValueError('Most epochs must be from 0 to 20,000')
        for name,low,high in (('adam_beta1',0.,.9999),('adam_beta2',0.,.99999),('adam_epsilon',1e-12,1e-3),('weight_decay',0.,.1)):
            value=getattr(self,name)
            if not isinstance(value,(int,float)) or not math.isfinite(value) or not low<=value<=high:raise ValueError(f'{name} must be between {low:g} and {high:g}')
        if not .1 <= self.recovery_factor <= .9:
            raise ValueError('Recovery factor must be between 0.1 and 0.9')
        if type(self.automatic) is not bool:
            raise ValueError('Automatic training must be enabled or disabled')
        if type(self.bias) is not bool:
            raise ValueError('Bias must be enabled or disabled')
        if not math.isfinite(self.bias_init) or not -1 <= self.bias_init <= 1:
            raise ValueError('Initial bias must be between -1 and 1')
        if type(self.train_to_target) is not bool:
            raise ValueError('Train to target must be on or off')
        for name, low, high in (('target_loss', 0., 100.), ('target_error', 0., 100.), ('min_improvement', 0., .5)):
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f'{name} must be between {low:g} and {high:g}')
        for name, low, high in (('stale_epochs', 10, 20000), ('time_cap_minutes', 0, 1440), ('max_restarts', 0, 10)):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f'{name} must be an integer between {low} and {high}')
        if self.train_to_target and not (self.target_loss or self.target_error):
            raise ValueError('Train to target needs a validation loss target, an error target, or both')

    @classmethod
    def from_form(cls, data, epochs):
        defaults = cls()
        bias = data.get('bias', 'true')
        automatic=data.get('automatic','true')
        if automatic not in ('true','false'):raise ValueError('Invalid training mode')
        if bias not in ('true', 'false'):
            raise ValueError('Invalid bias setting')
        return cls(output_head=data.get('output_head',defaults.output_head),optimizer=data.get('optimizer',defaults.optimizer),automatic=automatic=='true',learning_rate=float(data.get('learning_rate', defaults.learning_rate)),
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
                   train_to_target=str(data.get('train_to_target','false')).lower() in ('1','true','on','yes'),
                   target_loss=float(data.get('target_loss',defaults.target_loss) or 0),target_error=float(data.get('target_error',defaults.target_error) or 0),
                   min_improvement=float(data.get('min_improvement',defaults.min_improvement) or 0),stale_epochs=int(data.get('stale_epochs',defaults.stale_epochs)),
                   time_cap_minutes=int(data.get('time_cap_minutes',defaults.time_cap_minutes) or 0),max_restarts=int(data.get('max_restarts',defaults.max_restarts) or 0),
                   **{k:float(data.get(k,getattr(defaults,k))) for k in ("weight_min","weight_max","bias_min","bias_max","adam_beta1","adam_beta2","adam_epsilon","weight_decay")})

    def train_kwargs(self, epochs):
        result = asdict(self)
        for key in ('checkpoint_recent','checkpoint_best','recovery_attempts','recovery_factor','output_head','weight_min','weight_max','bias_min','bias_max','adam_beta1','adam_beta2','adam_epsilon','weight_decay','optimizer',
                    'train_to_target','target_loss','target_error','min_improvement','stale_epochs','time_cap_minutes','max_restarts'):result.pop(key)
        result['min_epochs'] = min(self.min_epochs, epochs)
        if not self.automatic:result.pop('automatic')
        return result




# ---------- settings saved by the administrator (Model management > Training settings) ----------
KEY = 'training_settings'
EPOCHS = 1000  # every training round runs at least 1,000 epochs
MIN_EPOCHS = 1000
MAX_EPOCHS = 10000
DEFAULT_MOST = 3000  # keep improving past the minimum, up to 3,000 epochs
FIELDS = (('epochs', 'Fewest epochs per round (at least 1,000)', MIN_EPOCHS, MAX_EPOCHS, 1), ('max_epochs', 'Most epochs per round', MIN_EPOCHS, 20000, 1), ('learning_rate', 'Learning rate (alpha)', .000001, .1, 'any'),
          ('hidden', 'Hidden units per layer', 8, MOST_HIDDEN, 1), ('layers', 'LSTM layers', 1, MOST_LAYERS, 1),
          ('lookback', 'Months of history per forecast (lookback)', 2, 600, 1), ('patience', 'Consecutive passes averaged to choose the best model', 1, 2000, 1))


# Shown under "Advanced settings" on the Models page; the defaults suit most data.
ADVANCED = (('optimizer', 'Weight update method (optimizer)', 'choice', OPTIMIZERS), ('output_head', 'Activation function (output layer after the LSTM; the LSTM gates use sigmoid and tanh)', 'choice', OUTPUT_HEADS), ('automatic', 'Smart alpha: raise it when validation stops improving, lower it when it gets worse', 'yesno', None),
            ('recovery_factor', 'Alpha multiplier when lowered (it doubles when raised)', .1, .9, 'any'),
            ('bias', 'Use biases', 'yesno', None),
            ('weight_min', 'Starting weights: minimum', -10, 10, 'any'), ('weight_max', 'Starting weights: maximum', -10, 10, 'any'),
            ('bias_min', 'Starting biases: minimum', -10, 10, 'any'), ('bias_max', 'Starting biases: maximum', -10, 10, 'any'))
# Expert settings: the optimizer constants one by one (the preset sets them otherwise).
EXPERT = (('adam_beta1', 'Beta 1 (momentum)', 0, .9999, 'any'), ('adam_beta2', 'Beta 2 (step-size memory)', 0, .99999, 'any'), ('adam_epsilon', 'Epsilon', 1e-12, 1e-3, 'any'),
          ('weight_decay', 'Weight decay (0 = off)', 0, .1, 'any'))
# Train to target, shown in its own section.
TARGET = (('target_loss', 'Validation loss target (0 = off)', 0, 100, 'any'), ('target_error', f'Error target: {TARGET_METRIC} (0 = off)', 0, 100, 'any'),
          ('min_improvement', 'Smallest improvement that counts (share, 0.001 = 0.1%)', 0, .5, 'any'), ('stale_epochs', 'Epochs without that improvement before a plateau', 10, 20000, 1),
          ('max_restarts', 'Restarts from the best checkpoint at a plateau (lower alpha each time)', 0, 10, 1), ('time_cap_minutes', 'Time cap for the round (minutes, 0 = none)', 0, 1440, 1))
SAVED = ('max_epochs', 'optimizer', 'learning_rate', 'hidden', 'layers', 'lookback', 'patience', 'output_head', 'automatic', 'recovery_factor', 'adam_beta1', 'adam_beta2',
         'adam_epsilon', 'weight_decay', 'bias', 'weight_min', 'weight_max', 'bias_min', 'bias_max', 'train_to_target', 'target_loss', 'target_error', 'min_improvement',
         'stale_epochs', 'time_cap_minutes', 'max_restarts')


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
    if 'train_to_target' not in data and any(k in data for k in ('target_loss', 'target_error')):
        data['train_to_target'] = 'false'
    try:
        settings = TrainingSettings.from_form({k: data[k] for k in SAVED if k in data}, epochs)
    except (TypeError, ValueError) as exc:
        raise ValueError(str(exc) if 'must' in str(exc) else 'Check the training settings: each value must be a number in its range') from None
    size = size_estimate(settings.hidden, settings.layers, settings.lookback, epochs=max(epochs, settings.max_epochs or epochs))
    if size['too_big']:
        raise ValueError(f'These settings need about {size["memory_mb"]:,.0f} MB of memory, more than this server can give one training job '
                         f'({MOST_MEMORY_MB:,} MB). Use fewer units, layers or months of history.')
    values = {'epochs': epochs, **{k: form_value(settings, k) for k in SAVED}}
    automation.save(repo, KEY, values)
    return values
