# /marketmirror/admin/pages/settings.py
"""SETTINGS and ACCOUNTS (Figure 22)."""
import os
from pathlib import Path
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from marketmirror.operations import automation
from marketmirror.data import gap_policy
from marketmirror.core.display_dates import display_dates
from marketmirror.admin import ui
from marketmirror.security import auth
from marketmirror.admin.context import COOKIE
from marketmirror.admin.pages.signin import DOCS

DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')


def settings_form(action, token, label, controls, **kw):
    """SAVE SETTINGS beside CANCEL (reset the form to the saved values)."""
    html = ui.form(action, token, label, controls, **kw)
    # Save and Cancel sit side by side under the fields, with room between them.
    at = html.rindex('<button class="btn btn-')
    end = html.index('</button>', at) + len('</button>')
    return html[:at] + '<div class="settings-actions">' + html[at:end] + '<button class="btn btn-secondary" type="reset">Cancel</button></div>' + html[end:]


def pictures_card(repo, t):
    """FR-ADM-11: the logo, and the picture on Home, Compare and the Admin sign-in page; upload with alt text; archive, restore or delete unused pictures."""
    from marketmirror.web import page_items
    live = page_items.images(repo, archived=False)
    slots = ''
    for page in ('logo', 'home', 'compare', 'signin'):
        chosen = next((x['image_id'] for x in page_items.load(repo, page) if x['picture']), None)
        first = 'Built-in logo' if page == 'logo' else 'Built-in picture' if page in page_items.BUILT_IN else 'No picture'
        options = f'<option value="">{first}</option>' + ''.join(
            f'<option value="{p["image_id"]}"{" selected" if p["image_id"] == chosen else ""}>{ui.escape(p["name"])}</option>' for p in live)
        slots += ui.field(page_items.PAGES[page], f'<select name="page_{page}">{options}</select>')
    choose = settings_form('settings/pictures', t, 'Save pictures', f'<div class="fields four">{slots}</div>'
                           '<p class="hint">The logo shows beside the name Market Mirror at the top of every public and admin page. A wide or square picture works; '
                           'it is shown at the same height as the built-in logo.</p>')
    upload = (f'<form method="post" action="/admin/settings/images" enctype="multipart/form-data" class="upload-form"><input type="hidden" name="token" value="{ui.escape(t)}">'
              '<div class="fields three">'
              + ui.field('Name', '<input name="name" maxlength="100" required>')
              + ui.field('Alt text (required)', '<input name="alt" maxlength="250" minlength="3" required>', 'Describe the picture for people who cannot see it.')
              + ui.field('Picture', '<input type="file" name="file" accept="image/png,image/jpeg,image/webp,image/gif" required>', 'PNG, JPEG, WebP or GIF, up to 5 MB.')
              + '</div><div class="settings-actions"><button class="btn btn-secondary">Upload picture</button></div></form>')
    rows = [[ui.escape(name) + '<br><small>Built in: always available and cannot be deleted.</small>', '—', ui.escape(page_items.PAGES[page]), ui.status_tag('Built in', 'neutral')]
            for page, (name, _) in page_items.BUILT_IN.items()]
    for p in page_items.images(repo):
        ident = ui.hidden(id=int(p['image_id']))
        if p['used']:
            actions = '<span class="hint">In use: choose another picture first to archive or delete it.</span>'
        elif p['archived']:
            actions = ui.actions(ui.form('settings/images/archive', t, 'Restore', ident + ui.hidden(on='0'), 'secondary'),
                                 ui.form('settings/images/delete', t, 'Delete', ident, 'danger', confirm=('Delete this picture?', 'It is removed for good.', 'Delete picture', True)))
        else:
            actions = ui.actions(ui.form('settings/images/archive', t, 'Archive', ident + ui.hidden(on='1'), 'secondary'),
                                 ui.form('settings/images/delete', t, 'Delete', ident, 'danger', confirm=('Delete this picture?', 'It is removed for good.', 'Delete picture', True)))
        rows.append([f'{ui.escape(p["name"])}<br><small>Alt text: {ui.escape(p["alt_text"]) or "<em>missing: upload it again with alt text</em>"}</small>',
                     f'{p["width"]}×{p["height"]} · {p["bytes"] / 1024:,.0f} KB', ui.escape(', '.join(p['used'])) or 'Not used',
                     (ui.status_tag('Archived', 'neutral') + ' ' if p['archived'] else '') + actions])
    listing = ui.table(['Picture', 'Size', 'Used on', 'Actions'], rows, 'Saved pictures')
    return ui.card('Site pictures', choose + '<h3>Add a picture</h3>' + upload + '<h3>Saved pictures</h3>' + listing, 'pictures',
                   note='Pick the picture for each page. Archived pictures leave the lists until you restore them. Visitors see changes the next time a page loads.')


def charts_card(repo, t):
    """FR-ADM-12: optional charts and sections on or off, and the two path colors, checked for contrast and color blindness."""
    from marketmirror.web import page_items, chart_colors
    parts = ''
    for page in ('results', 'home'):
        boxes = ''.join(f'<li><label class="check"><input type="checkbox" checked disabled> <span>{ui.escape(x["name"])} (always shown)</span></label></li>'
                        if x['required'] else f'<li>{ui.check("show_" + x["item"], x["name"], x["shown"])}</li>' for x in page_items.load(repo, page))
        parts += f'<fieldset class="calc-group"><legend>{page_items.PAGES[page]}</legend><ul class="input-list">{boxes}</ul></fieldset>'
    shown = settings_form('settings/charts', t, 'Save charts', parts)
    colors = chart_colors.current(repo)
    fields = ''.join(ui.field(name, f'<input type="color" name="{role}" value="{colors[role]}">', f'Default {default}.') for role, (name, default) in chart_colors.ROLES.items())
    color_form = settings_form('settings/chart-colors', t, 'Save colors', f'<div class="fields two">{fields}</div>')
    reset = ui.form('settings/chart-colors', t, 'Restore default colors', ui.hidden(reset='1'), 'secondary')
    return ui.card('Charts', shown + '<h3>Path colors</h3>' + color_form + reset, 'charts',
                   note='Turn optional charts and sections on or off; the charts of both paths always stay on Results. '
                        'Colors are checked before saving: each must stand out from the white background, and the two must look different to people with color blindness. '
                        'They are used in day mode; night and eye comfort modes keep their own colors.')


# Plain names and one-line meanings for Settings > Calculations.
PLAIN = {
    'closing': ('Closing costs when buying', 'Fees paid once when the home is bought, as a share of the price.'),
    'selling': ('Costs when selling', 'Agent and other fees taken out when the home is sold.'),
    'tax': ('Property tax each year', 'A share of the home price paid every year.'),
    'maintenance': ('Repairs and upkeep each year', 'A share of the home price spent on repairs every year.'),
    'insurance': ('Home insurance each year', 'What owners pay for insurance in a year.'),
    'renter_insurance': ('Renters insurance each year', 'What renters pay for insurance in a year.'),
    'low_cash_margin': ('Warn when cash falls short by', 'Visitors see a warning when their cash is this far below the down payment.'),
    'conventional_pmi': ('Mortgage insurance (PMI) each year', 'Charged on a regular loan with a small down payment.'),
    'conventional_pmi_threshold': ('No PMI with this much down', 'PMI stops once the down payment reaches this share.'),
    'conventional_min_down': ('Smallest down payment, regular loan', ''),
    'fha_upfront': ('FHA fee added at the start', 'Added to an FHA loan when the home is bought.'),
    'fha_min_down': ('Smallest down payment, FHA loan', ''),
    'fha_high_balance': ('FHA large-loan amount', 'FHA loans above this pay the large-loan insurance rate.'),
    'va_fee_low': ('VA fee, under 5% down', ''), 'va_fee_mid': ('VA fee, 5% to under 10% down', ''), 'va_fee_high': ('VA fee, 10% or more down', ''),
}
EVERYDAY = (('Buying and selling', ('closing', 'selling')), ('Owning a home', ('tax', 'maintenance', 'insurance')),
            ('Renting and cash warnings', ('renter_insurance', 'low_cash_margin')))
