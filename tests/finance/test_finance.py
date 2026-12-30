# /tests/finance/test_finance.py
import pytest
from marketmirror.finance.loans import payment,strategy
from marketmirror.finance.simulation import simulate

def rows(years=2,home=300000,rent=1800,stock=.005,rate=5):
    return [dict(month=f'{2020+i//12:04}-{i%12+1:02}',home=home*(1.002**i),rent=rent*(1.002**i),rate=rate,cpi=100*(1.002**i),stock=stock) for i in range(years*12+1)]

def test_payment():
    assert payment(100000,0,120)==pytest.approx(833.333333)
    assert payment(300000,6,360)==pytest.approx(1798.651575)
    assert payment(0,6,360)==0
@pytest.mark.parametrize('kind,down,fee', [('conventional',.1,0),('fha',.05,.0175),('va',0,.0215),('va',.05,.015),('va',.1,.0125)])
def test_loan(kind,down,fee):
    l=strategy(kind).build(100000,100000*down,30)
    assert l.upfront_fee==pytest.approx(100000*(1-down)*fee)
    assert l.insurance(1,[0.])==0
    assert l.insurance(361,[100000.]*360)==0
@pytest.mark.parametrize('kind', ['conventional','fha','va'])
@pytest.mark.parametrize('term',[15,30])
def test_simulation(kind,term):
    r=simulate(rows(),70000,kind,term)
    assert len(r['yearly'])==2
    assert r['final']['buy']==pytest.approx(r['final']['equity']+r['final']['buyer_investment'])
    assert r['final']['equity']==pytest.approx(r['final']['home']*.94-r['final']['loan'])
    assert r['final']['home_equity']==pytest.approx(r['final']['home']-r['final']['loan'])
    assert r['final']['selling_cost']==pytest.approx(r['final']['home']*.06)
    assert r['down_payment']==61000
@pytest.mark.parametrize('cash',[0,5000])
def test_insufficient_cash(cash):
    # Too little cash still runs in the calculation (the API refuses it first): the buyer starts owing the shortfall, and that debt earns
    # no stock return; it is charged the month's borrowing rate instead, like any balance below zero.
    r=simulate(rows(),cash)
    assert r['initial_shortfall']>0 and r['underfunded'] and r['initial_buyer_investment']==pytest.approx(-r['initial_shortfall'])
    first=r['monthly'][0]
    assert first['buyer_gain']==pytest.approx(first['buyer_opening']*first['borrow_rate']/1200) and first['buyer_gain']<0
def test_invalid():
    with pytest.raises(ValueError):simulate(rows()[:1],20000)
    with pytest.raises(ValueError):simulate(rows(),50000,closing=1)
    with pytest.raises(ValueError):simulate(rows(),50000,price_override=-1)
def test_equal_spending():
    a=rows(1,home=120000,rent=1000,stock=0,rate=0)
    r=simulate(a,120000,closing=0,selling=0,tax=0,maintenance=0,insurance=0,renter_insurance=0)
    assert r['final']['buyer_investment']==12000 and r['final']['rent']==120000
    r=simulate(a,0,'va',15,closing=0,selling=0,tax=.12,maintenance=0,insurance=0,renter_insurance=0)
    assert r['final']['rent']>0 and r['final']['buyer_investment']==0


def test_monthly_spending_and_wealth_report():
    data=rows(1,home=120000,rent=1000,stock=0,rate=0)
    data[2]['label']='Estimated';data[5]['label']='Forecast'
    result=simulate(data,120000,closing=0,selling=0,tax=0,maintenance=0,insurance=0,renter_insurance=0)
    monthly=result['monthly'];assert len(monthly)==12
    assert monthly[-1]==result['final']
    assert monthly[0]['label']=='Calculated' and monthly[1]['label']=='Estimated' and monthly[4]['label']=='Forecast'
    for row in monthly:
        assert row['owner_cost']+row['owner_contribution']==pytest.approx(row['shared_spending'])
        assert row['rent_cost']+row['renter_contribution']==pytest.approx(row['shared_spending'])
        assert row['wealth_difference']==pytest.approx(row['buy']-row['rent'])
        assert row['expense_difference']==pytest.approx(row['owner_cost']-row['rent_cost'])


def test_down_payment_is_cash_after_closing_and_equal_spending():
    r=simulate(rows(1,home=120000,rent=1000,stock=0,rate=0),30000,closing=0,selling=0,tax=0,maintenance=0,insurance=0,renter_insurance=0)
    assert r['down_payment']==30000
    assert r['monthly'][0]['owner_contribution']>0
    assert r['monthly'][0]['renter_contribution']==0
    assert r['monthly'][0]['owner_cost']+r['monthly'][0]['owner_contribution']==pytest.approx(r['monthly'][0]['rent_cost'])
    assert simulate(rows(1),1000)['initial_shortfall']>0

def test_shorter_stay_ends_both_paths():
    r=simulate(rows(2),80000,years_in_home=1)
    assert len(r['yearly'])==1 and len(r['monthly'])==12
    assert r['final']['home']>0


def test_partial_year_final_and_annual_rows():
    r=simulate(rows(2)[:19],80000)
    assert len(r['monthly'])==18 and len(r['yearly'])==2
    assert r['final']==r['monthly'][-1]==r['yearly'][-1]
    assert r['final']['month']=='2021-07'
    r=simulate(rows(1)[:2],80000)
    assert len(r['monthly'])==1 and r['final']==r['monthly'][0]




