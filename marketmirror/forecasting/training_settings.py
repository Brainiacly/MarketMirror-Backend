# /marketmirror/forecasting/training_settings.py
"""Validated training controls shared by the administrator and automatic pipeline."""
from dataclasses import dataclass, asdict
import math


OPTIMIZERS={"adam":"Adam (recommended)", "adamw":"AdamW (Adam with decoupled weight decay)", "nadam":"Nadam (Adam with Nesterov momentum)", "rmsprop":"RMSprop", "sgd":"SGD with momentum"}
OUTPUT_HEADS={"linear":"Direct linear", "relu":"ReLU", "leaky_relu":"Leaky ReLU", "tanh":"Tanh", "gelu":"GELU"}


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

    def __post_init__(self):
        for low,high in ((self.weight_min,self.weight_max),(self.bias_min,self.bias_max)):
            if not math.isfinite(low) or not math.isfinite(high) or not -10 <= low <= high <= 10 or round(low,5)!=low or round(high,5)!=high:raise ValueError("Initialization ranges must be ordered, within -10 to 10, with at most five decimal places")
        if self.output_head not in OUTPUT_HEADS:raise ValueError('Unknown output head activation')
        if not math.isfinite(self.learning_rate) or not .000001 <= self.learning_rate <= .1:
            raise ValueError('Alpha (learning rate) must be between 0.000001 and 0.1')
        for name, low, high in (('hidden', 8, 256), ('layers', 1, 4), ('lookback', 2, 600), ('patience', 1, 2000), ('min_epochs', 1, 2000), ('checkpoint_recent',5,50), ('checkpoint_best',5,50), ('recovery_attempts',0,10)):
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
                   **{k:float(data.get(k,getattr(defaults,k))) for k in ("weight_min","weight_max","bias_min","bias_max","adam_beta1","adam_beta2","adam_epsilon","weight_decay")})

    def train_kwargs(self, epochs):
        result = asdict(self)
        for key in ('checkpoint_recent','checkpoint_best','recovery_attempts','recovery_factor','output_head','weight_min','weight_max','bias_min','bias_max','adam_beta1','adam_beta2','adam_epsilon','weight_decay','optimizer'):result.pop(key)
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
          ('hidden', 'Hidden units per layer', 8, 256, 1), ('layers', 'LSTM layers', 1, 4, 1),
          ('lookback', 'Months of history per forecast (lookback)', 2, 600, 1), ('patience', 'Consecutive passes averaged to choose the best model', 1, 2000, 1))


# Shown under "Advanced settings" on the Models page; the defaults suit most data.
ADVANCED = (('optimizer', 'Weight update method (optimizer)', 'choice', OPTIMIZERS), ('output_head', 'Activation function (output layer after the LSTM; the LSTM gates use sigmoid and tanh)', 'choice', OUTPUT_HEADS), ('automatic', 'Smart alpha: raise it when validation stops improving, lower it when it gets worse', 'yesno', None),
            ('recovery_factor', 'Alpha multiplier when lowered (it doubles when raised)', .1, .9, 'any'),
            ('adam_beta1', 'Beta 1 (momentum)', 0, .9999, 'any'), ('adam_beta2', 'Beta 2 (step-size memory)', 0, .99999, 'any'), ('adam_epsilon', 'Epsilon', 1e-12, 1e-3, 'any'),
            ('weight_decay', 'Weight decay (0 = off)', 0, .1, 'any'),
            ('bias', 'Use biases', 'yesno', None),
            ('weight_min', 'Starting weights: minimum', -10, 10, 'any'), ('weight_max', 'Starting weights: maximum', -10, 10, 'any'),
            ('bias_min', 'Starting biases: minimum', -10, 10, 'any'), ('bias_max', 'Starting biases: maximum', -10, 10, 'any'))
SAVED = ('max_epochs', 'optimizer', 'learning_rate', 'hidden', 'layers', 'lookback', 'patience', 'output_head', 'automatic', 'recovery_factor', 'adam_beta1', 'adam_beta2',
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
    try:
        epochs = int(data.get('epochs', EPOCHS))
    except (TypeError, ValueError):
        raise ValueError(f'Epochs must be a whole number from {MIN_EPOCHS:,} to {MAX_EPOCHS:,}') from None
    if not MIN_EPOCHS <= epochs <= MAX_EPOCHS:
        raise ValueError(f'Epochs must be a whole number from {MIN_EPOCHS:,} to {MAX_EPOCHS:,}')
    try:
        settings = TrainingSettings.from_form({k: data[k] for k in SAVED if k in data}, epochs)
    except (TypeError, ValueError) as exc:
        raise ValueError(str(exc) if 'must' in str(exc) else 'Check the training settings: each value must be a number in its range') from None
    values = {'epochs': epochs, **{k: form_value(settings, k) for k in SAVED}}
    automation.save(repo, KEY, values)
    return values