LOAN_RULES = (('Regular and FHA loans', ('conventional_pmi', 'conventional_pmi_threshold', 'conventional_min_down', 'fha_upfront', 'fha_min_down', 'fha_high_balance')),
              ('VA loans', ('va_fee_low', 'va_fee_mid', 'va_fee_high')))


def calculations_card(repo, t):
    """Settings > Calculations: the costs every comparison starts with, presets, national numbers by year, and loan terms."""
    from marketmirror.finance import calc_settings, national_values, loan_terms
    values = calc_settings.load(repo)
    current = calc_settings.matching_preset(values)
    table = national_values.load(repo)
    chosen = national_values.sources(repo)

    def as_text(name, v):
        unit = calc_settings.FIELDS[name][1]
        return f'{v * 100:.2f}'.rstrip('0').rstrip('.') + '%' if unit == 'fraction' else f'${v:,.0f}'

    def one(name):
        unit = calc_settings.FIELDS[name][1]
        label, hint = PLAIN[name]
        shown = ui.exact(values[name], 100) + '%' if unit == 'fraction' else ui.exact(values[name])
        box = f'<input name="{name}" inputmode="decimal" value="{shown}" required aria-describedby="hint-{name}">'
        extra = ''
        if name in national_values.SOURCES:
            years = table.get(name) or {}
            pick = chosen.get(name, 'typed')
            opts = [('typed', 'The number typed above')] + ([('latest', f'National, newest year ({max(years)}: {as_text(name, years[max(years)])}), updates by itself')] if years else [])
            opts += [(y, f'National, {y}: {as_text(name, v)}') for y, v in sorted(years.items(), reverse=True)]
            extra = (f'<label class="calc-source">Use <select name="src_{name}" aria-label="Where {ui.escape(label.lower())} comes from">'
                     + ''.join(f'<option value="{k}"{" selected" if k == pick else ""}>{ui.escape(v)}</option>' for k, v in opts) + '</select></label>')
            if not years:
                extra += '<span class="hint">National numbers appear here after Get national numbers below.</span>'
        # The source menu sits beside the number's label, not inside it: a label holds one control (W3C HTML).
        return ('<div class="field-with-source">' + ui.field(label, box + f'<span class="hint" id="hint-{name}">{ui.escape(hint)} Default {as_text(name, calc_settings.REPORT[name])}.</span>')
                + extra + '</div>')

    def group(title, names):
        return f'<fieldset class="calc-group"><legend>{ui.escape(title)}</legend><div class="fields three">' + ''.join(one(n) for n in names) + '</div></fieldset>'

    everyday = ''.join(group(title, names) for title, names in EVERYDAY)
    rules = ''.join(group(title, names) for title, names in LOAN_RULES)
    form = settings_form('settings/calculations', t, 'Save', everyday
                         + f'<details class="review"><summary>Loan rules</summary><p class="note">Set by the government. Change them only when a rule changes.</p>{rules}</details>')
    presets = ''.join(f'<option value="{k}"{" selected" if k == current else ""}>{ui.escape(v[0])}</option>' for k, v in calc_settings.PRESETS.items())
    status = ui.status_tag(calc_settings.PRESETS[current][0], 'ok' if current == 'report' else 'neutral') if current else ui.status_tag('Your own numbers', 'warn')
    top = ('<div class="calc-top"><p>Now using: ' + status + '</p>'
           + ui.form('settings/calculations', t, 'Use this preset', ui.field('Preset', f'<select name="preset">{presets}</select>'), 'secondary',
                     confirm=('Use this preset?', 'Every number below is replaced with the preset.', 'Use preset', False))
           + ui.form('settings/calculations', t, 'Restore defaults', ui.hidden(preset='report'), 'secondary',
                     confirm=('Restore the defaults?', 'Every number goes back to its default.', 'Restore defaults', False)) + '</div>')
    from marketmirror.core import secrets
    got = ui.when(table['fetched_at']) if table.get('fetched_at') else 'never'
    census = '' if secrets.is_set(national_values.CENSUS_KEY) else ' Property tax needs a free Census key first (see Data updates, Sources and rules).'
    national = ('<h3>National numbers by year</h3>'
                f'<p>Property tax and renters insurance can follow national numbers for any year. Last downloaded: {got}. '
                f'Numbers set to "newest year" update by themselves after each monthly data update.{census}</p>'
                + ui.form('settings/calculations/national', t, 'Get national numbers', style='secondary')
                + '<details class="review"><summary>National data sources</summary><ul>'
                + ''.join(f'<li><strong>{ui.escape(PLAIN[n][0])}:</strong> {ui.escape(text)}</li>' for n, text in national_values.SOURCES.items())
                + f'<li>Everything else: {ui.escape(national_values.NO_SOURCE)}</li></ul></details>')
    offered = ', '.join(str(x) for x in loan_terms.offered(repo))
    terms = settings_form('settings/loan-terms', t, 'Save loan terms',
                          '<div class="fields two">' + ui.field('Loan lengths visitors can pick (years)', f'<input name="terms" value="{ui.escape(offered)}" inputmode="numeric" required>'
                                                                f'<span class="hint">Any of {", ".join(str(x) for x in loan_terms.DEFAULT)}, separated by commas. 15 and 30 use Freddie Mac\'s published rates; 10, 20 and 25 are estimates.</span>') + '</div>')
    return ui.card('Calculations', top + form + national + f'<h3>Loan lengths</h3>{terms}', 'calculations',
                   note='The starting costs every comparison uses. Visitors can still change them for their own comparison.')


ZONES = ('America/Los_Angeles', 'America/Denver', 'America/Phoenix', 'America/Chicago', 'America/New_York', 'America/Anchorage', 'Pacific/Honolulu', 'UTC')