def test_fha_rates_follow_hud_2023():
    from marketmirror.finance.loans import fha_annual_rate
    assert fha_annual_rate(500000,.965,30)==(.0055,360)
    assert fha_annual_rate(500000,.95,30)==(.0050,360)
    assert fha_annual_rate(500000,.90,30)==(.0050,132)
    assert fha_annual_rate(800000,.965,30)==(.0075,360)
    assert fha_annual_rate(800000,.90,30)==(.0070,132)
    assert fha_annual_rate(500000,.965,15)==(.0040,180)
    assert fha_annual_rate(500000,.90,15)==(.0015,132)
    assert fha_annual_rate(800000,.78,15)==(.0015,132)
    assert fha_annual_rate(800000,.85,15)==(.0040,132)
    assert fha_annual_rate(800000,.95,15)==(.0065,180)


def test_mortgage_insurance_basis():
    from marketmirror.finance.loans import schedule
    conventional=strategy('conventional').build(100000,10000,30)
    s=schedule(conventional.principal,6,360)
    assert conventional.insurance(1,s)==pytest.approx(90000*.005/12)
    assert conventional.insurance(120,s)==pytest.approx(90000*.005/12)
    fha=strategy('fha').build(100000,3500,30)
    s=schedule(fha.principal,6,360)
    assert fha.insurance(13,s)==pytest.approx(sum(s[12:24])/12*.0055/12)
    assert fha.insurance(13,s)==fha.insurance(24,s)


def test_low_cash_warning_and_block():
    from marketmirror.finance.simulation import cash_check
    ok=cash_check(80000,300000,300000,.03)
    assert ok['warning'] is None and ok['blocked'] is None and ok['needed']==18000
    warned=cash_check(50000,300000,300000,.03)
    assert warned['warning'] and not warned['blocked']
    assert cash_check(59000,300000,300000,.03)['warning'] is None
    blocked=cash_check(15000,300000,300000,.03)
    assert blocked['needed']==18000 and blocked['down']==9000 and blocked['closing']==9000
    assert 'at least $18,000' in blocked['blocked'] and '$3,000 short' in blocked['blocked'] and blocked['warning'] is None
    assert cash_check(18000,300000,300000,.03)['blocked'] is None
    assert cash_check(9000,300000,300000,.03,'va')['blocked'] is None and cash_check(8999,300000,300000,.03,'va')['blocked']
    fha=cash_check(19500,300000,300000,.03,'fha')
    assert fha['down']==10500 and fha['needed']==19500 and fha['blocked'] is None


def test_monthly_picture_adds_up():
    r=simulate(rows(),100000)
    p=r['monthly_picture'];last=r['final']
    assert p['renter_start']+p['renter_added']+p['renter_growth']==pytest.approx(last['rent'])
    assert p['buyer_start']+p['buyer_added']+p['buyer_growth']==pytest.approx(last['buyer_investment'])
    assert p['average_owner_cost']==pytest.approx(r['buy_spend']/p['months']) and p['budget'] is None


def test_monthly_budget_spends_the_same_budget_and_can_go_negative():
    base=simulate(rows(),100000)
    tight=simulate(rows(),100000,monthly_budget=100)
    m=tight['monthly'][0]
    assert m['shared_spending']==pytest.approx(100) and m['renter_contribution']==pytest.approx(100-m['rent_cost'])
    assert m['owner_contribution']==pytest.approx(100-m['owner_cost'])
    assert tight['final']['rent']<base['final']['rent'] and tight['monthly_picture']['short_months_renter']>0
    roomy=simulate(rows(),100000,monthly_budget=1_000_000)
    assert roomy['final']['rent']>base['final']['rent'] and roomy['monthly_picture']['short_months_buyer']==0


def test_budget_can_grow_by_a_set_percent_or_stay_the_same():
    flat=simulate(rows(),100000,monthly_budget=3000,budget_growth=0)
    up=simulate(rows(),100000,monthly_budget=3000,budget_growth=3)
    assert all(m['shared_spending']==pytest.approx(3000) for m in flat['monthly'])
    assert up['monthly'][12]['shared_spending']==pytest.approx(3090) and up['monthly'][0]['shared_spending']==pytest.approx(3000)



def test_owning_cost_parts_add_up():
    r=simulate(rows(24),100000)
    for m in r['monthly']:
        assert m['interest_paid']+m['principal_paid']+m['property_tax']+m['upkeep_insurance']+m['mortgage_insurance']==pytest.approx(m['owner_cost'])


def test_one_estimated_month_does_not_mark_later_months_estimated():
    rows = [dict(month=f'2020-{m:02d}', home=100 + m, rent=10, cpi=100 + m / 10, stock=.005, rate=6, label='Historical')
            for m in range(1, 13)] + [dict(month=f'2021-{m:02d}', home=113 + m, rent=10.5, cpi=101.3 + m / 10, stock=.005,
                                          rate=6, label='Historical') for m in range(1, 13)]
    rows[3]['label'] = 'Estimated'
    result = simulate(rows, 100000, 'conventional', 30)
    labels = [m['label'] for m in result['monthly']]
    assert labels[2] == 'Estimated'
    assert labels[3:] == ['Calculated'] * len(labels[3:])


def test_simulation_refuses_bad_markets_and_a_stay_longer_than_the_period():
    from marketmirror.finance.simulation import cash_check
    bad = rows()
    bad[3] = dict(bad[3], stock=-1.5)
    with pytest.raises(ValueError, match='Invalid market observation'):
        simulate(bad, 70000)
    with pytest.raises(ValueError, match='within comparison period'):
        simulate(rows(), 70000, years_in_home=99)
    with pytest.raises(ValueError, match='Nonfinite'):
        simulate(rows(stock=1e200), 70000)
    assert cash_check(1e6, 0, 300000, .03)['warning'] is None, 'no lowest price: no warning'
