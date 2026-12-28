# /tests/finance/test_plain_story_edges.py
"""In plain words: a tie, a lead that changes hands, equal monthly costs, a budget with no shortfall, a loan fee and no inflation figures."""
from marketmirror.finance.plain_story import story


def row(month, diff, owner, rent, renter_in=0, owner_in=0, mi=0.0):
    return {'month': month, 'wealth_difference': diff, 'owner_cost': owner, 'rent_cost': rent, 'buy': 100 + diff, 'rent': 100,
            'renter_contribution': renter_in, 'owner_contribution': owner_in, 'mortgage_insurance': mi, 'home': 500.0,
            'interest_paid': 10.0, 'principal_paid': 5.0, 'property_tax': 3.0, 'upkeep_insurance': 2.0, 'market_provenance': {}}


def result(rows, **extra):
    final = dict(rows[-1], buy=200.0, rent=200.4, home=520.0, loan=300.0, selling_cost=30.0, buyer_investment=10.0)
    return {'monthly': rows, 'final': final, 'scenario': {'cash': 1000, 'loan': 'fha', 'term': 30}, 'home_price': 500.0, 'loan_amount': 400.0,
            'down_payment': 100.0, 'closing_cost': 10.0, **extra}


def test_nothing_to_tell_without_months():
    assert story({'monthly': []}) == []


def test_a_tie_a_lead_that_changes_hands_and_odd_months():
    rows = [row('2020-01', 5, 100, 100, renter_in=0, owner_in=1), row('2020-02', -5, 120, 100, renter_in=20), row('2020-03', 5, 130, 100, renter_in=30)]
    text = {s['title']: s['text'] for s in story(result(rows, upfront_fee=4.0, monthly_picture={'budget': 500}))}
    assert 'both paths ended up with about the same amount' in text['The bottom line']
    assert 'changed hands twice' in text['Who had more wealth, and when'] and 'This is common' not in text['Who had more wealth, and when']
    assert 'they cost the same' in text['Who paid less each month'] and 'For example, in March 2020' in text['Who paid less each month']
    assert 'owning cost more than the budget' not in text['Where the monthly money went']
    assert 'up-front fee' in text['Costs that are easy to forget'] and 'Inflation' not in text


def test_without_a_budget_owning_need_not_become_cheaper():
    rows = [row('2020-01', -5, 120, 100, renter_in=0, owner_in=3), row('2020-02', -5, 120, 100, renter_in=20)]
    text = {s['title']: s['text'] for s in story(result(rows))}
    assert 'owning became the cheaper path' not in text['Where the monthly money went']
