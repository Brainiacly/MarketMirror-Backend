# /marketmirror/finance/simulation.py
from math import isfinite
from marketmirror.finance.loans import strategy, payment, schedule as loan_schedule


def simulate(rows, cash, loan_type='conventional', term=30, closing=.03,
             selling=.06, tax=.012, maintenance=.01, insurance=1800,
             renter_insurance=240, price_override=None, rent_override=None,
             rate_override=None, years_in_home=None, monthly_budget=None, budget_growth=None):
    # The starting observation sets the reference values for every later month.
    if len(rows) < 2:
        raise ValueError('At least one month plus the starting observation is required')
    if any(not all(isfinite(row[key]) and row[key] > 0 for key in ('home', 'rent', 'cpi'))
           or not isfinite(row['stock']) or row['stock'] <= -1 for row in rows):
        raise ValueError('Invalid market observation: positive levels and fractional stock return above -1 required')
    start = rows[0]
    price = price_override if price_override is not None else start['home']
    rate = rate_override if rate_override is not None else start['rate']
    rent = rent_override if rent_override is not None else start['rent']
    assumptions = [price, rate, rent, cash, closing, selling, tax, maintenance, insurance, renter_insurance]
    if (not all(isfinite(value) and value >= 0 for value in assumptions)
            or price <= 0 or rent <= 0 or closing >= 1 or selling >= 1):
        raise ValueError('Invalid financial assumption')

    # Closing costs and the required down payment determine the initial cash shortfall.
    closing_cost = price * closing
    minimum_down = price * strategy(loan_type).build(price, 0, term).minimum_down
    available = max(0, cash - closing_cost)
    # The cash left after closing costs is the down payment (Shared Money Rules).
    requested = min(available, price)
    down = max(requested, minimum_down)
    # Not enough cash is allowed (team decision): the buyer starts owing the difference.
    initial_shortfall = max(0, down + closing_cost - cash)
    if years_in_home is not None:
        if not 1 <= years_in_home <= (len(rows) - 1) // 12:
            raise ValueError('Years in home must be within comparison period')
        rows = rows[:years_in_home * 12 + 1]

    # Both paths begin with the same cash before the purchase expenses are deducted.
    loan = strategy(loan_type).build(price, max(0, down), term)
    balance = loan.principal
    monthly_payment = payment(balance, rate, term * 12)
    # Scheduled balances (payments current) set the mortgage insurance basis and termination.
    scheduled = loan_schedule(balance, rate, term * 12, monthly_payment)
    buyer = cash - closing_cost - down
    renter = cash
    assessed = price
    inflation_scale = 1.
    buy_spend = rent_spend = interest_total = 0.
    mortgage_insurance_active = True
    yearly = []
    monthly_rows = []
    used_forecast = start.get('label') == 'Forecast'

    for month_number, row in enumerate(rows[1:], 1):
        # Adjust annual expenses using the CPI ratio and rent index at each anniversary.
        if month_number > 1 and (month_number - 1) % 12 == 0:
            annual_cpi_ratio = rows[month_number - 1]['cpi'] / rows[month_number - 13]['cpi']
            assessed *= 1 + min(.02, annual_cpi_ratio - 1)
            inflation_scale *= annual_cpi_ratio
            starting_rent = rent_override if rent_override is not None else start['rent']
            rent = starting_rent * rows[month_number - 1]['rent'] / start['rent']

        # Convert the annual percentage rate to a monthly fraction and reduce the loan balance.
        interest = balance * rate / 1200
        paid = min(monthly_payment, balance + interest)
        balance = max(0, balance + interest - paid)
        # FR-CALC-03: conventional PMI ends when the scheduled balance reaches 78% of the original value, or at the midpoint: the month after
        # the middle of the loan (a 30-year loan pays PMI through month 180, none from month 181; CFPB, 2026).
        if loan_type == 'conventional' and (balance <= price * .78 or month_number > term * 6):
            mortgage_insurance_active = False
        mortgage_insurance = loan.insurance(month_number, scheduled) if mortgage_insurance_active else 0

        # Monthly ownership costs include the loan, taxes, upkeep, insurance and mortgage insurance.
        property_tax = assessed * tax / 12
        upkeep_and_insurance = (insurance + price * maintenance) * inflation_scale / 12
        owner_cost = paid + property_tax + upkeep_and_insurance + mortgage_insurance
        rent_cost = rent + renter_insurance * inflation_scale / 12
        buy_spend += owner_cost
        rent_spend += rent_cost
        interest_total += interest

        if monthly_budget is None:
            # Whichever path costs less this month invests the difference to keep spending equal.
            shared_spending = max(owner_cost, rent_cost)
            owner_contribution = max(0, rent_cost - owner_cost)
            renter_contribution = max(0, owner_cost - rent_cost)
        else:
            # Monthly budget (optional): both paths have the same budget for housing and investing, rising with inflation each year.
            growth_scale = inflation_scale if budget_growth is None else (1 + budget_growth / 100) ** ((month_number - 1) // 12)
            shared_spending = monthly_budget * growth_scale
            owner_contribution = shared_spending - owner_cost
            renter_contribution = shared_spending - rent_cost
        buyer_opening, renter_opening = buyer, renter
        # A balance below zero (a monthly budget that housing went over) is borrowed money: it is charged that month's published
        # 30-year mortgage rate (the 15-year rate when the 30-year is missing); real borrowing costs may vary.
        borrow = row.get('borrow_rate', rate)
        buyer_gain = buyer_opening * row['stock'] if buyer_opening > 0 else buyer_opening * borrow / 1200
        renter_gain = renter_opening * row['stock'] if renter_opening > 0 else renter_opening * borrow / 1200
        buyer = buyer_opening + buyer_gain + owner_contribution
        renter = renter_opening + renter_gain + renter_contribution
        if not all(isfinite(value) for value in (buyer, renter, balance)):
            raise ValueError('Nonfinite financial result')

        # Home value follows the market index, and net equity deducts selling costs and the loan.
        used_forecast = used_forecast or row.get('label') == 'Forecast'
        home = price * row['home'] / start['home']
        equity = home * (1 - selling) - balance
        snapshot = dict(
            buyer_opening=buyer_opening, renter_opening=renter_opening, borrow_rate=borrow,
            stock_return=row['stock'], buyer_gain=buyer_gain, renter_gain=renter_gain,
            market_provenance=row.get('provenance', {}), month_data_type=row.get('label', 'Historical'),
            year=(month_number + 11) // 12, month=row['month'], buy=equity + buyer, rent=renter,
            equity=equity, home_equity=home - balance, selling_cost=home * selling, home=home,
            loan=balance, buyer_investment=buyer, owner_cost=owner_cost, rent_cost=rent_cost,
            owner_contribution=owner_contribution, renter_contribution=renter_contribution,
            # Where each month's owning cost went (for the "where the money went" view).
            interest_paid=interest if paid >= interest else paid, principal_paid=max(0, paid - interest),
            property_tax=property_tax, upkeep_insurance=upkeep_and_insurance, mortgage_insurance=mortgage_insurance,
            shared_spending=shared_spending, wealth_difference=equity + buyer - renter,
            expense_difference=owner_cost - rent_cost,
            # Forecast from the first forecast month on; Estimated only for a month whose own market data was filled.
            label='Forecast' if used_forecast else 'Estimated' if row.get('label') == 'Estimated' else 'Calculated',
        )
        monthly_rows.append(snapshot)
        # Keep the final month in the yearly report even if the last year is incomplete.
        if month_number % 12 == 0 or month_number == len(rows) - 1:
            yearly.append(snapshot.copy())

    months = max(1, len(monthly_rows))
    buyer_start = cash - closing_cost - down
    added_buyer = sum(m['owner_contribution'] for m in monthly_rows)
    added_renter = sum(m['renter_contribution'] for m in monthly_rows)
    # The monthly picture: average housing costs, average amounts invested, and how much of each path's investments is money put in versus market growth.
    picture = dict(
        months=len(monthly_rows), budget=monthly_budget, budget_growth=budget_growth,
        last_budget=monthly_rows[-1]['shared_spending'] if monthly_rows and monthly_budget is not None else None,
        average_owner_cost=buy_spend / months, average_rent_cost=rent_spend / months,
        average_owner_invested=added_buyer / months, average_renter_invested=added_renter / months,
        first_owner_cost=monthly_rows[0]['owner_cost'] if monthly_rows else 0, first_rent_cost=monthly_rows[0]['rent_cost'] if monthly_rows else 0,
        last_owner_cost=monthly_rows[-1]['owner_cost'] if monthly_rows else 0, last_rent_cost=monthly_rows[-1]['rent_cost'] if monthly_rows else 0,
        buyer_start=buyer_start, buyer_added=added_buyer, buyer_growth=sum(m['buyer_gain'] for m in monthly_rows),
        renter_start=cash, renter_added=added_renter, renter_growth=sum(m['renter_gain'] for m in monthly_rows),
        short_months_buyer=sum(1 for m in monthly_rows if m['owner_contribution'] < 0),
        short_months_renter=sum(1 for m in monthly_rows if m['renter_contribution'] < 0),
        buyer_interest_charged=-sum(m['buyer_gain'] for m in monthly_rows if m['buyer_opening'] < 0),
        renter_interest_charged=-sum(m['renter_gain'] for m in monthly_rows if m['renter_opening'] < 0),
    )
    return dict(
        monthly_picture=picture,
        initial_renter_investment=cash, initial_buyer_investment=cash - closing_cost - down,
        initial_shortfall=initial_shortfall, requested_down_payment=requested, years_in_home=years_in_home,
        underfunded=bool(initial_shortfall), monthly=monthly_rows, yearly=yearly, final=yearly[-1],
        closing_cost=closing_cost, down_payment=down, upfront_fee=loan.upfront_fee, home_price=price, loan_amount=loan.principal,
        mortgage_payment=monthly_payment, buy_spend=buy_spend, rent_spend=rent_spend, interest=interest_total,
    )




LOW_CASH_MARGIN = 10000


def minimum_cash(price, closing, loan_type='conventional', term=30):
    """FR-CALC-05: the least cash that covers the closing costs and the loan type's minimum down payment for a home price."""
    down = price * strategy(loan_type).build(price, 0, term).minimum_down
    closing_cost = price * closing
    return {'needed': round(down + closing_cost, 2), 'down': round(down, 2), 'closing': round(closing_cost, 2)}


def cash_check(cash, lowest_price, price, closing, loan_type='conventional', term=30):
    """FR-CALC-05 checks run before a comparison. Too little cash for the closing costs and minimum down payment is an input error and
    no comparison runs; the separate low-cash warning (more than the set margin below closing costs and 20% down on the lowest price level)
    lets the visitor continue."""
    from marketmirror.finance import calc_settings
    result = {'warning': None, 'blocked': None, **minimum_cash(price, closing, loan_type, term)}
    if lowest_price and lowest_price > 0:
        target = lowest_price * closing + lowest_price * .2
        if cash < target - calc_settings.value('low_cash_margin'):
            result['warning'] = (f'Your starting cash is ${target - cash:,.0f} below the closing costs and 20% down payment '
                                 f'(${target:,.0f}) for the lowest available home price level. You can continue; '
                                 'the comparison remains valid, but a smaller down payment adds mortgage insurance and borrowing costs.')
    if cash < result['needed']:
        result['blocked'] = (f'Total available cash must be at least ${result["needed"]:,.0f} for this home and loan type: ${result["down"]:,.0f} minimum down payment '
                             f'plus ${result["closing"]:,.0f} closing costs. ${cash:,.0f} is ${result["needed"] - cash:,.0f} short, so a reliable comparison cannot be completed. '
                             'Enter more cash, or choose a lower price level or a different loan type.')
        result['warning'] = None
    return result
