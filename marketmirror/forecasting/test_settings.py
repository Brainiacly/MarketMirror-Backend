# /marketmirror/forecasting/test_settings.py
"""Model test settings: the pass rules a trained model is judged by (Table 10), kept apart from training settings.

Training settings shape how a model learns. Test settings decide whether a finished model is good enough to use:
the error limit for each series, how far ahead it is tested, how much tolerance is allowed, and how the downturn
test is judged. The defaults are the report's values; an administrator can adjust them and reset them.
"""
from dataclasses import dataclass, asdict, fields

KEY = 'test_settings'
HORIZONS = (1, 3, 6, 12)


@dataclass(frozen=True)
class TestSettings:
    __test__ = False  # not a pytest test class
    tolerance: float = 10.0          # % added to each limit, so 5.14 against 5 passes
    limit_home: float = 5.0          # Table 10: home values, % average miss
    limit_rent: float = 6.0          # Table 10: rent, % average miss
    limit_stock: float = 4.0         # Table 10: stock index, % average miss
    horizon_home: int = 12           # months ahead each test forecast reaches
    horizon_rent: int = 12
    horizon_stock: int = 1
    downturn_allowance: float = 10.0  # % the LSTM may miss by beyond the baseline in the downturn test
    beat_baseline: bool = True       # the LSTM must also miss by less than the baseline

    def acceptance(self, key):
        group = 'home' if key.startswith('home') else key
        return getattr(self, f'horizon_{group}'), getattr(self, f'limit_{group}')

    @property
    def tolerance_factor(self):
        return 1 + self.tolerance / 100

    @property
    def downturn_factor(self):
        return 1 + self.downturn_allowance / 100


DEFAULTS = TestSettings()
# name, label, plain meaning, min, max, step
FIELDS = (
    ('limit_home', 'Home value error limit (%)', 'Largest average miss allowed for home values (Table 10: 5).', .5, 50, .1),
    ('limit_rent', 'Rent error limit (%)', 'Largest average miss allowed for rent (Table 10: 6).', .5, 50, .1),
    ('limit_stock', 'Stock index error limit (%)', 'Largest average miss allowed for the stock index (Table 10: 4).', .5, 50, .1),
    ('tolerance', 'Tolerance (%)', 'Extra room on every limit. At 10%, a 5% limit accepts up to 5.5%.', 0, 50, 1),
    ('horizon_home', 'Home test reach (months)', 'How far ahead each home value test forecast goes.', 1, 12, 1),
    ('horizon_rent', 'Rent test reach (months)', 'How far ahead each rent test forecast goes.', 1, 12, 1),
    ('horizon_stock', 'Stock test reach (months)', 'How far ahead each stock test forecast goes.', 1, 12, 1),
    ('downturn_allowance', 'Downturn allowance (%)', 'In the housing downturn test, how much worse than the baseline the LSTM may be.', 0, 100, 1),
)


def load(repo):
    from marketmirror.operations import automation
    saved = automation.load(repo, KEY) or {}
    try:
        return validate(saved) if saved else DEFAULTS
    except ValueError:
        return DEFAULTS


def validate(data):
    values = {}
    for name, label, _, low, high, _ in FIELDS:
        raw = data.get(name, getattr(DEFAULTS, name))
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f'{label} must be a number') from None
        if not low <= number <= high:
            raise ValueError(f'{label} must be from {low:g} to {high:g}')
        if name.startswith('horizon_'):
            if number not in HORIZONS:
                raise ValueError(f'{label} must be 1, 3, 6 or 12')
            number = int(number)
        values[name] = number
    beat = data.get('beat_baseline', DEFAULTS.beat_baseline)
    values['beat_baseline'] = beat if isinstance(beat, bool) else str(beat).lower() in ('1', 'true', 'on', 'yes')
    return TestSettings(**values)


def save_from_form(repo, data):
    from marketmirror.operations import automation
    settings = validate(dict(data, beat_baseline=data.get('beat_baseline', 'false')))
    automation.save(repo, KEY, asdict(settings))
    return settings


def reset(repo):
    from marketmirror.operations import automation
    automation.save(repo, KEY, {})
    return DEFAULTS


def is_default(settings):
    return all(getattr(settings, f.name) == getattr(DEFAULTS, f.name) for f in fields(TestSettings))
