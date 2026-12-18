# /marketmirror/data/gap_policy.py
"""FR-MISS-01 / FR-ADM-07: the linear interpolation gap limit set in the admin settings."""
from dataclasses import dataclass, asdict
from marketmirror.operations import automation

KEY = 'historical_gap_limits'
MAXIMUM = 12


@dataclass(frozen=True)
class GapPolicy:
    consecutive: int = 2

    def __post_init__(self):
        if type(self.consecutive) is not int or not 0 <= self.consecutive <= MAXIMUM:
            raise ValueError(f'Gap limit: choose a whole number of months from 0 to {MAXIMUM}.')

    def text(self):
        return f'Gaps of up to {self.consecutive} missing months in a row are filled by linear interpolation.'


def load(repo):
    # Lightweight read-only fixture repositories have no settings store.
    if not hasattr(repo, 'engine'):
        return GapPolicy()
    saved = automation.load(repo, KEY)
    value = saved.get('consecutive', GapPolicy.consecutive)
    try:
        return GapPolicy(min(MAXIMUM, max(0, int(value))))
    except (TypeError, ValueError):
        return GapPolicy()


def save(repo, data):
    try:
        policy = GapPolicy(int(data['consecutive']))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f'Enter a gap limit from 0 to {MAXIMUM} months.') from exc
    automation.save(repo, KEY, asdict(policy))
    return policy
