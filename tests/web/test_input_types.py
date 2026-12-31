# /tests/web/test_input_types.py
# Every comparison input must be the right kind of value: numbers where numbers belong, choices from their lists, no text, true/false or infinity.
import pytest
from pydantic import ValidationError
from marketmirror.web.api import Scenario

BASE = dict(city='San Diego, CA', year=2016, cash=80000, years=10)
NUMBERS = ('year', 'cash', 'years', 'start_month', 'duration_months', 'years_in_home', 'term', 'closing', 'selling', 'tax', 'maintenance',
           'insurance', 'renter_insurance', 'price_override', 'rent_override', 'rate_override', 'monthly_budget', 'budget_growth')


@pytest.mark.parametrize('field', NUMBERS)
@pytest.mark.parametrize('bad', ['abc', '', True, False, float('inf'), float('-inf'), 'nan', '5%', '1,000', [1], {'a': 1}])
def test_text_true_false_and_infinity_are_refused_for_every_number(field, bad):
    with pytest.raises(ValidationError):
        Scenario(**dict(BASE, **{field: bad}))


def test_numbers_typed_as_text_are_read_as_numbers():
    s = Scenario(**dict(BASE, cash='80000', years='10', tax='0.012'))
    assert (s.cash, s.years, s.tax) == (80000.0, 10, .012) and isinstance(s.years, int)


@pytest.mark.parametrize('term,ok', [(10, True), (25, True), (30, True), (5, False), (35, False), (50, False), (33, False), (0, False), (12.5, False)])
def test_loan_terms_are_10_to_30_years_in_five_year_steps(term, ok):
    if ok:
        assert Scenario(**dict(BASE, term=term)).term == term
    else:
        with pytest.raises(ValidationError):
            Scenario(**dict(BASE, term=term))


@pytest.mark.parametrize('field,value', [('city', 'Los Angeles, CA'), ('loan', 'jumbo'), ('price_tier', 'top'), ('surprise', 1),
                                         ('years', 0), ('years', 51), ('cash', 0), ('cash', -5), ('tax', .2), ('start_month', 13)])
def test_choices_and_ranges_are_enforced(field, value):
    with pytest.raises(ValidationError):
        Scenario(**dict(BASE, **{field: value}))


@pytest.mark.parametrize('cash,ok', [(100_000_000, True), (100_000_001, False), (1e30, False)])
def test_cash_has_a_sensible_ceiling(cash, ok):
    if ok:
        assert Scenario(**dict(BASE, cash=cash)).cash == cash
    else:
        with pytest.raises(ValidationError):
            Scenario(**dict(BASE, cash=cash))
