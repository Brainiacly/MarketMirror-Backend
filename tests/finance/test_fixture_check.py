# /tests/finance/test_fixture_check.py
"""The team's check fixture: 200,000 at 6% for 360 months pays 1,199.10 a month, and the first month's interest is 1,000.00."""
from marketmirror.finance.loans import payment, schedule
from marketmirror.web.report_pdf import cents, money


def test_the_fixture_payment_and_first_interest_to_the_cent():
    monthly = payment(200000, 6, 360)
    assert round(monthly, 2) == 1199.10 and abs(monthly - 1199.1010503055) < 1e-9
    balances = schedule(200000, 6, 360)
    assert round(balances[0] * 6 / 1200, 2) == 1000.00, 'first month interest'
    assert round(balances[0] - balances[1], 2) == 199.10, 'first month principal'
    assert abs(balances[-1] - monthly / (1 + 6 / 1200)) < 1e-6, 'the last payment clears the loan'


def test_the_pdf_shows_the_payment_to_the_cent_and_totals_to_the_dollar():
    assert cents(payment(200000, 6, 360)) == '$1,199.10' and money(1199.1010503) == '$1,199'
