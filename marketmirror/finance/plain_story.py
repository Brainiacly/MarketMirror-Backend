"""/marketmirror/finance/plain_story.py — "In plain words": the comparison explained for anyone, about an 8th-grade reading level."""
from datetime import date

SOURCES = {
    'home': ('Home values', 'the Zillow Home Value Index for San Diego'),
    'rent': ('Rents', 'the Zillow Observed Rent Index for San Diego'),
    'stock': ('Stock returns', 'the total return of the U.S. stock market (S&P 500 with dividends), from Robert Shiller of Yale University'),
    'cpi': ('Inflation', 'the Consumer Price Index from the U.S. Bureau of Labor Statistics, through FRED'),
    'rate': ('Mortgage rates', "Freddie Mac's weekly mortgage rate survey, through FRED"),
}
LOANS = {'conventional': 'conventional', 'fha': 'FHA', 'va': 'VA'}
ONE = {'home': 'The home value', 'rent': 'The rent', 'stock': 'The stock return', 'cpi': 'Inflation'}
# How a missing value was filled, in everyday words (the method names come from finance/extend.py and the data pipeline).
METHODS = {'mean rent-to-home-value ratio': 'from home values, using the usual ratio of rent to home value in the years that do have rent data',
           'estimated backward from the compound growth of the first ten years of data': 'by running the growth of the first ten years of data backward',
           'estimated backward from the average of the first ten years of data': 'from the average of the first ten years of data'}
# Which method made a forecast, in everyday words. Only an LSTM forecast is "our model"; a baseline or an assumption is named as what it is.
FORECAST_METHODS = {'lstm': 'from our LSTM forecast model',
                    'statistical': 'from a simple statistical baseline that follows the recent trend (the method that passed testing for this series)',
                    'blend': 'from a mix of our LSTM forecast model and a simple statistical baseline',
                    'ten-year published cpi average assumption': 'from an assumption that inflation keeps its ten-year published average',
                    'last published rate assumption': 'from the last published rate, held steady'}


def forecast_words(method):
    """How a forecast was made, for a sentence: 'from a simple statistical baseline ...', or '' when the method is not known."""
    return FORECAST_METHODS.get(str(method or '').strip().lower(), '')


def money(n):
    n = float(n or 0)
    return ('-' if n < 0 else '') + f'${abs(n):,.0f}'


def month_name(m):
    y, mo = (int(x) for x in str(m).split('-')[:2])
    return date(y, mo, 1).strftime('%B %Y')


def plural(n, word):
    return f'{n:,} {word}' + ('' if n == 1 else 's')


def span_of(months):
    """'for March 2020' for one month, 'for 3 months (March 2020 to May 2020)' for several."""
    return f'for {month_name(months[0])}' if len(months) == 1 else f'for {plural(len(months), "month")} ({month_name(months[0])} to {month_name(months[-1])})'


def _runs(months, ahead):
    """Stretches of months in which the same path was ahead: [(path, first month, last month, count)]."""
    out = []
    for m, a in zip(months, ahead):
        if out and out[-1][0] == a:
            out[-1] = (a, out[-1][1], m, out[-1][3] + 1)
        else:
            out.append((a, m, m, 1))
    return out


