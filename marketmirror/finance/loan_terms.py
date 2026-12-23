# /marketmirror/finance/loan_terms.py
"""Loan terms visitors may choose: fixed terms from 5 to 50 years in 5-year steps, all ten offered by default.

Freddie Mac publishes 15- and 30-year rates; every other term uses a rate calculated from those two and labeled Calculated.
"""
from marketmirror.operations import automation

KEY = 'loan_terms'
LOWEST, HIGHEST, STEP = 5, 50, 5
DEFAULT = tuple(range(LOWEST, HIGHEST + 1, STEP))
PUBLISHED = (15, 30)
MOST = len(DEFAULT)


def allowed(term):
    return LOWEST <= term <= HIGHEST and term % STEP == 0


def offered(repo):
    """The terms visitors see, shortest first."""
    saved = (automation.load(repo, KEY) or {}).get('offered') if hasattr(repo, 'engine') else None
    try:
        terms = sorted({int(t) for t in saved}) if saved else list(DEFAULT)
    except (TypeError, ValueError):
        return list(DEFAULT)
    return [t for t in terms if allowed(t)] or list(DEFAULT)


def published(term):
    return int(term) in PUBLISHED


def parse(text):
    """Read "15, 30" or "10 15 20 30" into a sorted list; refuse anything that is not a 5-year step from 5 to 50 years."""
    parts = [p for p in str(text or '').replace(',', ' ').split() if p]
    if not parts:
        raise ValueError('Offer at least one loan term.')
    terms = set()
    for p in parts:
        try:
            t = int(p)
        except ValueError:
            raise ValueError(f'"{p}" is not a whole number of years.') from None
        if not allowed(t):
            raise ValueError(f'Loan terms must be {LOWEST} to {HIGHEST} years in {STEP}-year steps ({", ".join(str(x) for x in DEFAULT)}).')
        terms.add(t)
    return sorted(terms)


def save(repo, text):
    terms = parse(text)
    automation.save(repo, KEY, {'offered': terms})
    return terms


def check(repo, term):
    """Raise ValueError when a visitor asks for a term that is not offered."""
    terms = offered(repo)
    if int(term) not in terms:
        raise ValueError('Choose a loan term of ' + ', '.join(str(t) for t in terms[:-1]) + (' or ' if len(terms) > 1 else '') + f'{terms[-1]} years.')
