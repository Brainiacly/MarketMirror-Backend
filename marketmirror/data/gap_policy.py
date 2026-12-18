# /marketmirror/data/gap_policy.py
"""FR-MISS-01 / FR-ADM-07: the linear interpolation gap limit set in the admin settings."""
from dataclasses import dataclass, asdict
from marketmirror.operations import automation

KEY = 'historical_gap_limits'
MAXIMUM = 12


METHODS = {'linear': 'Straight line (linear interpolation)',
           'growth': 'Steady growth (compound, log-linear interpolation)',
           'carry': 'Repeat the last value (carry forward)'}


@dataclass(frozen=True)
class GapPolicy:
    consecutive: int = 2
    method: str = 'linear'

    def __post_init__(self):
        if type(self.consecutive) is not int or not 0 <= self.consecutive <= MAXIMUM:
            raise ValueError(f'Gap limit: choose a whole number of months from 0 to {MAXIMUM}.')
        if self.method not in METHODS:
            raise ValueError('Choose how gaps are filled.')

    def text(self):
        return f'Gaps of up to {self.consecutive} missing months in a row are filled by {METHODS[self.method].split(" (")[0].lower()}.'


def load(repo):
    # Lightweight read-only fixture repositories have no settings store.
    if not hasattr(repo, 'engine'):
        return GapPolicy()
    saved = automation.load(repo, KEY)
    value = saved.get('consecutive', GapPolicy.consecutive)
    try:
        return GapPolicy(min(MAXIMUM, max(0, int(value))), saved.get('method', 'linear') if saved.get('method') in METHODS else 'linear')
    except (TypeError, ValueError):
        return GapPolicy()


def save(repo, data):
    try:
        policy = GapPolicy(int(data['consecutive']), data.get('method', 'linear'))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f'Enter a gap limit from 0 to {MAXIMUM} months.') from exc
    automation.save(repo, KEY, asdict(policy))
    return policy