def schedule_form(repo, t):
    """When data is downloaded and the weekly tests run, in the site's own time zone (the scheduler converts to UTC itself)."""
    from datetime import datetime, timezone
    p = automation.policy(repo)
    zone = automation.zone_of(p['time_zone'])
    label = datetime.now(timezone.utc).astimezone(zone).tzname()
    hours = lambda name, chosen: (f'<select name="{name}">' + ''.join(
        f'<option value="{h}"{" selected" if chosen == h else ""}>{(h % 12) or 12}:00 {"AM" if h < 12 else "PM"}</option>' for h in range(24)) + '</select>')
    state = automation.load(repo, 'state') or {}
    try:
        due = automation.due_at(p, state, automation.utcnow())
    except (TypeError, ValueError):
        due = None
    nxt = f'<p class="last-check"><strong>Next scheduled download:</strong> {ui.when(due.isoformat()) if due else "Automatic downloads are off"}</p>'
    controls = (ui.check('download', 'Download and check data each month', p['download'])
                + ui.check('train', 'Retrain after new data loads: the model in use and the two best other models, one at a time, each with its own settings (only when no revisions are held and the data passed its checks; none is put in use without you)', p['train'])
                + '<div class="fields four">' + ui.field('Monthly update day (1–28)', ui.number('month_day', 1, 28, p['month_day']))
                + ui.field(f'Update time ({ui.escape(label)})', hours('refresh_hour', p['refresh_hour']))
                + ui.field('Weekly test day', '<select name="test_weekday">' + ''.join(f'<option value="{i}"{" selected" if p["test_weekday"] == i else ""}>{d}</option>' for i, d in enumerate(DAYS)) + '</select>')
                + ui.field(f'Weekly test time ({ui.escape(label)})', hours('test_hour', p['test_hour'])) + '</div>'
                + ui.field('Time zone for these times', '<select name="time_zone">' + ''.join(
                    f'<option value="{z}"{" selected" if p["time_zone"] == z else ""}>{ui.escape(z.replace("_", " "))}</option>' for z in (ZONES if p['time_zone'] in ZONES else (p['time_zone'],) + ZONES)) + '</select>',
                           'Times keep their local hour when daylight saving time starts or ends.'))
    return nxt + settings_form('settings/schedule', t, 'Save schedule', controls)


def providers_card():
    """Data updates > Sources and rules: every data provider, whether its key is set up, and how to set it up."""
    from marketmirror.core import secrets as _secrets
    providers = (('FRED (Federal Reserve Bank of St. Louis)', _secrets.is_set(_secrets.FRED_KEY), 'Mortgage rates, inflation, the FHFA index and the economic indicators',
                  'Sign in to the server and run <code>python api/fred_key.py</code> from the backend folder. It asks for the key without showing it, tests it with FRED and saves it.'),
                 ('Zillow', True, 'Home values and rents', 'Public files; no key is needed.'),
                 ('Robert Shiller, Yale University', True, 'Stock returns and the long-run indicators', 'Public file; no key is needed.'),
                 ('U.S. Census Bureau (optional)', _secrets.is_set('MM_CENSUS_API_KEY'), 'National property tax by year, for Settings > Calculations',
                  'Get a free key at api.census.gov/data/key_signup.html. Then sign in to the server and run <code>python -m api.census_key</code> from the backend folder.'))
    missing = [name for name, ready, _, _ in providers if not ready and 'optional' not in name]
    rows = [[ui.escape(name), ui.status_tag('All set', 'ok') if ready else (ui.status_tag('Not set up (optional)', 'neutral') if 'optional' in name else ui.status_tag('Needs setup', 'warn')), ui.escape(what),
             ui.dialog("Replace key" if ready and ("FRED" in name or "Census" in name) else "Set up" if not ready else "Details", name, f'<p>{how}</p>', 'primary' if not ready and 'optional' not in name else 'secondary')] for name, ready, what, how in providers]
    return ui.card('Data sources and keys', f'<details class="review"{" open" if missing else ""}><summary>'
                              + ('All providers ready' if not missing else 'Needs setup: ' + ui.escape(', '.join(missing))) + '</summary>'
                              + ui.table(['Provider', 'Status', 'What it supplies', 'Edit or replace'], rows, 'Data providers')
                              + '<p class="hint">Keys are kept only in the server\'s settings file, never in the database or on any page. No key or part of a key is ever shown here.</p></details>',
                              'fred', note='Where each kind of data comes from. The rules for missing months and held revisions are below.',
                              status=('All set', 'ok') if not missing else ('Needs setup', 'warn'))


def cross_check_card(repo):
    """Our main data beside another trusted source, year by year (team review: credible outside checks)."""
    from marketmirror.data import cross_check
    try:
        _, rows = repo.snapshot()
    except Exception:
        rows = []
    parts = []
    for pair in cross_check.compare(rows):
        if not pair['years']:
            where = 'with Market data ticked' if pair['label'] == 'Home values' else f'with {ui.escape(pair["other"])} ticked under Economic indicators'
            parts.append(f'<h3>{ui.escape(pair["label"])}</h3><p>Not enough data yet: run Update data on Data updates {where}.</p>')
            continue
        tag = {'Close': 'ok', 'Some difference': 'warn', 'Differs': 'bad'}
        body = [[p['year'], f'{p["main"]:+.2f}%', f'{p["other"]:+.2f}%', f'{p["gap"]:+.2f}', ui.status_tag(p['verdict'], tag[p['verdict']])] for p in pair['years']]
        parts.append(f'<h3>{ui.escape(pair["label"])}: close in {pair["close"]} of {len(pair["years"])} years</h3><p class="hint">{ui.escape(pair["why"])}</p>'
                     + ui.table(['Year', pair['main'], pair['other'], 'Gap (points)', 'Result'], body, f'{pair["label"]} cross-check'))
    return ui.card('Cross-check with other sources', ''.join(parts), 'cross-check',
                   note='Each year\'s change in the yearly average, ours beside another trusted source for San Diego. Close means within 3 points; '
                        'Differs means more than 6.' + ui.info('About the cross-check', '<p>Two sources rarely match exactly because they measure different things. '
                        'What matters is that they move the same way. A year marked Differs is worth a look on Data updates before training.</p>'
                        '<p>The BLS rent index is published once a year, so it is used only here and is never a model input.</p>'))


def sources_body(repo, t, preview=''):
    """Data updates > Sources and rules: providers and keys, added series, missing data points and hold limits."""
    from marketmirror.admin.pages.data import limits_form
    from marketmirror.admin.pages.series import add_card
    return (ui.heading('Sources and rules', 'Where the data comes from, how missing months are filled and how large a revision must be to wait for review.')
            + providers_card() + cross_check_card(repo) + add_card(repo, t, preview)
            + ui.card('Missing data points', gaps_form(repo, t), 'gaps')
            + ui.card('Hold limits for revisions', limits_form(repo, t), 'limits',
                      note='A revised past value larger than these limits waits in Held revisions; smaller corrections load normally. The defaults are 50% and 10 points.'
                      + ui.info('About hold limits', '<p>Sources sometimes correct numbers they published before. A small correction is normal and loads by itself.</p>'
                                '<p>A big one could be a mistake, so it waits for you in Held revisions. Example: with the 50% limit, a home value that changes from '
                                '$400,000 to $650,000 (62% more) waits; one that changes to $410,000 loads.</p>')))


def forecast_form(repo, t):
    """How many years past the last verified data the forecasts run. Saving prepares the forecasts again."""
    from marketmirror.data.prepared_market import forecast_years, FORECAST_YEARS, LOWEST_YEARS, HIGHEST_YEARS
    years = forecast_years(repo)
    return settings_form('settings/forecast-limit', t, 'Save', '<div class="fields two">' + ui.field(
        'Years past the last data', ui.number('years', LOWEST_YEARS, HIGHEST_YEARS, years),
        f'Any whole number from {LOWEST_YEARS} to {HIGHEST_YEARS}. The report uses {FORECAST_YEARS}. '
        'Ten years is the most. The first months, up to two years, are tested on held-out data; later months are a predictive estimate shown beside the standard baseline. No comparison runs past this point.') + '</div>')


