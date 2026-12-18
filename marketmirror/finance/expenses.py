# /marketmirror/finance/expenses.py
"""Default comparison assumptions (Table 13 and Table 15). Users may change any of them (FR-IN-03)."""
DEFAULTS = {
    'closing': (.03, 'fraction', 'Checked against CFPB median total loan costs (Consumer Financial Protection Bureau, 2024)'),
    'selling': (.06, 'fraction', 'Seller-paid agent commission (Grochulski & Wang, 2025)'),
    'tax': (.012, 'fraction', 'Proposition 13 base rate of 1% plus local charges (California Legislative Analyst\'s Office, 2016)'),
    'maintenance': (.01, 'fraction', 'Annual upkeep as a share of the purchase price, adjusted for inflation'),
    'insurance': (1800., 'USD/year', 'Homeowners insurance (National Association of Insurance Commissioners, 2025)'),
    'renter_insurance': (240., 'USD/year', 'Renters insurance (National Association of Insurance Commissioners, 2025)'),
}


def defaults(repo=None, market=None, year=None):
    values = {k: v[0] for k, v in DEFAULTS.items()}
    provenance = {k: {'label': 'Assumption', 'source': v[2], 'year': None, 'unit': v[1]} for k, v in DEFAULTS.items()}
    return values, provenance
