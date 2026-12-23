# /marketmirror/finance/calc_settings.py
"""Calculation settings an administrator can change (Settings > Calculations): the default costs visitors start with, the loan rules for mortgage insurance and fees, and the low-cash margin."""
KEY = 'calculation_settings'

# name: (label, unit, report value, low, high, plain meaning and source)
FIELDS = {
    'closing': ('Closing costs', 'fraction', .03, 0, .2, 'Share of the price paid at purchase (CFPB, 2024).'),
    'selling': ('Selling costs', 'fraction', .06, 0, .2, 'Share of the sale price paid when selling, mostly agent commission (Grochulski & Wang, 2025).'),
    'tax': ('Property tax', 'fraction', .012, 0, .05, 'Yearly share of the purchase price: Proposition 13 base 1% plus local charges (LAO, 2016).'),
    'maintenance': ('Upkeep', 'fraction', .01, 0, .05, 'Yearly share of the purchase price, adjusted for inflation.'),
    'insurance': ('Home insurance', 'USD/year', 1800., 0, 20000, 'Yearly homeowners insurance (NAIC, 2025).'),
    'renter_insurance': ('Renters insurance', 'USD/year', 240., 0, 5000, 'Yearly renters insurance (NAIC, 2025).'),
    'conventional_pmi': ('Conventional mortgage insurance (PMI)', 'fraction', .005, 0, .03, 'Yearly rate on the original loan while the down payment is under the threshold below.'),
    'conventional_pmi_threshold': ('PMI ends at this down payment', 'fraction', .2, 0, .5, 'No PMI with at least this share down.'),
    'conventional_min_down': ('Conventional minimum down payment', 'fraction', .03, 0, .5, 'Smallest down payment a conventional loan allows.'),
    'fha_upfront': ('FHA upfront mortgage insurance', 'fraction', .0175, 0, .05, 'Added to the FHA loan at purchase (HUD ML 2023-05).'),
    'fha_min_down': ('FHA minimum down payment', 'fraction', .035, 0, .5, 'Smallest down payment an FHA loan allows.'),
    'fha_high_balance': ('FHA high-balance threshold', 'USD', 726200., 0, 5000000, 'Loans above this use the high-balance yearly MIP rates (HUD ML 2023-05).'),
    'va_fee_low': ('VA funding fee, under 5% down', 'fraction', .0215, 0, .05, 'First-use funding fee added to the VA loan.'),
    'va_fee_mid': ('VA funding fee, 5% to under 10% down', 'fraction', .015, 0, .05, 'First-use funding fee added to the VA loan.'),
    'va_fee_high': ('VA funding fee, 10% or more down', 'fraction', .0125, 0, .05, 'First-use funding fee added to the VA loan.'),
    'low_cash_margin': ('Low-cash margin', 'USD', 10000., 0, 1000000, 'How far cash may fall short of the down payment target before the comparison warns.'),
}
REPORT = {k: v[2] for k, v in FIELDS.items()}
PRESETS = {
    'report': ('Market Mirror defaults', dict(REPORT)),
    'higher': ('Higher costs (cautious)', dict(REPORT, closing=.04, selling=.06, tax=.0125, maintenance=.015, insurance=2400., renter_insurance=300., conventional_pmi=.0075)),
    'lower': ('Lower costs (optimistic)', dict(REPORT, closing=.02, selling=.05, tax=.011, maintenance=.0075, insurance=1500., renter_insurance=180., conventional_pmi=.003)),
}

_active = dict(REPORT)


def value(name):
    return _active.get(name, REPORT[name])


def validate(data):
    out = {}
    for name, (label, unit, default, low, high, _) in FIELDS.items():
        raw = data.get(name, default)
        try:
            v = float(str(raw).replace(',', '').replace('$', '').replace('%', '')) if raw not in ('', None) else default
        except ValueError:
            raise ValueError(f'{label}: enter a number') from None
        if unit == 'fraction' and isinstance(raw, str) and raw.strip().endswith('%'):
            v /= 100
        if not low <= v <= high:
            shown = (lambda x: f'{x:.2%}') if unit == 'fraction' else (lambda x: f'{x:,.0f}')
            raise ValueError(f'{label}: choose a value from {shown(low)} to {shown(high)}')
        out[name] = v
    return out


def load(repo):
    """Saved settings (or the report values), made active for this calculation."""
    global _active
    saved = {}
    if hasattr(repo, 'engine'):
        from marketmirror.operations import automation
        saved = automation.load(repo, KEY) or {}
    try:
        _active = validate({k: saved.get(k, REPORT[k]) for k in FIELDS})
    except ValueError:
        _active = dict(REPORT)
    return dict(_active)


def save(repo, data):
    from marketmirror.operations import automation
    values = validate(data)
    automation.save(repo, KEY, values)
    load(repo)
    # Closing costs and minimum down payments feed the minimum cash Compare shows, so it is worked out again with the new values.
    try:
        from marketmirror.finance.comparison import refresh_minimum_cash
        refresh_minimum_cash(repo)
    except Exception:
        pass
    return values


def preset(name):
    if name not in PRESETS:
        raise ValueError('Unknown preset')
    return dict(PRESETS[name][1])


def matching_preset(values):
    return next((k for k, (_, v) in PRESETS.items() if all(abs(values[n] - v[n]) < 1e-12 for n in FIELDS)), None)