def gaps_form(repo, t):
    """Missing data points: chosen with the training settings because it decides which months are estimated."""
    gp = gap_policy.load(repo)
    return ('<p class="hint">Filled months are labeled Estimated and are never used to train or test the model. '
            'Longer gaps stay missing. Steady growth usually fits prices and rents better than a straight line. Run Update data to apply a change.</p>'
            + ui.form('settings/gaps', t, 'Save', '<div class="fields two">'
                      + ui.field('Longest gap filled (months, 0–12)', ui.number('consecutive', 0, gap_policy.MAXIMUM, gp.consecutive))
                      + ui.field('How gaps are filled', '<select name="method">' + ''.join(f'<option value="{k}"{" selected" if gp.method == k else ""}>{ui.escape(v)}</option>' for k, v in gap_policy.METHODS.items()) + '</select>')
                      + '</div>', 'secondary'))


def register(router, ctx):
    @router.get('/admin/settings')
    def settings_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        from marketmirror.operations.notify import settings as email_settings
        from marketmirror.operations import notices
        from marketmirror.security import recovery_codes
        p = automation.policy(repo)
        head = ui.heading('Settings', 'Changes are checked before they are saved. Cancel restores the saved values.')
        # Settings are grouped into tabs; each card goes into one group.
        groups = {'schedule': '', 'site': '', 'data': '', 'calc': '', 'alerts': '', 'help': '', 'advanced': ''}
        from marketmirror.operations import automation as _auto
        view = (_auto.load(repo, 'site_view') or {}).get('view', 'modern')
        from marketmirror.web import site_layout as _sl
        view = _sl.view_of(view, _sl.load(repo))
        looks = (('week1', 'Week 1 proposal'), ('classic', 'Classic'), ('modern', 'Newer'))
        look = 'modern' if view == 'sidebar' else view
        options = ''.join(f'<option value="{k}"{" selected" if look == k else ""}>{name}</option>' for k, name in looks)
        nav = ''.join(f'<label class="seg-pick"><input type="radio" name="nav" value="{k}"{" checked" if (view == "sidebar") == (k == "sidebar") else ""}> {name}</label>'
                      for k, name in (('top', 'Across the top'), ('sidebar', 'In a sidebar')))
        look_select = '<select name="view" id="siteLook">' + options + '</select>'
        pick = (f'<div class="fields two look-row">{ui.field("Look", look_select)}'
                f'<fieldset class="seg-field" id="siteNav" aria-describedby="siteNavHint"><legend>Page links</legend><div class="seg-row">{nav}</div></fieldset></div>'
                '<p class="hint" id="siteNavHint">The sidebar works with the Newer look.</p>')
        preview = (f'<div class="site-preview" id="sitePreview" data-site="{ui.escape(ui.public_site())}">'
                   '<div class="pv-controls" role="group" aria-label="Preview options"><label>Page <select data-pv="page">'
                   + ''.join(f'<option value="{v}">{l}</option>' for v, l in (('index.html', 'Home'), ('compare.html', 'Compare'), ('results.html', 'Results'), ('learn.html', 'Help')))
                   + '</select></label><span class="seg" role="group" aria-label="Screen size"><button type="button" data-pv-size="desktop" aria-pressed="true">Computer</button>'
                   '<button type="button" data-pv-size="phone" aria-pressed="false">Phone</button></span><a class="pv-open" data-pv-open href="' + ui.escape(ui.public_site()) + '" target="_blank" rel="noopener">Open in a new tab</a></div>'
                   '<div class="pv-frame-wrap"><iframe class="pv-frame" title="Preview of the public site" loading="lazy"></iframe></div>'
                   '<p class="hint">Preview only: nothing changes for visitors until you select Save.</p></div>')
        groups['site'] += ui.card('How the public site looks', settings_form('settings/view', t, 'Save', pick) + preview, 'view',
                                  note='Pick a look and where the page links go. The preview shows it before you save. Every calculation is the same in every look.')
        groups['site'] += '<script type="module" src="/static/site_preview.mjs?v=2"></script>'
        shows = (_auto.load(repo, 'admin_sidebar') or {}).get('show', 'both')
        side_pick = ''.join(f'<label class="seg-pick"><input type="radio" name="show" value="{k}"{" checked" if shows == k else ""}> {name}</label>' for k, name in ui.SIDEBAR_SHOWS.items())
        groups['site'] += ui.card('Admin sidebar', settings_form('settings/sidebar', t, 'Save',
                                  f'<fieldset class="seg-field"><legend>Each item in the admin sidebar shows</legend><div class="seg-row">{side_pick}</div></fieldset>'), 'sidebar',
                                  note='Icons and words is the default. Every item keeps its full name when you point at it, and screen readers read the full name.')
        groups['pictures'] = pictures_card(repo, t) + charts_card(repo, t)
        from marketmirror.core import secrets as _secrets
        groups['calc'] += calculations_card(repo, t)
        e = email_settings(repo)
        from marketmirror.operations import notify as _notify
        chosen = _notify.rules(repo)
        tick = lambda name, on, label: (f'<label class="check-cell"><input type="checkbox" name="{name}" value="1"{" checked" if on else ""} aria-label="{ui.escape(label)}">'
                                        f'<span class="phone-label" aria-hidden="true">{label.split()[0]}</span></label>')
        rule_rows = [[f'<strong>{ui.escape(name)}</strong><br><small>{ui.escape(why)}</small>', tick('alert_' + k, chosen[k]['alert'], f'Alert for {name.lower()}'),
                      tick('email_' + k, chosen[k]['email'], f'Email for {name.lower()}')] for k, (name, why, _, _) in _notify.KINDS.items()]
        groups['alerts'] += ui.card('What needs your attention', settings_form('settings/notifications', t, 'Save choices',
                                    '<div class="stack-on-phone">' + ui.table(['Kind', 'Alert', 'Email'], rule_rows, 'Alerts and emails for each kind') + '</div>'),
                                    'rules', note='Alert puts it on the Alerts page and the Dashboard until you clear it. Email sends it to the administrator inbox when email is on below. '
                                                  'Everything is still written to Recent events on Alerts, whatever you choose. A repeat of an alert that is still open is not added again.'
                                    + ui.info('About alerts and emails', '<p>Turn off Alert for things that are routine, like restarts during an update, and they are only logged.</p>'
                                              '<p>Server restarted is on by default because the report requires a restart alert (NFR-PA-05).</p>'))
        groups['alerts'] += ui.card('Email', settings_form('settings/email', t, 'Save settings', ui.check('enabled', 'Send emails for the kinds ticked above', e['enabled'] and e['alerts']))
                        + ui.actions(ui.form('settings/test-email', t, 'Send test email', style='secondary')),
                        'email', note='Email is optional and never used for sign-in. See <a href="/admin/instructions/Email.txt">Email.txt</a>.')
        upcoming = notices.upcoming(repo)
        tz = notices.zone(repo)
        from datetime import datetime as _dt, timezone as _tz
        tzname = _dt.now(_tz.utc).astimezone(tz).tzname()
        both = lambda v: f'{ui.when(v)} <small class="hint">({ui.escape(v.replace("T", " ").replace("Z", " UTC"))})</small>'
        listing = ui.table(['Starts', 'Ends', 'Message', 'Action'], [[both(n['starts_at']), both(n['ends_at']), ui.escape(n['message']),
                           ui.form('settings/notice-cancel', t, 'Cancel notice', ui.hidden(id=int(n['id'])), 'danger', confirm=('Cancel this notice?', 'Users will no longer see it.', 'Cancel notice', True))]
                          for n in upcoming], 'Scheduled maintenance notices') if upcoming else '<p>No maintenance notices are scheduled.</p>'
        create = ('<div class="fields two">' + ui.field(f'Starts ({ui.escape(tzname)})', '<input type="datetime-local" name="starts_at" required>')
                  + ui.field(f'Ends ({ui.escape(tzname)})', '<input type="datetime-local" name="ends_at" required>') + '</div>'
                  + ui.field('Message shown to users', '<input name="message" maxlength="500" required value="Market Mirror will be briefly unavailable for scheduled maintenance.">',
                             f'Enter the times in {ui.escape(tz.key.replace("_", " "))} time; the list shows the UTC time too. Visitors see the notice in their own time zone.'))
        groups['maintenance'] = ui.card('Maintenance notices', listing + ui.form('settings/notice', t, 'Add maintenance notice', create), 'notices',
                        note='Users see a notice on the site from when it is scheduled until the window ends. Schedule it at least three days ahead.')
        from marketmirror.admin import advanced
        locked = 'Another data or model job is running. Wait for it to finish.' if ctx.busy() else None
        picks = ('<p><strong>Check the items you want to set back to defaults.</strong> Only the checked items are reset.</p><ul class="input-list">'
                 + ''.join(f'<li>{ui.check("reset_" + name, label, on)}</li>' for name, label, _, on in advanced.RESET_GROUPS) + '</ul>')
        groups['advanced'] += ui.card('Reset settings to defaults', ui.form('settings/advanced/reset', t, 'Reset chosen settings', picks + ui.security_fields(), 'secondary',
                                      confirm=('Reset the chosen settings?', 'The chosen settings go back to their defaults, as on a new installation. The database is backed up first. '
                                               'Accounts, authenticators, recovery codes, notices and all data are not changed. Service keys live in the server settings file and are never touched here.', 'Reset settings', True), disabled_reason=locked), 'reset',
                                      note='Choose which settings go back to their defaults. Models already trained are not changed; a reset of the training settings or model inputs applies the next time a model is trained.')
        counts = advanced.model_counts(repo)
        total = sum(counts.values())
        summary = ', '.join(f'{n} {state}' for state, n in sorted(counts.items())) or 'none'
        groups['advanced'] += ui.card('Clear all models', ui.form('settings/advanced/clear-models', t, 'Clear all models',
                                      ui.check('confirm', 'I understand every model is deleted, including the approved one', False) + ui.security_fields(), 'danger',
                                      confirm=('Clear all models?', f'All {total} saved models are deleted, including the approved model, with their forecasts, test results and files. '
                                               'The database is backed up first, but model files are not in that backup. The public site then shows no model forecasts; comparisons '
                                               'cannot run past the latest data until a new model is trained, tested and approved.', 'Clear all models', True),
                                      disabled_reason=locked or (None if total else 'There are no saved models.')), 'clear-models',
                                      note=f'Saved models now: {ui.escape(summary)}. Use this to start over, for example after changing the model inputs. Downloaded data and settings are kept. '
                                           'To remove one model instead, use Delete on <a href="/admin/model-library">Models</a>.')
        plan = advanced.purge_plan(repo)
        from marketmirror.operations.record_view import note as table_note
        scope = ui.table(['Table', 'What it holds', 'Rows now', 'After the purge'], [[ui.escape(name), ui.escape(table_note(name)), f'{n:,}',
                                                                                     ui.status_tag('Kept (sign-in)', 'ok') if keep else ui.status_tag('Emptied', 'bad')]
                                                                                    for name, n, keep in plan['tables']], 'What the purge changes')
        purge = ('<div class="danger-zone"><h3>Purge the application database</h3>'
                 f'<p>Every table is emptied except administrator sign-in (accounts, authenticators, recovery codes and sessions): {plan["emptied"]:,} rows in all, '
                 f'plus {plan["model_folders"]:,} model folders and job output. Settings go back to their defaults. Backup files are kept.</p>'
                 '<p><strong>What visitors see afterward:</strong> the public site has no market data and no forecasts, so comparisons cannot run until you update data on '
                 'Data updates, then train, test and approve a model.</p>'
                 f'<details class="review"><summary>Tables affected</summary>{scope}</details>'
                 + ui.form('settings/advanced/purge-database', t, 'Purge database',
                           ui.check('confirm', 'I understand every table except sign-in is emptied, including the model in use and all market data', False)
                           + ui.field('Type PURGE to confirm', '<input name="word" autocomplete="off" required pattern="PURGE">') + ui.security_fields(), 'danger',
                           confirm=('Purge the application database?', 'A backup is made and checked first. Then every table except administrator sign-in is emptied, model files are deleted '
                                    'and settings go back to their defaults. The public site has no data or forecasts until you update data and approve a model.', 'Purge database', True),
                           disabled_reason=locked) + '</div>')
        groups['advanced'] += ui.card('Purge the database', purge, 'purge',
                                      note='Kept apart from everyday actions on purpose. To undo a purge, restore the backup made just before it on Backup and restore.')
        from marketmirror.admin.context import MAX_PARALLEL
        from marketmirror.operations import resources
        ctx.repo = repo
        slots = ctx.parallel_limit()
        groups['jobs'] = ui.card('Training and testing jobs', ui.form('settings/jobs', t, 'Save',
                                 '<div class="fields two">' + ui.field('Most training and testing jobs at once', ui.number('max_parallel', 1, MAX_PARALLEL, slots),
                                                                     f'1 to {MAX_PARALLEL}. Extra jobs wait in the queue and start by themselves, even when RAM is free.') + '</div>', 'secondary'),
                                 'jobs', note=f'Each job runs in its own process. The {resources.CEILING:.0f}% server RAM ceiling applies even when a slot is open: a job that would pass it waits. '
                                              'Data updates always run alone, never beside training or testing.')
        from marketmirror.admin.pages.data import limits_form
        from marketmirror.data.prepared_market import forecast_years
        groups['schedule'] = (ui.card('Monthly update and weekly tests', schedule_form(repo, t), 'schedule')
                              + ui.card('How far forecasts go', forecast_form(repo, t), 'forecast-limit',
                                        note='Saving prepares the forecasts again in the background, so visitors see the new length in a few minutes.',
                                        status=(f'{forecast_years(repo)} years', 'ok'))
                              + groups['jobs'])
        # Five tabs (team review): everyday choices first, the irreversible actions last under Maintenance's Danger zone.
        danger = ('<div class="danger-head" id="tab-advanced-start"><h2>Danger zone</h2><p>These change or remove a lot at once. Each makes a backup first and asks for your '
                  'password and authenticator code.</p></div>' + groups['advanced'])
        body = head + ui.tabs('settingsTabs', [('tab-schedule', 'Schedules and jobs', groups['schedule']), ('tab-site', 'Site look', groups['site'] + groups['pictures']),
                                               ('tab-calc', 'Calculations', groups['calc']), ('tab-alerts', 'Notifications', groups['alerts']),
                                               ('tab-maintenance', 'Maintenance', groups['maintenance'] + danger)], 'Settings')
        return ctx.page('Settings', body, row, active='settings')

    @router.get('/admin/sources')
    def sources_page(request: Request):
        row = ctx.session(request)
        if not row:
            return RedirectResponse('/admin/login', 303)
        return ctx.page('Sources and rules', sources_body(request.app.state.repo, row['csrf']), row, active='sources')

    @router.get('/admin/accounts')
    def accounts_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        t = row['csrf']
        from marketmirror.security import recovery_codes
        body = ui.heading('Accounts', 'Each change needs your password and a current authenticator code.')
        left = recovery_codes.remaining(repo, row['username'])
        from marketmirror.security import enrollment
        labels = {'active': 'Active', 'setup': 'First sign-in pending', 'expired': 'Temporary password expired'}
        rows = []
        for name, status in enrollment.overview(repo):
            if name == row['username']:
                actions = '<span class="note">This is you</span>'
            else:
                # Each action opens its own panel with the password and code boxes, so the list stays easy to scan.
                actions = ui.actions(
                    ui.dialog('Reset sign-in', f'Reset sign-in for {name}',
                              ui.form('settings/accounts/reset', t, 'Reset sign-in', ui.hidden(username=name) + ui.security_fields(), 'primary'),
                              intro=f'{name} gets a new temporary password and must set up a new password and authenticator. Their old phone and recovery codes stop working.'),
                    ui.dialog('Remove', f'Remove {name}',
                              ui.form('settings/accounts/remove', t, 'Remove account', ui.hidden(username=name) + ui.security_fields(), 'danger'),
                              'danger', intro=f'{name} can no longer sign in. This cannot be undone. Keep at least one other administrator who can sign in.'))
            rows.append([ui.escape(name), ui.status_tag(labels[status], 'ok' if status == 'active' else 'warn'), actions])
        add = ui.form('settings/accounts/add', t, 'Add administrator', ui.field('Username (3–32 lowercase letters, digits or underscores)',
                      '<input name="username" pattern="[a-z][a-z0-9_]{2,31}" maxlength="32" autocomplete="off" required>') + ui.security_fields(), 'primary',
                      confirm=('Add an administrator?', 'Market Mirror creates a temporary password and shows it once. Give the username and temporary password to the new administrator in person.', 'Add administrator', False))
        body += ui.card('Who can sign in', '<div class="stack-on-phone">' + ui.table(['Username', 'Status', 'Actions'], rows, 'Who can sign in') + '</div>', 'accounts',
                        note=f'Everyone has their own password and authenticator. Use Reset sign-in for a lost phone or a forgotten password; a temporary password lasts {enrollment.TEMPORARY_HOURS} hours.')
        body += ui.card('Add an administrator', add, 'add-account', note='The new administrator gets a temporary password, shown once, and sets up their own password and authenticator on first sign-in.')
        body += ui.card('Recovery codes', ui.form('settings/recovery-codes', t, 'Create recovery codes', ui.security_fields(), 'secondary',
                        confirm=('Create new recovery codes?', 'All unused codes stop working. The new codes are shown once.', 'Create recovery codes', True)),
                        'codes', note=f'{left} unused codes remain. Each code works once if the authenticator device is lost. Sign-in always needs the password and a code; see <a href="/admin/instructions/Authenticator.txt">Authenticator.txt</a>.')
        body += ui.card('Your password', ui.form('settings/password', t, 'Change password', '<div class="fields two">'
                        + ui.field('Current password', '<input name="old" type="password" autocomplete="current-password" required>')
                        + ui.field(f'New password (at least {auth.MINIMUM_PASSWORD} characters)', f'<input name="new" type="password" autocomplete="new-password" minlength="{auth.MINIMUM_PASSWORD}" maxlength="256" required>') + '</div>', 'secondary',
                        confirm=('Change your password?', 'Every session, including this one, is signed out.', 'Change password', False)), 'password')
        return ctx.page('Accounts', body, row, active='accounts')

    async def saved(request, change, message, anchor):
        _, data = await ctx.protected(request)
        try:
            change(request.app.state.repo, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', message)
        return ctx.back(f'/admin/settings#{anchor}')

    @router.post('/admin/settings/calculations')
    async def save_calculations(request: Request):
        from marketmirror.finance import calc_settings
        _, data = await ctx.protected(request)
        from marketmirror.finance import national_values
        repo = request.app.state.repo
        try:
            values = calc_settings.preset(data['preset']) if data.get('preset') else data
            calc_settings.save(repo, values)
            if not data.get('preset'):
                national_values.save_sources(repo, data)
            else:
                national_values.save_sources(repo, {})
            national_values.apply(repo)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Calculation settings changed' + (f" to the {data['preset']} preset" if data.get('preset') else ''))
        return ctx.back('/admin/settings#calculations')

    @router.post('/admin/settings/forecast-limit')
    async def save_forecast_limit(request: Request):
        from marketmirror.data.prepared_market import save_forecast_years
        _, data = await ctx.protected(request)
        repo = request.app.state.repo
        try:
            years = save_forecast_years(repo, data.get('years'))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        repo.event('settings', f'Forecasts set to run {years} years past the last verified data')
        if not ctx.busy():
            ctx.start_job(f'Prepare forecasts ({years} years)', ['publish'], stoppable=False, repo=repo)
        return ctx.back('/admin/settings#forecast-limit')

    @router.post('/admin/settings/calculations/national')
    async def get_national(request: Request):
        from marketmirror.finance import national_values
        await ctx.protected(request)
        table = national_values.refresh(request.app.state.repo)
        request.app.state.repo.event('settings', 'National numbers downloaded: ' + table.get('note', ''))
        return ctx.back('/admin/settings#calculations')

    @router.post('/admin/settings/loan-terms')
    async def save_loan_terms(request: Request):
        from marketmirror.finance import loan_terms
        _, data = await ctx.protected(request)
        try:
            terms = loan_terms.save(request.app.state.repo, data.get('terms', ''))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Loan terms offered to visitors: ' + ', '.join(str(x) for x in terms) + ' years')
        return ctx.back('/admin/settings#calculations')

    @router.post('/admin/settings/jobs')
    async def save_jobs(request: Request):
        row, data = await ctx.protected(request)
        from marketmirror.admin.context import MAX_PARALLEL
        try:
            value = int(data.get('max_parallel', ''))
        except ValueError:
            raise HTTPException(422, f'Enter a whole number from 1 to {MAX_PARALLEL}.') from None
        if not 1 <= value <= MAX_PARALLEL:
            raise HTTPException(422, f'Enter a whole number from 1 to {MAX_PARALLEL}.')
        repo = request.app.state.repo
        automation.save(repo, 'job_limits', {'max_parallel': value})
        ctx.repo = repo
        repo.event('settings', f'{row["username"]} set the training and testing job limit to {value}')
        ctx.watch()
        return ctx.back('/admin/settings#tab-schedule')

    @router.post('/admin/settings/schedule')
    async def save_schedule(request: Request):
        _, data = await ctx.protected(request)
        try:
            automation.save_policy(request.app.state.repo, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Data update and test schedule changed')
        return ctx.back('/admin/settings#tab-schedule')

    @router.post('/admin/settings/view')
    async def save_view(request: Request):
        _, data = await ctx.protected(request)
        view = data.get('view', '')
        from marketmirror.web import site_layout
        # The sidebar is a choice of where the page links go, and it works with the Newer look.
        if view == 'modern' and data.get('nav') == 'sidebar':
            view = 'sidebar'
        if view not in dict(site_layout.VIEWS):
            raise HTTPException(422, 'Choose Week 1 proposal, Classic or Newer.')
        from marketmirror.operations import automation as _auto
        _auto.save(request.app.state.repo, 'site_view', {'view': 'modern' if view == 'sidebar' else view})
        site_layout.save(request.app.state.repo, dict(site_layout.load(request.app.state.repo), beta=view == 'sidebar'))
        request.app.state.repo.event('settings', f'Public site view set to {view}')
        return ctx.back('/admin/settings#view')

    @router.post('/admin/settings/sidebar')
    async def save_sidebar(request: Request):
        _, data = await ctx.protected(request)
        show = data.get('show', '')
        if show not in ui.SIDEBAR_SHOWS:
            raise HTTPException(422, 'Choose icons and words, words only or icons only.')
        from marketmirror.operations import automation as _auto
        _auto.save(request.app.state.repo, 'admin_sidebar', {'show': show})
        request.app.state.repo.event('settings', f'Admin sidebar set to {ui.SIDEBAR_SHOWS[show].lower()}')
        return ctx.back('/admin/settings#sidebar')

    @router.post('/admin/settings/items')
    async def save_items(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.web import page_items
        page = data.get('page', '')
        if page not in page_items.CATALOG:
            raise HTTPException(422, 'Choose a listed page.')
        items = [x['item'] for x in page_items.load(request.app.state.repo, page)]
        try:
            places = {i: int(data.get(f'order_{i}', n + 1)) for n, i in enumerate(items)}
            images = {}
            for item, _, _, slot in page_items.CATALOG[page]:
                if slot:
                    raw = data.get(f'image_{item}', '')
                    images[item] = int(raw) if raw else None
            order = sorted(items, key=lambda i: (places[i], items.index(i)))
            required = {item for item, _, need, _ in page_items.CATALOG[page] if need}
            page_items.save(request.app.state.repo, page, order, {i for i in items if i not in required and data.get(f'show_{i}') != '1'}, images)
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, str(exc) if 'invalid literal' not in str(exc) else 'Each place must be a whole number.') from exc
        request.app.state.repo.event('settings', f'{page_items.PAGES[page]} sections and pictures saved')
        return ctx.back('/admin/settings#items')

    @router.post('/admin/settings/items/reset')
    async def reset_items(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.web import page_items
        if data.get('page') not in page_items.CATALOG:
            raise HTTPException(422, 'Choose a listed page.')
        page_items.reset(request.app.state.repo, data['page'])
        request.app.state.repo.event('settings', f'{page_items.PAGES[data["page"]]} sections back to the original order')
        return ctx.back('/admin/settings#items')

    @router.post('/admin/settings/images')
    async def upload_image(request: Request):
        import secrets as _secrets
        from marketmirror.web import page_items
        row = ctx.require(request)
        form = await request.form(max_files=1, max_fields=5, max_part_size=page_items.MAX_BYTES + 1024)
        if not _secrets.compare_digest(str(form.get('token', '')), row['csrf']):
            raise HTTPException(403, 'This form has expired. Reload the page and try again.')
        upload = form.get('file')
        if upload is None or not hasattr(upload, 'read'):
            raise HTTPException(422, 'Choose a picture to upload.')
        try:
            ident = page_items.upload(request.app.state.repo, form.get('name'), await upload.read(), row['username'], form.get('alt'))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', f'Custom picture {ident} uploaded')
        return ctx.back('/admin/settings#pictures')

    @router.post('/admin/settings/images/delete')
    async def delete_image(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.web import page_items
        try:
            gone = str(data.get('id', '')).isdigit() and page_items.remove(request.app.state.repo, int(data['id']))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not gone:
            raise HTTPException(422, 'That picture is already gone.')
        request.app.state.repo.event('settings', f'Custom picture {data["id"]} deleted')
        return ctx.back('/admin/settings#pictures')

    @router.post('/admin/settings/images/archive')
    async def archive_image(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.web import page_items
        try:
            done = str(data.get('id', '')).isdigit() and page_items.archive(request.app.state.repo, int(data['id']), data.get('on') == '1')
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not done:
            raise HTTPException(422, 'That picture is no longer stored.')
        request.app.state.repo.event('settings', f'Custom picture {data["id"]} ' + ('archived' if data.get('on') == '1' else 'restored'))
        return ctx.back('/admin/settings#pictures')

    @router.post('/admin/settings/pictures')
    async def save_pictures(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.web import page_items
        try:
            for page in ('logo', 'home', 'compare', 'signin'):
                raw = str(data.get(f'page_{page}', '')).strip()
                page_items.set_picture(request.app.state.repo, page, int(raw) if raw else None)
        except ValueError as exc:
            raise HTTPException(422, str(exc) if 'invalid literal' not in str(exc) else 'Choose a listed picture.') from exc
        request.app.state.repo.event('settings', 'Site pictures saved')
        return ctx.back('/admin/settings#pictures')

    @router.post('/admin/settings/charts')
    async def save_charts(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.web import page_items
        for page in ('results', 'home'):
            page_items.set_shown(request.app.state.repo, page, {x['item'] for x in page_items.load(request.app.state.repo, page) if data.get('show_' + x['item']) == '1'})
        request.app.state.repo.event('settings', 'Optional charts and sections saved')
        return ctx.back('/admin/settings#charts')

    @router.post('/admin/settings/chart-colors')
    async def save_chart_colors(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.web import chart_colors
        repo = request.app.state.repo
        if data.get('reset') == '1':
            chart_colors.reset(repo)
            repo.event('settings', 'Chart colors back to the defaults')
            return ctx.back('/admin/settings#charts')
        try:
            colors = chart_colors.save(repo, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        repo.event('settings', f"Chart colors set: buying {colors['buy']}, renting {colors['rent']}")
        return ctx.back('/admin/settings#charts')

    @router.post('/admin/settings/gaps')
    async def save_gaps(request: Request):
        _, data = await ctx.protected(request)
        try:
            gap_policy.save(request.app.state.repo, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Interpolation gap limit changed; run a data update to apply it')
        return ctx.back(ctx.same_site(request, '/admin/sources') + '#gaps')

    @router.post('/admin/settings/email')
    async def save_email(request: Request):
        def change(repo, data):
            enabled = data.get('enabled') == '1'
            if enabled and not all(os.getenv(k, '').strip() for k in ('MM_EMAIL_ADDRESS', 'MM_EMAIL_APP_PASSWORD', 'MM_ADMIN_EMAILS')):
                raise ValueError('Set the email account and administrator inbox on the server first (Email.txt).')
            automation.save(repo, 'email_alerts', {'enabled': enabled, 'alerts': enabled})
        return await saved(request, change, 'Email notifications changed', 'email')

    @router.post('/admin/settings/notifications')
    async def save_notifications(request: Request):
        def change(repo, data):
            from marketmirror.operations.notify import save_rules
            save_rules(repo, data)
        return await saved(request, change, 'Alert and email choices changed', 'rules')

    @router.post('/admin/settings/test-email')
    async def test_email(request: Request):
        await ctx.protected(request)
        repo = request.app.state.repo
        from marketmirror.operations.notify import notify, settings as email_settings
        policy = email_settings(repo)
        if not (policy['enabled'] and policy['alerts']):
            raise HTTPException(422, 'Turn on email alerts first.')
        notify(repo, 'test', 'Administrator email delivery test')
        return ctx.back('/admin/alerts')

    @router.post('/admin/settings/notice')
    async def schedule_notice(request: Request):
        row, data = await ctx.protected(request)
        from marketmirror.operations import notices
        try:
            notices.schedule(request.app.state.repo, data.get('starts_at', ''), data.get('ends_at', ''), data.get('message', ''), row['username'])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return ctx.back('/admin/settings#notices')

    @router.post('/admin/settings/notice-cancel')
    async def cancel_notice(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.operations import notices
        try:
            notices.cancel(request.app.state.repo, int(data.get('id', '0')))
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return ctx.back('/admin/settings#notices')

    def temporary_page(row, username, password, heading):
        body = ui.heading(heading) + ui.card('Temporary sign-in', (
            f'<dl class="facts"><dt>Username</dt><dd><code>{ui.escape(username)}</code></dd><dt>Temporary password</dt><dd><code id="temporary">{ui.escape(password)}</code></dd></dl>'
            f'<p>Give these to {ui.escape(username)} in person or by phone, not by email. The temporary password works for 72 hours and is shown only now. '
            'At first sign-in they choose their own password, add Market Mirror to their authenticator app and save their recovery codes.</p>'
            + ui.actions('<button class="btn btn-secondary" type="button" data-copy="temporary">Copy password</button>', '<a class="btn btn-primary" href="/admin/accounts#accounts">Done</a>')))
        return ctx.page(heading, body, row, active='accounts')

    async def account_change(request):
        row, data = await ctx.protected(request)
        repo = request.app.state.repo
        ctx.verify_security(repo, row, data)
        return row, data, repo

    @router.post('/admin/settings/advanced/reset')
    async def advanced_reset(request: Request):
        row, data, repo = await account_change(request)
        from marketmirror.admin import advanced
        from marketmirror.operations.backup_tools import backup
        if ctx.busy():
            raise HTTPException(409, 'Another data or model job is running. Wait for it to finish, then try again.')
        names = [k[6:] for k, v in data.items() if k.startswith('reset_') and v]
        if not names:
            raise HTTPException(422, 'Choose at least one group of settings to reset.')
        backup()
        try:
            labels = advanced.reset(repo, names)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        repo.event('settings', f'{row["username"]} reset to defaults: ' + '; '.join(labels))
        return ctx.back('/admin/settings#tab-maintenance')

    @router.post('/admin/settings/advanced/clear-models')
    async def advanced_clear_models(request: Request):
        row, data, repo = await account_change(request)
        if data.get('confirm') != '1':
            raise HTTPException(422, 'Tick the box to confirm that every model is deleted.')
        from marketmirror.admin import advanced
        from marketmirror.operations.backup_tools import backup
        from marketmirror.operations import pipeline
        from filelock import Timeout
        if ctx.busy():
            raise HTTPException(409, 'Another data or model job is running. Wait for it to finish, then try again.')
        try:
            with pipeline.exclusive(ctx.root):
                backup()
                removed = advanced.clear_models(repo)
        except Timeout:
            raise HTTPException(409, 'Another data or model job is running. Wait for it to finish, then try again.') from None
        repo.event('settings', f'{row["username"]} cleared all models ({removed} deleted); market data republished without model forecasts')
        return ctx.back('/admin/settings#tab-maintenance')

    @router.post('/admin/settings/advanced/purge-database')
    async def advanced_purge_database(request: Request):
        row, data, repo = await account_change(request)
        if data.get('confirm') != '1' or data.get('word', '').strip() != 'PURGE':
            raise HTTPException(422, 'Tick the box and type PURGE to confirm the purge.')
        from marketmirror.admin import advanced
        from marketmirror.operations import pipeline
        from marketmirror.operations.backup_tools import backup
        from filelock import Timeout
        if ctx.busy():
            raise HTTPException(409, 'Another data or model job is running. Wait for it to finish, then try again.')
        try:
            with pipeline.exclusive(ctx.root):
                made = backup()
                text = Path(made).read_bytes()
                if b'Dump completed' not in text[-400:]:
                    raise HTTPException(500, 'The backup before the purge looks incomplete, so nothing was purged.')
                result = advanced.purge_database(repo, row['username'])
        except Timeout:
            raise HTTPException(409, 'Another data or model job is running. Wait for it to finish, then try again.') from None
        repo.event('settings', f'{row["username"]} purged the application database (backup {Path(made).name}); {result["admins"]} administrator account(s) kept')
        return ctx.back('/admin/settings#tab-maintenance')

    @router.post('/admin/settings/accounts/add')
    async def add_account(request: Request):
        row, data, repo = await account_change(request)
        from marketmirror.security import enrollment
        try:
            username, password = enrollment.add(repo, data.get('username', ''), row['username'])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return temporary_page(row, username, password, 'Administrator added')

    @router.post('/admin/settings/accounts/reset')
    async def reset_account(request: Request):
        row, data, repo = await account_change(request)
        from marketmirror.security import enrollment
        try:
            password = enrollment.reset(repo, data.get('username', ''), row['username'])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return temporary_page(row, data.get('username', ''), password, 'Sign-in reset')

    @router.post('/admin/settings/accounts/remove')
    async def remove_account(request: Request):
        row, data, repo = await account_change(request)
        from marketmirror.security import enrollment
        try:
            enrollment.remove(repo, data.get('username', ''), row['username'])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return ctx.back('/admin/accounts#accounts')

    @router.post('/admin/settings/recovery-codes')
    async def new_recovery_codes(request: Request):
        row, data = await ctx.protected(request)
        repo = request.app.state.repo
        ctx.verify_security(repo, row, data)
        from marketmirror.security import recovery_codes
        from sqlalchemy import select
        from marketmirror.database.design import admins
        with repo.engine.begin() as c:
            c.execute(select(admins).where(admins.c.username == row['username']).with_for_update())
            codes = recovery_codes.create(c, row['username'])
        repo.event('security', 'One-time recovery codes created')
        body = ui.heading('Save these recovery codes') + ui.card('Recovery codes', '<p>Each code works once. Store them offline. They will not be shown again.</p><ul class="codes">'
                                                                 + ''.join(f'<li><code>{ui.escape(code)}</code></li>' for code in codes) + '</ul>'
                                                                 + ui.actions('<button class="btn btn-secondary" type="button" data-copy="codes">Copy codes</button>', '<a class="btn btn-primary" href="/admin/accounts#codes">Done</a>')
                                                                 + f'<pre id="codes" class="visually-hidden">{ui.escape(chr(10).join(codes))}</pre>')
        response = ctx.page('Recovery codes', body, row, active='accounts')
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    @router.post('/admin/settings/password')
    async def change_password(request: Request):
        row, data = await ctx.protected(request)
        from marketmirror.security import auth
        try:
            auth.change_password(request.app.state.repo, row['username'], data.get('old', ''), data.get('new', ''))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        response = RedirectResponse('/admin/login', 303)
        response.delete_cookie(COOKIE)
        return response
