# /marketmirror/web/report_pdf.py
"""FR-RPT-01..04: downloadable PDF built in memory; never stored and never given a saved URL."""
from io import BytesIO
from xml.sax.saxutils import escape
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter

LABELS = {'closing': 'Closing costs', 'selling': 'Selling costs', 'tax': 'Property tax rate', 'maintenance': 'Annual upkeep',
          'insurance': 'Home insurance', 'renter_insurance': 'Renters insurance'}
NAMES = {'home': 'Home values', 'home_lower': 'Home values (lower)', 'home_upper': 'Home values (upper)', 'rent': 'Rent',
         'rate30': '30-year mortgage rate', 'rate15': '15-year mortgage rate', 'cpi': 'Consumer Price Index',
         'stock': 'Stock returns', 'fhfa': 'FHFA House Price Index'}



MARKS = {'Historical': 'H', 'Estimated': 'E', 'Forecast': 'F'}
KEY = ('How to read the letters: H = published (historical), as in the downloaded file. E = estimated, filled in where no value was published. '
       'F = forecast, not real data yet. Yearly values are calculated from these monthly figures.')
METHOD_NAMES = {'lstm': 'LSTM forecast model', 'statistical': 'statistical baseline (follows the recent trend; the method that passed testing)',
                'blend': 'blend of the LSTM forecast model and the statistical baseline',
                'ten-year published cpi average assumption': 'assumption: inflation keeps its ten-year published average',
                'last published rate assumption': 'assumption: the last published rate is held steady'}
SERIES = (('home', 'Home values'), ('rent', 'Rent'), ('stock', 'Stock returns'), ('cpi', 'Consumer Price Index'), ('rate', 'Mortgage rate'))


def marked(provenance, fmt):
    """One appendix cell: the value and the letter for where it came from, taken from the same label the Data used page shows."""
    value = provenance.get('value')
    if value is None:
        return '—'
    letter = MARKS.get(provenance.get('classification'), '')
    if provenance.get('classification') == 'Forecast' and provenance.get('method') == 'blend':
        letter = 'F (blend)'
    return f'{fmt(value)} {letter}'.strip()

def money(value):
    return f'${value:,.0f}'


def forecast_methods(monthly):
    """Each series that has forecast months, with the method that made them, e.g. ('Rent', 'statistical baseline ...', 'November 2026 to December 2026')."""
    out = []
    for key, name in SERIES:
        months = [(m['month'], (m.get('market_provenance') or {}).get(key) or {}) for m in monthly]
        fc = [(month, p) for month, p in months if p.get('classification') == 'Forecast']
        if not fc:
            continue
        method = next((p.get('method') for _, p in fc if p.get('method')), '')
        words = METHOD_NAMES.get(str(method).strip().lower(), str(method) or 'forecast method not recorded')
        span = fc[0][0] if len(fc) == 1 else f'{fc[0][0]} to {fc[-1][0]}'
        out.append((name, words, span))
    return out


def assumption(key, value):
    return f'{value * 100:.2f}%' if key in ('closing', 'selling', 'tax', 'maintenance') else money(value) + ' per year'


def factors(result):
    """FR-RPT-03: the factors that drove the result and what the comparison leaves out."""
    final, first = result['final'], result['monthly'][0] if result['monthly'] else result['final']
    lines = [
        f"Home value: about {money(final['home'])} at the end, after selling costs of {money(final['selling_cost'])}.",
        f"Mortgage interest paid: {money(result['interest'])}; loan still owed: {money(final['loan'])}.",
        f"Total housing costs: {money(result['buy_spend'])} buying and {money(result['rent_spend'])} renting.",
        f"Investments at the end: {money(final['buyer_investment'])} on the buying path and {money(final['rent'])} on the renting path.",
        'Not included: income and investment taxes, investment account fees, HOA fees, moving costs and rental deposits.',
    ]
    return lines


