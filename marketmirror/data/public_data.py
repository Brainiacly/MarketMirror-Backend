# /marketmirror/data/public_data.py
"""Table 15 data sources shown to users (FR-RES-04, FR-RES-08, NFR-MNT-05)."""
CITY = 'San Diego, CA'
SERIES = (
    ('home', 'Home values (middle price level)', CITY, 'Zillow Home Value Index', 'https://www.zillow.com/research/data/'),
    ('home_lower', 'Home values (lower price level)', CITY, 'Zillow Home Value Index', 'https://www.zillow.com/research/data/'),
    ('home_upper', 'Home values (upper price level)', CITY, 'Zillow Home Value Index', 'https://www.zillow.com/research/data/'),
    ('rent', 'Rent', CITY, 'Zillow Observed Rent Index', 'https://www.zillow.com/research/data/'),
    ('rate30', '30-year mortgage rate', 'US', 'Freddie Mac through FRED', 'https://fred.stlouisfed.org/series/MORTGAGE30US'),
    ('rate15', '15-year mortgage rate', 'US', 'Freddie Mac through FRED', 'https://fred.stlouisfed.org/series/MORTGAGE15US'),
    ('cpi', 'Consumer Price Index', 'US', 'U.S. Bureau of Labor Statistics through FRED', 'https://www.bls.gov/cpi/'),
    ('stock', 'Stock market total returns', 'US', 'Robert Shiller, Yale University', 'http://www.econ.yale.edu/~shiller/data.htm'),
    ('fhfa', 'House Price Index', CITY, 'Federal Housing Finance Agency', 'https://www.fhfa.gov/data/hpi'),
)
