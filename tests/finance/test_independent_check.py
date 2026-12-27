# /tests/finance/test_independent_check.py
# Every month of a comparison, recomputed separately in exact decimal arithmetic from the report's rules (FR-CALC-01 to FR-CALC-04,
# Table 13); nothing here imports the program's formulas. Each month's loan, costs, investments and both paths' wealth must agree.
from decimal import Decimal as D, getcontext
import pytest
from marketmirror.finance.simulation import simulate

getcontext().prec = 40
TOL = D('0.000001')


def months(n, home_growth, rent_growth, stock, cpi_growth, rate):
    rows = [{'month': '2020-01', 'home': 500_000., 'rent': 2_500., 'stock': 0., 'cpi': 300., 'rate': rate}]
    for i in range(1, n + 1):
        y, m = divmod(i, 12)
        rows.append({'month': f'{2020 + y}-{m + 1:02d}', 'home': 500_000 * (1 + home_growth) ** i, 'rent': 2_500 * (1 + rent_growth) ** i,
                     'stock': stock * (1 if i % 3 else -0.5), 'cpi': 300 * (1 + cpi_growth) ** i, 'rate': rate})
    return rows


def independent(rows, cash, loan, term, closing, selling, tax, maintenance, insurance, renter_insurance, pmi, pmi_below, va_fee):
    """The report's rules, written out plainly in decimals."""
    d = lambda x: D(repr(x))
    price, rate, rent0 = d(rows[0]['home']), d(rows[0]['rate']), d(rows[0]['rent'])
    closing_cost = price * d(closing)
    minimum_down = price * (D('0.03') if loan == 'conventional' else D(0))
    down = max(min(max(D(0), d(cash) - closing_cost), price), minimum_down)
    base = price - down
    fee = base * d(va_fee) if loan == 'va' else D(0)
    principal = base + fee
    monthly_mi = principal * d(pmi) / 12 if loan == 'conventional' and down / price < d(pmi_below) else D(0)
    r = rate / 1200
    n = term * 12
    pay = principal * r / (1 - (1 + r) ** -n)               # FR-CALC-01: fixed monthly payment
    balance, buyer, renter = principal, d(cash) - closing_cost - down, d(cash)
    assessed, scale, rent = price, D(1), rent0
    mi_on, out = True, []
    for i, row in enumerate(rows[1:], 1):
        if i > 1 and (i - 1) % 12 == 0:
            ratio = d(rows[i - 1]['cpi']) / d(rows[i - 13]['cpi'])
            assessed *= 1 + min(D('0.02'), ratio - 1)         # Proposition 13: assessed value rises at most 2% a year
            scale *= ratio                                    # yearly costs follow inflation
            rent = rent0 * d(rows[i - 1]['rent']) / d(rows[0]['rent'])
        interest = balance * r
        paid = min(pay, balance + interest)
        balance = max(D(0), balance + interest - paid)
        if loan == 'conventional' and (balance <= price * D('0.78') or i > term * 6):
            mi_on = False                                     # FR-CALC-03: PMI ends at 78%, or the month after the loan's midpoint
        mi = monthly_mi if mi_on else D(0)
        owner = paid + assessed * d(tax) / 12 + (d(insurance) + price * d(maintenance)) * scale / 12 + mi
        renting = rent + d(renter_insurance) * scale / 12
        s = d(row['stock'])
        buyer = buyer + (buyer * s if buyer > 0 else 0) + max(D(0), renting - owner)   # the cheaper path invests the difference
        renter = renter + (renter * s if renter > 0 else 0) + max(D(0), owner - renting)
        home = price * d(row['home']) / d(rows[0]['home'])
        out.append({'loan': balance, 'owner_cost': owner, 'rent_cost': renting, 'buy': home * (1 - d(selling)) - balance + buyer, 'rent': renter,
                    'mortgage_insurance': mi})
    return out, pay, closing_cost, down


