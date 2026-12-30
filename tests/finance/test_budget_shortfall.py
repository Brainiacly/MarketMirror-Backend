# /tests/finance/test_budget_shortfall.py
"""Monthly budget: a balance below zero is borrowed money, charged that month's 30-year mortgage rate (Table 13)."""
import pytest
from marketmirror.finance.simulation import simulate


def rows(n=13, rate=6.0, borrow=None, stock=0.01):
    out = []
    for i in range(n):
        r = dict(month=f'2020-{i % 12 + 1:02d}' if i < 12 else '2021-01', home=500000.0, rent=4000.0, stock=stock, cpi=100.0, rate=rate)
        if borrow is not None:
            r['borrow_rate'] = borrow
        out.append(r)
    return out


def test_a_shortfall_is_charged_the_months_borrowing_rate():
    tight = simulate(rows(borrow=7.2), 200000, monthly_budget=1000, budget_growth=0)
    first, second = tight['monthly'][0], tight['monthly'][1]
    assert first['renter_opening'] == 200000 and first['renter_gain'] == pytest.approx(2000)
    negative = next(m for m in tight['monthly'] if m['buyer_opening'] < 0)
    assert negative['buyer_gain'] == pytest.approx(negative['buyer_opening'] * 7.2 / 1200) and negative['borrow_rate'] == 7.2
    assert tight['monthly_picture']['buyer_interest_charged'] > 0
    # Without a published rate for the month, the loan's own rate is used; with enough budget nothing is ever charged.
    fallback = simulate(rows(), 200000, monthly_budget=1000, budget_growth=0)
    neg = next(m for m in fallback['monthly'] if m['buyer_opening'] < 0)
    assert neg['buyer_gain'] == pytest.approx(neg['buyer_opening'] * 6.0 / 1200)
    roomy = simulate(rows(borrow=7.2), 200000, monthly_budget=20000, budget_growth=0)
    assert roomy['monthly_picture']['buyer_interest_charged'] == 0 and roomy['monthly_picture']['renter_interest_charged'] == 0
