# /marketmirror/web/basic.py
"""Basic comparison for visitors whose browser cannot run the interactive pages (scripts off or failed to load).

The backend draws plain HTML: a Compare form that posts back here, and a Results page with both totals, the warnings, the
assumptions used, the plain-words summary and labeled yearly tables. It uses the same checks and the same calculation as the
interactive site, so the same inputs give the same answer. Nothing a visitor enters is stored; each use is recorded only as
an event that says which page fell back and why.
"""
from html import escape
import re
from urllib.parse import parse_qs

from fastapi.responses import HTMLResponse

REASONS = {'noscript': 'Scripts are turned off in the browser', 'script-error': 'A page script stopped with an error',
           'load-failed': 'A page script could not be loaded', 'api-unreachable': 'The page could not reach Market Mirror',
           'basic-used': 'A visitor ran the basic comparison'}
PAGES = ('home', 'compare', 'results', 'status', 'learn', 'report', 'data-used', 'runs', 'problem', 'credits', 'survey')
HEADERS = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
           'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"}
PIXEL = (b'GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;')
STYLE = ('*{box-sizing:border-box}body{font:16px/1.5 system-ui,sans-serif;margin:0;color:#1d2a36;background:#f7f9fb;min-height:100vh;display:flex;flex-direction:column}main{max-width:62rem;width:100%;margin:0 auto;padding:16px;flex:1;min-width:0}'
         'header,footer{background:#17344d;color:#fff;padding:12px 16px;overflow-wrap:anywhere}header a,footer a{color:#fff}header nav,footer nav{display:flex;flex-wrap:wrap;gap:6px 18px}footer{display:flex;flex-wrap:wrap;gap:8px 18px;align-items:center}footer span{flex:1 1 24rem;min-width:0}h1{font-size:1.6rem;margin:.2em 0}'
         '.card{background:#fff;border:1px solid #d5dde5;border-radius:10px;padding:16px;margin:14px 0}.field{display:grid;gap:4px;margin:10px 0}'
         'label{font-weight:650}input,select{font:inherit;padding:8px;border:1px solid #9aa9b8;border-radius:6px;max-width:min(22rem,100%);min-width:0}'
         'button{font:inherit;font-weight:700;padding:10px 18px;border:0;border-radius:8px;background:#17344d;color:#fff;cursor:pointer}'
         '.totals{display:flex;flex-wrap:wrap;gap:12px}.total{flex:1 1 14rem;border:1px solid #d5dde5;border-radius:10px;padding:12px}.total strong{font-size:1.5rem;display:block}'
         '.warn{border-left:5px solid #b7791f;background:#fff8e6;padding:10px 12px;border-radius:6px}.error{border-left:5px solid #b42318;background:#fdecec;padding:10px 12px;border-radius:6px}'
         'table{border-collapse:collapse;width:100%;font-size:.92rem}th,td{border-bottom:1px solid #d5dde5;padding:6px 8px;text-align:right}th:first-child,td:first-child{text-align:left}'
         '.wrap{overflow-x:auto}.hint{color:#4a5a6a;font-size:.9rem}:focus-visible{outline:3px solid #f2b705;outline-offset:2px}')


def money(v):
    try:
        return f'${float(v):,.0f}'
    except (TypeError, ValueError):
        return '—'


def page(title, body, site, status=200):
    site = escape(site)
    html = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(title)} | Market Mirror (basic)</title><style>{STYLE}</style></head><body>'
            f'<header><a href="{site}">Market Mirror</a> · basic version<nav aria-label="Site"><a href="{site}learn.html">Help</a><a href="{site}status.html">Status</a><a href="{site}problem.html">Report a problem</a></nav></header><main id="main">'
            f'<h1>{escape(title)}</h1><p class="hint">This is the basic version of the comparison. It works without scripts and gives the same answer as the interactive site, '
            f'without the interactive charts or saved runs. <a href="{site}compare.html">Try the interactive comparison</a>.</p>{body}</main>'
            f'<footer class="site-footer"><span class="footer-note">Market Mirror is an educational simulator, not financial advice.</span>'
            f'<nav class="footer-links" aria-label="Site information"><a href="{site}index.html#about">About</a><a href="{site}credits.html">Credits and licenses</a><a href="{site}problem.html">Report a problem</a><a href="{site}admin.html" target="_blank" rel="noopener">Admin sign in (opens a new tab)</a></nav></footer>'
            '</body></html>')
    return HTMLResponse(html, status_code=status, headers=HEADERS)