@pytest.mark.parametrize('loan,cash,term,rate', [('conventional', 60_000, 30, 6.5), ('conventional', 150_000, 15, 4.25), ('va', 20_000, 30, 7.0)])
def test_every_month_matches_an_independent_decimal_calculation(loan, cash, term, rate):
    rows = months(72, .004, .003, .006, .0025, rate)
    terms = dict(closing=.03, selling=.06, tax=.012, maintenance=.01, insurance=1800, renter_insurance=240)
    result = simulate(rows, cash, loan, term, **terms)
    mine, pay, closing_cost, down = independent(rows, cash, loan, term, pmi=.005, pmi_below=.2, va_fee=.0215 if cash - 15_000 < 25_000 else .0125, **terms)
    assert abs(D(repr(result['mortgage_payment'])) - pay) < TOL
    assert abs(D(repr(result['closing_cost'])) - closing_cost) < TOL and abs(D(repr(result['down_payment'])) - down) < TOL
    for n, (app, check) in enumerate(zip(result['monthly'], mine), 1):
        for key in ('loan', 'owner_cost', 'rent_cost', 'buy', 'rent', 'mortgage_insurance'):
            assert abs(D(repr(app[key])) - check[key]) < D('0.0001'), f'month {n} {key}: program {app[key]} vs independent {check[key]}'


def test_a_hand_worked_month_one():
    """One month worked by hand: $400,000 home, 20% down after $12,000 closing, 6% for 30 years."""
    rows = [{'month': '2020-01', 'home': 400_000., 'rent': 2_000., 'stock': 0., 'cpi': 300., 'rate': 6.0},
            {'month': '2020-02', 'home': 400_000., 'rent': 2_000., 'stock': 0., 'cpi': 300., 'rate': 6.0}]
    result = simulate(rows, 92_000, 'conventional', 30, closing=.03, selling=.06, tax=.012, maintenance=.01, insurance=1800, renter_insurance=240)
    month = result['monthly'][0]
    # Loan 320,000 at 0.5% a month for 360 months: payment 1,918.56 (standard amortization table).
    assert round(result['mortgage_payment'], 2) == 1918.56
    # Interest 1,600.00; principal 318.56; tax 400.00; upkeep and insurance (1,800 + 4,000) / 12 = 483.33; no PMI at 20% down.
    assert round(month['interest_paid'], 2) == 1600.00 and round(month['principal_paid'], 2) == 318.56
    assert round(month['property_tax'], 2) == 400.00 and round(month['upkeep_insurance'], 2) == 483.33 and month['mortgage_insurance'] == 0
    # Exact payment 1,918.5617 (shown rounded as 1,918.56): owning costs 1,918.5617 + 400 + 483.3333 = 2,801.8950.
    assert month['owner_cost'] == pytest.approx(2801.8950, abs=.0001) and round(month['rent_cost'], 2) == 2020.00
    # The renter invests the 781.89 difference; the buyer's equity is 400,000 less 6% selling cost less the 319,681.44 balance.
    assert month['renter_contribution'] == pytest.approx(781.8950, abs=.0001) and round(month['loan'], 2) == 319681.44
    assert month['buy'] == pytest.approx(400_000 * .94 - month['loan']) and month['rent'] == pytest.approx(92_000 + 781.8950, abs=.0001)


def test_pmi_is_paid_through_the_loan_midpoint_and_stops_the_month_after():
    # At 15% the balance is still above 78% of the price at the midpoint, so the midpoint rule ends PMI: paid in month 180, not in 181.
    rows = [{'month': f'{2000 + i // 12}-{i % 12 + 1:02d}', 'home': 400_000., 'rent': 2_000., 'stock': 0., 'cpi': 300., 'rate': 15.0} for i in range(186)]
    result = simulate(rows, 400_000 * .06, 'conventional', 30, closing=.03, selling=.06, tax=.012, maintenance=.01, insurance=1800, renter_insurance=240)
    months = result['monthly']
    assert months[179]['loan'] > 400_000 * .78 and months[179]['mortgage_insurance'] > 0 and months[180]['mortgage_insurance'] == 0


def test_a_downturn_is_a_year_that_ended_lower():
    from marketmirror.finance.comparison import has_downturn
    rising = {f'2020-{m:02d}': 100 + m for m in range(1, 13)} | {f'2021-{m:02d}': 113 + m for m in range(1, 13)}
    assert not has_downturn(rising) and not has_downturn({})
    assert has_downturn(dict(rising, **{'2021-06': 100.0}))
