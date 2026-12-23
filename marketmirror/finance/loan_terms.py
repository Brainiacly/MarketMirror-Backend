# /marketmirror/finance/loan_terms.py
"""Loan terms visitors may choose. Any whole number of years from 5 to 50 can be offered; 15 and 30 are offered by default.

Rates for terms other than 15 and 30 years are calculated from Freddie Mac's 15- and 30-year rates and labeled that way on Results.
"""
from marketmirror.operations import automation

KEY = 'loan_terms'
DEFAULT = (15, 30)
LOWEST, HIGHEST = 5, 50
MOST = 8


def offered(repo):
    """The terms visitors see, shortest first."""
    saved = (automation.load(repo, KEY) or {}).get('offered') if hasattr(repo, 'engine') else None
    try:
        terms = sorted({int(t) for t in saved}) if saved else list(DEFAULT)
    except (TypeError, ValueError):
        return list(DEFAULT)
    return [t for t in terms if LOWEST <= t <= HIGHEST] or list(DEFAULT)


def parse(text):
    """Read "15, 30" or "10 15 20 30" into a sorted list; refuse anything outside 5 to 50 years."""
    parts = [p for p in str(text or '').replace(',', ' ').split() if p]
    if not parts:
        raise ValueError('Offer at least one loan term.')
    terms = set()
    for p in parts:
        try:
            t = int(p)
        except ValueError:
            raise ValueError(f'"{p}" is not a whole number of years.') from None
        if not LOWEST <= t <= HIGHEST:
            raise ValueError(f'Loan terms must be from {LOWEST} to {HIGHEST} years.')
        terms.add(t)
    if len(terms) > MOST:
        raise ValueError(f'Offer at most {MOST} loan terms so the choice stays readable.')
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