def form(data, loan_terms, values=None, problems=()):
    v = {'year': '2016', 'cash': '80000', 'years': '10', 'loan': 'conventional', 'term': '30', 'price_tier': 'middle'} | {k: str(x) for k, x in (values or {}).items() if x is not None}
    first, last = int(str(data['data_start'])[:4]), int(str(data['data_end'])[:4])
    loans = ''.join(f'<option value="{k}"{" selected" if v["loan"] == k else ""}>{n}</option>' for k, n in (('conventional', 'Conventional'), ('fha', 'FHA'), ('va', 'VA')))
    terms = ''.join(f'<option value="{t}"{" selected" if v["term"] == str(t) else ""}>{t}-year fixed, {"published rate" if t in (15, 30) else "calculated rate"}</option>' for t in loan_terms)
    tiers = ''.join(f'<option value="{k}"{" selected" if v["price_tier"] == k else ""}>{n}</option>' for k, n in (('lower', 'Lower-priced homes'), ('middle', 'Middle-priced homes'), ('upper', 'Higher-priced homes')))
    errors = ''.join(f'<p class="error" role="alert">{escape(p)}</p>' for p in problems)
    return (f'<section class="card">{errors}<form method="post" action="/api/basic/compare">'
            '<div class="field"><label for="city">City</label><select id="city" name="city"><option value="San Diego, CA">San Diego, CA (the only city for now)</option></select></div>'
            f'<div class="field"><label for="year">Starting year</label><input id="year" name="year" type="number" min="{first}" max="{last}" value="{escape(v["year"])}" required>'
            f'<span class="hint">{first} to {last}. Earlier years use estimates and later years use forecasts.</span></div>'
            f'<div class="field"><label for="cash">Total available cash ($)</label><input id="cash" name="cash" inputmode="numeric" value="{escape(v["cash"])}" required>'
            '<span class="hint">Money for the down payment and the one-time buying costs, such as closing costs.</span></div>'
            f'<div class="field"><label for="years">Years to compare</label><input id="years" name="years" type="number" min="1" max="50" value="{escape(v["years"])}" required>'
            '<span class="hint">How long the comparison runs.</span></div>'
            f'<div class="field"><label for="loan">Loan type</label><select id="loan" name="loan">{loans}</select></div>'
            f'<div class="field"><label for="term">Loan term</label><select id="term" name="term">{terms}</select><span class="hint">How long you have to repay the loan.</span></div>'
            f'<div class="field"><label for="price_tier">Home price level</label><select id="price_tier" name="price_tier">{tiers}</select></div>'
            '<button>Run comparison</button></form></section>')


def read_form(raw):
    fields = {k: v[0].strip() for k, v in parse_qs(raw.decode('utf-8', errors='replace'), keep_blank_values=True).items()}
    out = {'city': fields.get('city') or 'San Diego, CA'}
    for name in ('year', 'years', 'term'):
        out[name] = fields.get(name, '')
    cash = fields.get('cash', '')
    # Keep invalid syntax intact for the existing Scenario validation and user-facing error.
    if re.fullmatch(r'\$?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?', cash):
        out['cash'] = cash.lstrip('$').replace(',', '')
    else:
        out['cash'] = ''  # reject malformed input, including exponent and ambiguous commas
    out['loan'] = fields.get('loan') or 'conventional'
    out['price_tier'] = fields.get('price_tier') or 'middle'
    return out


