# /marketmirror/forecasting/test_settings.py
"""Model test settings: the pass rules a trained model is judged by (Table 10), kept apart from training settings.

Table 10 tests every series at 12, 24, 36, 60 and 120 months ahead. Beating the
baseline is the main test, and the largest allowed error grows with the horizon
for home values and rent. Stock returns are scored month by month, so their limit
stays at 4 percentage points at every horizon.

Administrators may change the limits. A limit looser than Table 10 is still used
to label results ("meets your setting"), but a forecast only qualifies for use
when it also meets the Table 10 limit.
"""
from dataclasses import dataclass, asdict, fields

KEY = 'test_settings'
HORIZONS = (12, 24, 36, 60, 120)
QUALIFYING_HORIZON = 12
GROUPS = ('home', 'rent', 'stock')
GROUP_NAMES = {'home': 'Home values', 'rent': 'Rent', 'stock': 'Stock returns'}
UNITS = {'home': '%', 'rent': '%', 'stock': ' points'}
REPORT_LIMITS = {
    'home': {12: 5.0, 24: 8.0, 36: 10.0, 60: 15.0, 120: 25.0},
    'rent': {12: 6.0, 24: 9.0, 36: 12.0, 60: 16.0, 120: 25.0},
    'stock': {12: 4.0, 24: 4.0, 36: 4.0, 60: 4.0, 120: 4.0},
}


def group_of(key):
    return 'home' if key.startswith('home') else key


def _limit_field(group, horizon):
    return f'limit_{group}_{horizon}'


@dataclass(frozen=True)
class TestSettings:
    __test__ = False
    limit_home_12: float = 5.0
    limit_home_24: float = 8.0
    limit_home_36: float = 10.0
    limit_home_60: float = 15.0
    limit_home_120: float = 25.0
    limit_rent_12: float = 6.0
    limit_rent_24: float = 9.0
    limit_rent_36: float = 12.0
    limit_rent_60: float = 16.0
    limit_rent_120: float = 25.0
    limit_stock_12: float = 4.0
    limit_stock_24: float = 4.0
    limit_stock_36: float = 4.0
    limit_stock_60: float = 4.0
    limit_stock_120: float = 4.0
    tolerance: float = 0.0
    downturn_allowance: float = 0.0
    beat_baseline: bool = True
    margin: float = 0.0

    def limit(self, key, horizon=QUALIFYING_HORIZON):
        return getattr(self, _limit_field(group_of(key), horizon))

    def report_limit(self, key, horizon=QUALIFYING_HORIZON):
        return REPORT_LIMITS[group_of(key)][horizon]

    def effective_limit(self, key, horizon=QUALIFYING_HORIZON):
        """The limit a forecast must meet to qualify for use: the setting, but never looser than Table 10."""
        return min(self.limit(key, horizon), self.report_limit(key, horizon))

    def looser_than_report(self, key, horizon=QUALIFYING_HORIZON):
        return self.limit(key, horizon) > self.report_limit(key, horizon)

    def acceptance(self, key):
        return QUALIFYING_HORIZON, self.limit(key)

    def beats(self, lstm_error, baseline_error):
        """The baseline rule: below the baseline, or within the margin when the margin option is on."""
        if lstm_error is None or baseline_error is None:
            return False
        if not self.beat_baseline:
            return True
        if self.margin > 0:
            return lstm_error <= baseline_error * (1 + self.margin / 100)
        return lstm_error < baseline_error

    def rule_text(self):
        if not self.beat_baseline:
            return 'the baseline rule is off'
        if self.margin > 0:
            return f'within {self.margin:g}% of the baseline error (margin option on)'
        return 'lower than the baseline'

    @property
    def tolerance_factor(self):
        return 1 + self.tolerance / 100

    @property
    def downturn_factor(self):
        return 1 + self.downturn_allowance / 100

    @property
    def horizon_home(self):
        return QUALIFYING_HORIZON

    @property
    def horizon_rent(self):
        return QUALIFYING_HORIZON

    @property
    def horizon_stock(self):
        return QUALIFYING_HORIZON

    @property
    def limit_home(self):
        return self.limit_home_12

    @property
    def limit_rent(self):
        return self.limit_rent_12

    @property
    def limit_stock(self):
        return self.limit_stock_12


DEFAULTS = TestSettings()

LIMIT_FIELDS = tuple(
    (_limit_field(g, h), f'{GROUP_NAMES[g]}, {h} months ahead', f'Largest average miss allowed{" (default " + format(REPORT_LIMITS[g][h], "g") + UNITS[g].strip() + ")"}.', .5, 100, .1)
    for g in GROUPS for h in HORIZONS)
OTHER_FIELDS = (
    ('margin', 'Baseline margin (%)', 'Off at 0. Above 0, the LSTM may qualify when its error is within this share of the baseline error instead of below it. Every test records the rule it used.', 0, 50, .5),
    ('tolerance', 'Tolerance (%)', 'Extra room on every limit; 0 follows the standard limits exactly. Results that need it are labeled as not meeting the standard limits.', 0, 50, 1),
    ('downturn_allowance', 'Downturn allowance (%)', 'In the housing downturn test, how much worse than the baseline the LSTM may be. 0 is the standard.', 0, 100, 1),
)
FIELDS = LIMIT_FIELDS + OTHER_FIELDS

LEGACY = {'limit_home': 'limit_home_12', 'limit_rent': 'limit_rent_12', 'limit_stock': 'limit_stock_12'}


def load(repo):
    from marketmirror.operations import automation
    saved = automation.load(repo, KEY) or {}
    try:
        return validate(saved) if saved else DEFAULTS
    except ValueError:
        return DEFAULTS


def validate(data):
    data = dict(data)
    for old, new in LEGACY.items():
        if old in data and new not in data:
            data[new] = data[old]
    values = {}
    for name, label, _, low, high, _ in FIELDS:
        raw = data.get(name, getattr(DEFAULTS, name))
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f'{label} must be a number') from None
        if not low <= number <= high:
            raise ValueError(f'{label} must be from {low:g} to {high:g}')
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


def meets_report(settings):
    """True when no setting is looser than Table 10."""
    return (settings.tolerance == 0 and settings.downturn_allowance == 0 and settings.beat_baseline
            and all(not settings.looser_than_report(g, h) for g in GROUPS for h in HORIZONS))


def presets():
    """Starting points for the test rules (Test page), Default first; each is a full set of rules."""
    base = asdict(DEFAULTS)
    stricter = dict(base, **{_limit_field(g, h): round(REPORT_LIMITS[g][h] * .8, 1) for g in GROUPS for h in HORIZONS})
    return {'default': ('Default: the report\'s rules', 'The limits in the report. The model must beat the simple baseline.', base),
            'stricter': ('Stricter', 'Every limit 20% smaller, so only very accurate models pass.', stricter),
            'margin': ('Allow a 5% margin', 'The model may qualify when its error is within 5% of the baseline\'s instead of below it. Every test records this rule.', dict(base, margin=5.0))}


def save_preset(repo, key):
    from marketmirror.operations import automation
    found = presets().get(key)
    if found is None:
        raise ValueError('Choose one of the presets.')
    settings = validate({k: (('true' if v else 'false') if isinstance(v, bool) else str(v)) for k, v in found[2].items()})
    automation.save(repo, KEY, asdict(settings))
    return settings