def story(result):
    """A list of {'title', 'text'} sections."""
    rows = result.get('monthly') or []
    if not rows:
        return []
    final, picture, scenario = result['final'], result.get('monthly_picture') or {}, result.get('scenario') or {}
    n = len(rows)
    years = n / 12
    span = f'{plural(n // 12, "year")}' + (f' and {plural(n % 12, "month")}' if n % 12 else '')
    buy, rent = final['buy'], final['rent']
    gap = buy - rent
    winner, loser = ('Buying', 'renting and investing') if gap > 0 else ('Renting and investing', 'buying')
    sections = []

    # 1. The bottom line
    if abs(gap) < 1:
        bottom = f'After {span}, both paths ended up with about the same amount: {money(buy)}.'
    else:
        opened = result.get('comparison_start') or rows[0]['month']
        bottom = (f'After {span} (from the start in {month_name(opened)} to {month_name(rows[-1]["month"])}; the first monthly payment was in '
                  f'{month_name(rows[0]["month"])}), {winner.lower()} came out ahead by '
                  f'{money(abs(gap))}. The buyer would end with {money(buy)}: the home is worth {money(final["home"])}, minus {money(final["loan"])} '
                  f'still owed on the loan and {money(final["selling_cost"])} in selling costs, plus {money(final["buyer_investment"])} in investments. '
                  f'The renter would end with {money(rent)} in investments.')
    sections.append({'title': 'The bottom line', 'text': bottom + ' Both paths started with the same '
                     f'{money(scenario.get("cash"))} and spent the same amount each month. The difference comes from buying instead of renting over these dates and under these assumptions; '
                     'other dates or assumptions can give a different answer.'})

    # 2. Who had more wealth, and when (having more is not the same as paying less that month)
    months = [r['month'] for r in rows]
    ahead = ['buy' if r['wealth_difference'] > 0 else 'rent' for r in rows]
    runs = _runs(months, ahead)
    buy_months = ahead.count('buy')
    lead = []
    lead.append(f'Buying was ahead in {plural(buy_months, "month")} and renting was ahead in {plural(n - buy_months, "month")}. '
                'Ahead means that path had more wealth at the end of the month, counting everything it owned; it says nothing about which path cost less that month.')
    if len(runs) == 1:
        lead.append(f'{"Buying" if runs[0][0] == "buy" else "Renting"} stayed ahead the whole time.')
    else:
        last = runs[-1]
        who = 'Buying' if last[0] == 'buy' else 'Renting'
        times = {1: 'once', 2: 'twice'}.get(len(runs) - 1, f'{len(runs) - 1} times')
        lead.append(f'The lead changed hands {times}. {who} took the lead for good in {month_name(last[1])}.')
        if runs[0][0] == 'rent' and last[0] == 'buy':
            lead.append('This is common: buying starts behind because of the down payment, closing costs and early interest, '
                        'then catches up as the home gains value and the loan is paid down.')
    best_buy = max(rows, key=lambda r: r['wealth_difference'])
    best_rent = min(rows, key=lambda r: r['wealth_difference'])
    if best_buy['wealth_difference'] > 0:
        lead.append(f'Buying\'s biggest lead was {money(best_buy["wealth_difference"])} in {month_name(best_buy["month"])}.')
    if best_rent['wealth_difference'] < 0:
        lead.append(f'Renting\'s biggest lead was {money(-best_rent["wealth_difference"])} in {month_name(best_rent["month"])}.')
    sections.append({'title': 'Who had more wealth, and when', 'text': ' '.join(lead)})

    # 3. Who paid less each month
    costed = [r for r in rows if 'owner_cost' in r and 'rent_cost' in r]
    cheaper_own = sum(1 for r in costed if r['owner_cost'] < r['rent_cost'])
    cheaper_rent = sum(1 for r in costed if r['rent_cost'] < r['owner_cost'])
    paid = [f'Owning cost less than renting in {plural(cheaper_own, "month")} and renting cost less in {plural(cheaper_rent, "month")}.']
    if len(costed) - cheaper_own - cheaper_rent:
        paid.append(f'In {plural(len(costed) - cheaper_own - cheaper_rent, "month")} they cost the same.')
    paid.append('Whichever path paid less that month invested the difference, so both paths always spent the same.')
    mixed = next((r for r in costed if r['wealth_difference'] > 0 and r['owner_cost'] > r['rent_cost'] and 'buy' in r and 'rent' in r), None)
    if mixed:
        paid.append(f'For example, in {month_name(mixed["month"])} buying had more wealth ({money(mixed["buy"])} against {money(mixed["rent"])}) '
                    f'but owning cost more that month ({money(mixed["owner_cost"])} against {money(mixed["rent_cost"])}), so the renter invested about '
                    f'{money(mixed["owner_cost"] - mixed["rent_cost"])}.')
    if costed:
        sections.append({'title': 'Who paid less each month', 'text': ' '.join(paid)})

    # 4. Day one and month one, item by item: nothing paid up front is charged again each month.
    first = rows[0]
    price, borrowed = result.get('home_price'), result.get('loan_amount')
    if price and borrowed is not None and 'owner_cost' in first and 'rent_cost' in first:
        down, closing, fee = result.get('down_payment') or 0, result.get('closing_cost') or 0, result.get('upfront_fee') or 0
        day = [f'On day one the buyer paid {money(down)} as the down payment and {money(closing)} in closing costs, '
               f'{money(down + closing)} in all. The down payment only lowers the loan: a {money(price)} home with {money(down)} down '
               + (f'and a {money(fee)} loan fee added to the loan ' if fee else '') + f'leaves {money(borrowed)} to borrow. '
               'Closing costs are paid once and never again.']
        principal = first.get('principal_paid', 0)
        month = (f'In {month_name(first["month"])}, owning cost {money(first["owner_cost"])}: {money(first["interest_paid"])} interest and '
                 f'{money(principal)} toward the loan (the {money(first["interest_paid"] + principal)} mortgage payment), {money(first["property_tax"])} '
                 f'property tax, {money(first["upkeep_insurance"])} home insurance and upkeep'
                 + (f', and {money(first["mortgage_insurance"])} mortgage insurance' if first.get('mortgage_insurance') else '') + '. '
                 f'Renting cost {money(first["rent_cost"])} (rent and renters insurance). '
                 'Taxes and insurance are counted once, inside these monthly amounts, not again as a separate prepaid charge. '
                 'Selling costs are only taken out of the buyer\'s total at the end, as if the home were sold then.')
        day.append(month)
        sections.append({'title': 'Day one and month one, item by item', 'text': ' '.join(day)})

    # 5. Where the monthly money went
    renter_saved = [r['renter_contribution'] for r in rows if r['renter_contribution'] > 0]
    buyer_saved = [r['owner_contribution'] for r in rows if r['owner_contribution'] > 0]
    text = (f'Owning cost {money(picture.get("average_owner_cost"))} a month on average (mortgage, property tax, insurance, upkeep'
            + (' and mortgage insurance' if any(r['mortgage_insurance'] for r in rows) else '') + f'). '
            f'Renting cost {money(picture.get("average_rent_cost"))} a month on average (rent and renters insurance). ')
    if picture.get('budget'):
        text += (f'Each month both paths had the same budget, starting at {money(picture["budget"])}. Housing was paid first and whatever was left was invested. ')
        short_b, short_r = picture.get('short_months_buyer', 0), picture.get('short_months_renter', 0)
        if short_b or short_r:
            text += (f'In {plural(short_b, "month")} owning cost more than the budget, and in {plural(short_r, "month")} renting did; '
                     'the extra came out of that path\'s investments. ')
    else:
        text += 'Each month, whichever path cost less invested the difference, so both paths spent the same. '
    if renter_saved:
        text += (f'The renter had money left over to invest in {plural(len(renter_saved), "month")}, '
                 f'{money(sum(renter_saved) / len(renter_saved))} a month on average. ')
    if buyer_saved:
        text += (f'The buyer had money left over to invest in {plural(len(buyer_saved), "month")}, '
                 f'{money(sum(buyer_saved) / len(buyer_saved))} a month on average. ')
    if not picture.get('budget') and renter_saved and buyer_saved:
        flip = next((r['month'] for r in rows if r['owner_contribution'] > 0), None)
        if flip and rows[0]['renter_contribution'] > 0:
            text += f'Rent kept rising while the mortgage payment stayed the same, so from {month_name(flip)} owning became the cheaper path. '
    sections.append({'title': 'Where the monthly money went', 'text': text.strip()})

    # 6. What the money grew into
    home_start, home_end = rows[0]['home'], final['home']
    change = (home_end / home_start - 1) * 100 if home_start else 0
    grow = (f'The home went from about {money(home_start)} to {money(home_end)}, '
            + (f'up {change:.0f}%. ' if change >= 0 else f'down {abs(change):.0f}%. ')
            + f'The renter put {money(picture.get("renter_start", 0) + picture.get("renter_added", 0))} into investments, and the stock market added '
            + f'{money(picture.get("renter_growth"))}. The buyer put in {money(picture.get("buyer_start", 0) + picture.get("buyer_added", 0))} '
            + f'and the market added {money(picture.get("buyer_growth"))}.')
    if result.get('initial_renter_investment', 0) > 0 and scenario.get('cash'):
        grow += (f' The renter\'s head start matters: the {money(result["initial_renter_investment"])} the buyer spent up front stayed invested '
                 'for the renter the whole time.')
    sections.append({'title': 'What the money grew into', 'text': grow})

    # 7. Costs that are easy to forget
    interest = sum(r['interest_paid'] for r in rows)
    mi = [r for r in rows if r['mortgage_insurance'] > 0]
    costs = [f'Buying needed {money(result.get("down_payment"))} as a down payment and {money(result.get("closing_cost"))} in closing costs (loan fees, title and other '
             f'charges) on day one.']
    if result.get('upfront_fee'):
        costs.append(f'The {LOANS.get(scenario.get("loan"), "")} loan added an up-front fee of {money(result["upfront_fee"])}.')
    costs.append(f'Over the {span}, {money(interest)} of the mortgage payments went to interest, which does not build any ownership. '
                 f'Property tax added {money(sum(r["property_tax"] for r in rows))}, and insurance and upkeep {money(sum(r["upkeep_insurance"] for r in rows))}.')
    if mi:
        costs.append(f'Mortgage insurance was charged for {plural(len(mi), "month")} ({money(sum(r["mortgage_insurance"] for r in mi))} in total) '
                     'because the down payment was under 20% of the price.' + (f' It stopped after {month_name(mi[-1]["month"])}.' if len(mi) < n else ''))
    costs.append(f'Selling the home at the end would cost about {money(final["selling_cost"])} (agent fees and other selling costs); that is already taken out of the buyer\'s total.')
    sections.append({'title': 'Costs that are easy to forget', 'text': ' '.join(costs)})

    # 8. Inflation
    cpi0 = (rows[0].get('market_provenance') or {}).get('cpi', {}).get('value')
    cpi1 = (final.get('market_provenance') or {}).get('cpi', {}).get('value')
    if cpi0 and cpi1:
        rise = (cpi1 / cpi0 - 1) * 100
        ratio = cpi1 / cpi0
        sections.append({'title': 'Inflation', 'text':
            f'Prices in general rose about {(ratio - 1) * 100:.0f}% over this time, so a dollar at the end buys what about {100 / ratio:.0f} cents '
            'bought at the start. Rent, insurance and upkeep were raised with inflation each year. The amounts on this page are in the dollars of '
            f'their own month, not adjusted for inflation. In start-of-period dollars, the {money(abs(gap))} difference is worth about {money(abs(gap) / ratio)}.'})

    # 9. Where the numbers came from, and what had to be estimated
    used = []
    notes = []
    for key, (label, source) in SOURCES.items():
        used.append(f'{label}: {source}.')
        info = [(r['month'], (r.get('market_provenance') or {}).get(key, {})) for r in rows]
        est = [m for m, p in info if p.get('classification') == 'Estimated']
        fc = [m for m, p in info if p.get('classification') == 'Forecast']
        name = label.lower()
        if key == 'rate':
            p = info[0][1]
            if p.get('classification') == 'Calculated':
                notes.append(f'The mortgage rate for a {scenario.get("term")}-year loan is not published, so it was worked out from that month\'s real 15- and 30-year rates.')
            elif p.get('classification') == 'User-entered':
                notes.append('The mortgage rate is the one you entered.')
            elif p.get('classification') == 'Estimated':
                notes.append(f'We estimated the mortgage rate for {month_name(rows[0]["month"])} because it was not published.')
            elif p.get('classification') == 'Forecast':
                how = forecast_words(p.get('method'))
                notes.append(f'The mortgage rate for {month_name(rows[0]["month"])} is a forecast' + (f' {how}' if how else '') + ', not a published rate.')
            continue
        if est:
            method = next((p.get('method') for m, p in info if p.get('classification') == 'Estimated' and p.get('method')), '')
            # Name the months: "We estimated inflation for October 2025", never a bare count of months used.
            what = ONE[key][0].lower() + ONE[key][1:] if ONE[key].startswith('The ') else ONE[key].lower()
            notes.append(f'We estimated {what} {span_of(est)} because {"it was" if len(est) == 1 else "they were"} not published'
                         + (f'; the estimate was made {METHODS.get(method.lower(), "(" + method.lower() + ")")}' if method else '') + '.')
        if fc:
            how = forecast_words(next((p.get('method') for m, p in info if p.get('classification') == 'Forecast' and p.get('method')), ''))
            notes.append(f'{ONE[key] if len(fc) == 1 else label} {span_of(fc)} {"is a forecast" if len(fc) == 1 else "are forecasts"}'
                         + (f' {how}' if how else '') + ', not real data yet.')
    honest = ' '.join(notes) if notes else 'Every month in this comparison uses real, published numbers.'
    sections.append({'title': 'Where these numbers came from', 'text': ' '.join(used) + ' ' + honest
                     + ' Estimated and forecast months are labeled in every chart and table, and the further a month is from real data, the less certain it is.'})

    # 10. What this leaves out
    sections.append({'title': 'What this does not include', 'text':
        'This is an estimate for learning, not financial advice. It does not include income taxes or taxes on investment gains, the mortgage interest '
        'tax deduction, investment account fees, homeowners association (HOA) fees, moving costs, rental deposits, or major repairs beyond normal upkeep. '
        'It also assumes every payment is made on time and that investments are never sold early.'})
    return sections