def results(result, check, site):
    final = result.get('final') or {}
    buy, rent = final.get('buy'), final.get('rent')
    s = result.get('scenario') or {}
    forecast = int((result.get('coverage_counts') or {}).get('Forecast') or 0)
    notes = ''.join(f'<p class="warn" role="note">{escape(w)}</p>' for w in ([check.get('warning')] if check.get('warning') else []) + list(result.get('warnings') or []))
    body = (f'<section class="card"><p><strong>{escape(result.get("summary", ""))}</strong></p>'
            + (f'<p class="warn">Includes {forecast} month{"s" if forecast != 1 else ""} of forecasts. Forecasts are estimates based on past data, not guarantees.</p>' if forecast else '')
            + f'<div class="totals"><div class="total">Buying, after selling costs<strong>{money(buy)}</strong></div>'
            f'<div class="total">Renting and investing<strong>{money(rent)}</strong></div></div>'
            f'<p class="hint">Difference: {money(abs((buy or 0) - (rent or 0)))}. Figures are rounded to the dollar, so parts may not add up exactly.</p>{notes}</section>')
    story = ''.join(f'<h3>{escape(p.get("title", ""))}</h3><p>{escape(p.get("text", ""))}</p>' for p in (result.get('plain_story') or []))
    if story:
        body += f'<section class="card"><h2>In plain words</h2>{story}</section>'
    d = result.get('defaults') or {}
    assumptions = [('Starting year', s.get('year')), ('Years compared', s.get('years')), ('Cash available', money(s.get('cash'))),
                   ('Loan', f'{str(s.get("loan", "")).upper() if s.get("loan") in ("fha", "va") else "Conventional"}, {s.get("term")}-year fixed'),
                   ('Home price level', {'lower': 'Lower', 'middle': 'Middle', 'upper': 'Higher'}.get(s.get('price_tier'), s.get('price_tier'))),
                   ('Starting home price', money(d.get('home'))), ('Starting rent', money(d.get('rent')) + ' a month'),
                   ('Mortgage rate', f'{float(d["rate"]):.2f}%' if isinstance(d.get('rate'), (int, float)) else '—'),
                   ('Down payment', money(result.get('down_payment'))), ('Closing costs', money(result.get('closing_cost'))),
                   ('Monthly mortgage payment', money(result.get('mortgage_payment')))]
    body += ('<section class="card"><h2>Assumptions used</h2><div class="wrap"><table><tbody>'
             + ''.join(f'<tr><th scope="row">{escape(k)}</th><td>{escape(str(v))}</td></tr>' for k, v in assumptions) + '</tbody></table></div></section>')
    yearly = result.get('yearly') or []
    if yearly:
        rows = ''.join(f'<tr><td>{escape(str(r.get("year")))} ({escape(str(r.get("month", "")))})</td><td>{money(r.get("buy"))}</td><td>{money(r.get("home_equity"))}</td>'
                       f'<td>{money(r.get("rent"))}</td><td>{money(r.get("owner_cost"))}</td><td>{money(r.get("rent_cost"))}</td><td>{escape(str(r.get("month_data_type") or r.get("label") or ""))}</td></tr>'
                       for r in yearly)
        body += ('<section class="card"><h2>Both paths by year</h2><div class="wrap"><table><caption class="hint">Values at the end of each year. Monthly costs are the cost in that month, not an average.</caption>'
                 '<thead><tr><th scope="col">Year (month)</th><th scope="col">Buying wealth, after selling costs</th><th scope="col">Home equity, before selling costs</th>'
                 '<th scope="col">Renting wealth</th><th scope="col">Owning cost that month</th><th scope="col">Renting cost that month</th><th scope="col">Data</th></tr></thead>'
                 f'<tbody>{rows}</tbody></table></div></section>')
    body += (f'<section class="card"><p><a href="{escape(site)}basic.html">Run another basic comparison</a> · <a href="{escape(site)}compare.html">Try the interactive comparison</a></p>'
             '<p class="hint">Nothing you entered was saved. The interactive site can save runs in your browser and compare two of them.</p></section>')
    return body