def render(result):
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    story = []

    def para(text, style='BodyText'):
        story.append(Paragraph(escape(str(text)), styles[style]))

    def table(rows, widths=None):
        t = Table(rows, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e8eef3')), ('GRID', (0, 0), (-1, -1), .3, colors.grey),
                               ('VALIGN', (0, 0), (-1, -1), 'TOP'), ('FONTSIZE', (0, 0), (-1, -1), 9)]))
        story.append(t)
        story.append(Spacer(1, 8))

    scenario = result['scenario']
    para('Market Mirror comparison report', 'Title')
    para(result['summary'], 'Heading3')
    # The answer first: both ending totals and, when the run reaches past the published data, how much of it is forecast.
    table([['', 'Buying', 'Renting and investing'], ['Ending wealth', money(result['final']['buy']), money(result['final']['rent'])]], [170, 150, 150])
    forecast_months = sum(1 for m in (result.get('monthly') or []) if m.get('month_data_type') == 'Forecast')
    if forecast_months:
        para(f'Includes {forecast_months} month{"s" if forecast_months != 1 else ""} of forecasts. Forecasts are estimates based on past data, not guarantees.')
    para('Rounded figures may not add up exactly.')
    # In plain words: the comparison explained for anyone, the same text as on the Results page.
    if result.get('plain_story'):
        para('In plain words', 'Heading2')
        for section in result['plain_story']:
            para(section['title'], 'Heading3')
            para(section['text'])
    para('Inputs', 'Heading2')
    rows = [['Input', 'Value'], ['City', scenario['city']], ['Comparison period', f"{result['comparison_start']} to {result['data_through']} ({result['comparison_months']} months)"],
            ['Starting cash', money(scenario['cash'])], ['Loan', f"{scenario['loan'].upper()}, {scenario['term']}-year fixed"],
            ['Home price level', scenario.get('price_tier', 'middle').title()]]
    if scenario.get('years_in_home'):
        rows.append(['Years in the home', str(scenario['years_in_home'])])
    table(rows, [150, 320])
    para('Assumptions', 'Heading2')
    defaults, provenance = result['defaults'], result['defaults'].get('expense_provenance', {})
    rows = [['Assumption', 'Value', 'Type']]
    for key, label in (('home', 'Home price'), ('rent', 'Monthly rent'), ('rate', 'Mortgage rate')):
        override = scenario.get({'home': 'price_override', 'rent': 'rent_override', 'rate': 'rate_override'}[key])
        value = override if override is not None else defaults[key]
        rows.append([label, f'{value:.2f}%' if key == 'rate' else money(value), 'User-entered' if override is not None else 'Published or forecast'])
    for key, label in LABELS.items():
        user = scenario.get(key) is not None
        rows.append([label, assumption(key, scenario[key] if user else defaults[key]), 'User-entered' if user else provenance.get(key, {}).get('label', 'Assumption')])
    table(rows, [150, 150, 170])
    para('Results', 'Heading2')
    table([['', 'Buying', 'Renting and investing'], ['Ending wealth', money(result['final']['buy']), money(result['final']['rent'])],
           ['Monthly mortgage payment', money(result['mortgage_payment']), ''], ['Closing costs and down payment', f"{money(result['closing_cost'])} and {money(result['down_payment'])}", '']], [170, 150, 150])
    methods = forecast_methods(result.get('monthly') or [])
    para(KEY)
    if methods:
        para('Forecast months in this report come from: ' + '; '.join(f'{name}, {words} ({span})' for name, words, span in methods) + '.')
    p = result.get('monthly_picture')
    if p:
        para('Monthly breakdown', 'Heading3')
        para('Over long periods, the amounts invested each month matter far more than the starting cash. '
             + ((f"Both paths had a fixed budget of {money(p['budget'])} a month for housing and investing; what housing left was invested and any shortfall came out of investments."
                 if p.get('budget_growth') == 0 else
                 f"Both paths started with a budget of {money(p['budget'])} a month for housing and investing, "
                 + ('rising with inflation each year' if p.get('budget_growth') is None else f"changing {p['budget_growth']:g}% each year")
                 + (f" ({money(p['last_budget'])} in the last month)" if p.get('last_budget') else '') + '; what housing left was invested and any shortfall came out of investments.')
                if p.get('budget') else 'Both paths spend the same amount each month; the less expensive path invests the difference.'))
        table([['', 'Buying', 'Renting and investing'],
               ['Average monthly housing cost', money(p['average_owner_cost']), money(p['average_rent_cost'])],
               ['First and final month', f"{money(p['first_owner_cost'])} to {money(p['last_owner_cost'])}", f"{money(p['first_rent_cost'])} to {money(p['last_rent_cost'])}"],
               ['Average invested each month', money(p['average_owner_invested']), money(p['average_renter_invested'])],
               ['Starting investment', money(p['buyer_start']), money(p['renter_start'])],
               ['Money added over time', money(p['buyer_added']), money(p['renter_added'])],
               ['Market growth', money(p['buyer_growth']), money(p['renter_growth'])]], [170, 150, 150])
    para('Value of each path by year', 'Heading3')
    rows = [['Year (month)', 'Buying', 'Renting', 'Figures']] + [[f"{r['year']} ({r['month']})", money(r['buy']), money(r['rent']), r['label']] for r in result['yearly']]
    table(rows, [110, 110, 110, 140])
    para('Each figure is labeled Published, Forecast, Estimated, User-entered or Calculated. Yearly values are Calculated from the labeled market data shown.')
    ranges = result.get('forecast_ranges', [])
    if ranges:
        para('Forecast ranges', 'Heading3')
        rows = [['Month', 'Series', 'Low', 'Forecast', 'High']]
        for r in ranges:
            if r['month'].endswith('-12') or r is ranges[-1]:
                fmt = (lambda v: f'{v * 100:.2f}%') if r['series'] == 'stock' else money
                rows.append([r['month'], NAMES.get(r['series'], r['series']), fmt(r['low']), fmt(r['value']), fmt(r['high'])])
        table(rows, [70, 130, 90, 90, 90])
    para('What made the difference', 'Heading2')
    for line in factors(result):
        para('• ' + line)
    para('Limits', 'Heading2')
    para(result['notice'])
    para('Data sources', 'Heading2')
    for source in result['sources']:
        para(f"{NAMES.get(source['key'], source['key'])}, downloaded {str(source['retrieved_at'])[:10]}. The file's address is in the appendix.")
    if result.get('model_version'):
        para('Forecast model version: ' + result['model_version'])

    # Appendix: every month of market data the comparison used, and how each value was obtained.
    monthly = result.get('monthly') or []
    if monthly:
        para('Appendix: data used, month by month', 'Heading2')
        para('Each value is marked H (published, as in the downloaded file), E (estimated where no value was published) or '
             'F (forecast, not real data yet; the method for each series is listed below). The mortgage rate is fixed for the life of the loan at the rate of the starting month.')
        if methods:
            rows = [['Series', 'Forecast method', 'Forecast months']] + [[name, Paragraph(escape(words), styles['BodyText']), span] for name, words, span in methods]
            t = Table(rows, colWidths=[110, 250, 110], repeatRows=1)
            t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e8eef3')), ('GRID', (0, 0), (-1, -1), .3, colors.grey),
                                   ('VALIGN', (0, 0), (-1, -1), 'TOP'), ('FONTSIZE', (0, 0), (-1, -1), 8.5)]))
            story.append(t)
            story.append(Spacer(1, 6))
        rate = (monthly[0].get('market_provenance') or {}).get('rate') or {}
        if rate.get('value') is not None:
            kind = rate.get('classification') or 'Historical'
            para(f"Mortgage rate: {rate['value']:.2f}% ({'Published' if kind == 'Historical' else kind}, as of {rate.get('as_of', monthly[0]['month'])}).")
        def cell(m, key, fmt):
            return marked((m.get('market_provenance') or {}).get(key) or {}, fmt)
        rows = [['Month', 'Home value', 'Rent', 'Stock return', 'CPI']]
        for m in monthly:
            rows.append([m['month'], cell(m, 'home', money), cell(m, 'rent', money), cell(m, 'stock', lambda v: f'{v * 100:.2f}%'), cell(m, 'cpi', lambda v: f'{v:.1f}')])
        t = Table(rows, colWidths=[70, 110, 90, 90, 80], repeatRows=1)
        t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e8eef3')), ('GRID', (0, 0), (-1, -1), .25, colors.grey),
                               ('FONTSIZE', (0, 0), (-1, -1), 7.5), ('TOPPADDING', (0, 0), (-1, -1), 1.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 1.5)]))
        story.append(t)
        story.append(Spacer(1, 8))
        para('Source files', 'Heading3')
        for source in result['sources']:
            para(f"{NAMES.get(source['key'], source['key'])}: downloaded {str(source['retrieved_at'])[:10]} from {source['url']}"
                 + (f" (file fingerprint SHA-256 {str(source.get('sha256'))[:16]}…)" if source.get('sha256') else ''))

    def watermark(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(colors.HexColor('#e2e2e2'))
        canvas.setFont('Helvetica-Bold', 30)
        canvas.translate(306, 396)
        canvas.rotate(40)
        canvas.drawCentredString(0, 0, 'ESTIMATES, NOT ADVICE')
        canvas.restoreState()
        canvas.setFont('Helvetica', 9)
        canvas.drawRightString(560, 30, f'Page {doc.page}')
    SimpleDocTemplate(buffer, pagesize=letter, title='Market Mirror comparison report').build(story, onFirstPage=watermark, onLaterPages=watermark)
    return buffer.getvalue()
