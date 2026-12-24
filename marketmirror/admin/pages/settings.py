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
    return ui.form(action, token, label, controls, **kw).replace('</button>', '</button><button class="btn btn-secondary" type="reset">Cancel</button>', 1)


def layout_card(repo, t, view):
    """Settings > Site layout (beta): turn the beta layout on, arrange the header and the sidebar by dragging (or with the arrow buttons), add dividers, and set the fonts."""
    import json
    from marketmirror.web import site_layout as sl
    layout = sl.load(repo)
    catalog = {'site': ui.public_site(), 'names': sl.NAMES, 'fixed': list(sl.FIXED), 'links': list(sl.LINKS), 'families': sl.FAMILY_NAMES,
               'weights': list(sl.WEIGHTS), 'groups': {k: list(v) for k, v in sl.FONT_GROUPS.items()}, 'defaults': sl.default()}
    controls = (ui.check('beta', 'Use the beta layout: page title only in the header, links in a left sidebar, and a live preview beside the Compare form', layout['beta'])
                + f'<input type="hidden" name="layout" id="layoutValue" value="{ui.escape(json.dumps(layout))}">'
                + f'<div id="layoutEditor" class="layout-editor" data-catalog="{ui.escape(json.dumps(catalog))}">'
                  '<p class="hint">Loading the arrangement…</p></div>')
    note = ('Try a sidebar layout before visitors see it. The preview shows the public site with your unsaved changes. '
            + ({'classic': 'Classic view is on, so visitors see Classic until it is turned off. ',
                'week1': 'The Week 1 proposal view is on, so visitors see it until it is turned off. '}.get(view, '')))
    return (ui.card('Site layout (beta)', settings_form('settings/layout', t, 'Save layout', controls), 'layout', note=note,
                    status=('Beta on', 'warn') if layout['beta'] else ('Standard', 'ok'))
            + '<script type="module" src="/static/layout_editor.mjs?v=4"></script>')


# The calculation values grouped by what they affect, and when each is charged in the simulation.
GROUPS = (('mortgage', 'Mortgages'), ('va_loan', 'VA loans'), ('closing', 'Closing costs'), ('ownership', 'Owning a home'), ('renting', 'Renting'),
          ('selling', 'Selling costs'), ('checks', 'Checks before a comparison runs'))
WHEN = {'closing': 'Paid once, at purchase.', 'selling': 'Taken out once, at the end, from the home\'s value.', 'ownership': 'A yearly amount charged a twelfth each month.',
        'renting': 'A yearly amount charged a twelfth each month.', 'mortgage': 'Applies to the loan: financed or monthly, as its label says.',
        'va_loan': 'An up-front fee added to the VA loan, by down payment.', 'checks': 'Used only to warn visitors before a comparison runs.'}


def items_card(repo, t):
    """Each page's optional sections and graphs: show or hide, order, and the picture for each picture slot."""
    from marketmirror.web import page_items
    pictures = page_items.images(repo)
    out = ''
    for page, title in page_items.PAGES.items():
        items = page_items.load(repo, page)
        rows = []
        for i, x in enumerate(items):
            show = ('<span class="hint">Always shown</span>' if x['required'] else
                    f'<label class="check"><input type="checkbox" name="show_{x["item"]}" value="1"{" checked" if x["shown"] else ""}> Show</label>')
            order = f'<input type="number" name="order_{x["item"]}" min="1" max="{len(items)}" value="{i + 1}" aria-label="Place of {ui.escape(x["name"])}" class="narrow">'
            pick = ''
            if x['picture']:
                pick = (f'<select name="image_{x["item"]}" aria-label="Picture for {ui.escape(x["name"])}"><option value="">Original picture</option>'
                        + ''.join(f'<option value="{p["image_id"]}"{" selected" if x["image_id"] == p["image_id"] else ""}>{ui.escape(p["name"])} ({p["width"]}×{p["height"]})</option>' for p in pictures)
                        + '</select>')
            rows.append([ui.escape(x['name']), show, order, pick])
        form = settings_form('settings/items', t, f'Save {title} layout', ui.hidden(page=page) + ui.table(['Part of the page', 'Shown', 'Place', 'Picture'], rows, f'{title} sections'))
        out += f'<h3>{ui.escape(title)}</h3>' + form + ui.form('settings/items/reset', t, f'Restore the {title} order', ui.hidden(page=page), 'secondary')
    listing = (ui.table(['Picture', 'Size', 'Uploaded', 'Action'], [[ui.escape(p['name']), f'{p["width"]}×{p["height"]} · {p["bytes"] / 1024:,.0f} KB', ui.when(p['uploaded_at']),
                        ui.form('settings/images/delete', t, 'Delete', ui.hidden(id=int(p['image_id'])), 'danger',
                                confirm=('Delete this picture?', 'Every place that used it goes back to its original picture.', 'Delete picture', True))] for p in pictures], 'Custom pictures')
               if pictures else '<p>No custom pictures yet. The original pictures are used.</p>')
    upload = (f'<form method="post" action="/admin/settings/images" enctype="multipart/form-data" class="inline-upload"><input type="hidden" name="token" value="{ui.escape(t)}">'
              '<label>Name <input name="name" maxlength="100" required></label><label>Picture (PNG, JPEG or WebP, up to 5 MB) <input type="file" name="file" accept="image/png,image/jpeg,image/webp" required></label>'
              '<button class="btn btn-secondary">Upload picture</button></form>')
    return ui.card('Sections, graphs and pictures', out + '<h3>Custom pictures</h3>' + listing + upload, 'items',
                   note='Turn optional parts of each page on or off, choose their order (1 is first), and pick a picture for each picture slot. Both paths, their yearly values '
                        'and the graphs of their growth always stay on Results. The original pictures stay on the site and are used whenever no custom picture is chosen. '
                        'Visitors see changes the next time a page loads.')


def calculations_card(repo, t):
    """Settings > Calculations: every cost and loan rule the comparison uses, a preset list and Restore defaults."""
    from marketmirror.finance import calc_settings
    values = calc_settings.load(repo)
    current = calc_settings.matching_preset(values)
    def shown(name, unit):
        v = values[name]
        return f'{v * 100:g}' if unit == 'fraction' else f'{v:g}'
    def unit_text(unit):
        return '%' if unit == 'fraction' else '$ a year' if unit == 'USD/year' else '$'

    def report_value(name, unit):
        v = calc_settings.REPORT[name]
        return f'{v * 100:g}%' if unit == 'fraction' else f'${v:,.0f}'
    from marketmirror.database.seed import CALCULATION_CATEGORIES
    def one(name):
        label, unit, _, __, ___, help_ = calc_settings.FIELDS[name]
        return ui.field(f'{label} ({unit_text(unit)})',
                        f'<input name="{name}" inputmode="decimal" value="{shown(name, unit)}{"%" if unit == "fraction" else ""}" required>'
                        f'<span class="hint">{ui.escape(help_)} {ui.escape(WHEN.get(CALCULATION_CATEGORIES.get(name), ""))} Default: {report_value(name, unit)}.</span>')
    fields = ''
    for group, title in GROUPS:
        names = [n for n in calc_settings.FIELDS if CALCULATION_CATEGORIES.get(n) == group]
        if names:
            fields += f'<fieldset class="calc-group"><legend>{ui.escape(title)}</legend><div class="fields three">' + ''.join(one(n) for n in names) + '</div></fieldset>'
    presets = ''.join(f'<option value="{k}"{" selected" if k == current else ""}>{ui.escape(v[0])}</option>' for k, v in calc_settings.PRESETS.items())
    preset_form = ui.form('settings/calculations', t, 'Use this preset', '<div class="fields two">' + ui.field('Preset', f'<select name="preset">{presets}</select>') + '</div>', 'secondary',
                          confirm=('Use this preset?', 'Every calculation value is replaced with the preset. Visitors see the new starting values on their next comparison.', 'Use preset', False))
    reset = ui.form('settings/calculations', t, 'Restore defaults', ui.hidden(preset='report'), 'secondary',
                    confirm=('Reset the calculation settings?', 'Every value goes back to its default.', 'Restore defaults', False))
    custom = settings_form('settings/calculations', t, 'Save calculation settings', fields)
    status = ui.status_tag(calc_settings.PRESETS[current][0], 'ok' if current == 'report' else 'neutral') if current else ui.status_tag('Custom values', 'warn')
    from marketmirror.finance import loan_terms
    offered = ', '.join(str(x) for x in loan_terms.offered(repo))
    terms = settings_form('settings/loan-terms', t, 'Save loan terms',
                          '<div class="fields two">' + ui.field('Loan terms visitors can choose (years)',
                                                                f'<input name="terms" value="{ui.escape(offered)}" inputmode="numeric" required>'
                                                                f'<span class="hint">{loan_terms.LOWEST} to {loan_terms.HIGHEST} years in {loan_terms.STEP}-year steps, separated by commas. '
                                                                'The default offers all ten. Freddie Mac publishes the 15- and 30-year rates; every other term uses a rate calculated from those two, '
                                                                'labeled Calculated on Compare, Results and Data used.</span>') + '</div>')
    return ui.card('Calculations', f'<p>Current: {status}</p>' + ui.actions(preset_form, reset)
                   + f'<details class="review" open><summary>Adjust each value</summary>{custom}</details>'
                   + f'<h3>Loan terms</h3><p>Offered now: {ui.status_tag(offered + " years", "ok" if loan_terms.offered(repo) == list(loan_terms.DEFAULT) else "warn")}</p>{terms}', 'calculations',
                   note='The costs and loan rules every comparison uses. Visitors can still change the costs for their own comparison; these are the starting values. '
                        'Choose a preset, adjust any value, or restore the defaults. Percent values can be typed with or without %.')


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
                + ui.check('train', 'Train a new candidate after new data loads (only when no revisions are held and the data passed its checks)', p['train'])
                + '<div class="fields four">' + ui.field('Monthly update day (1–28)', ui.number('month_day', 1, 28, p['month_day']))
                + ui.field(f'Update time ({ui.escape(label)})', hours('refresh_hour', p['refresh_hour']))
                + ui.field('Weekly test day', '<select name="test_weekday">' + ''.join(f'<option value="{i}"{" selected" if p["test_weekday"] == i else ""}>{d}</option>' for i, d in enumerate(DAYS)) + '</select>')
                + ui.field(f'Weekly test time ({ui.escape(label)})', hours('test_hour', p['test_hour'])) + '</div>'
                + ui.field('Time zone for these times', '<select name="time_zone">' + ''.join(
                    f'<option value="{z}"{" selected" if p["time_zone"] == z else ""}>{ui.escape(z.replace("_", " "))}</option>' for z in (ZONES if p['time_zone'] in ZONES else (p['time_zone'],) + ZONES)) + '</select>',
                           'Times keep their local hour when daylight saving time starts or ends.'))
    return nxt + settings_form('settings/schedule', t, 'Save schedule', controls)


def gaps_form(repo, t):
    """Missing data points: chosen with the training settings because it decides which months are estimated."""
    gp = gap_policy.load(repo)
    return ('<h3>Missing data points</h3><p class="hint">Filled months are labeled Estimated and are never used to train or test the model. '
            'Longer gaps stay missing. Steady growth usually fits prices and rents better than a straight line. Run Update data to apply a change.</p>'
            + ui.form('settings/gaps', t, 'Save missing data settings', '<div class="fields two">'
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
        groups = {'site': '', 'layout': '', 'data': '', 'calc': '', 'alerts': '', 'help': '', 'advanced': ''}
        from marketmirror.operations import automation as _auto
        view = (_auto.load(repo, 'site_view') or {}).get('view', 'modern')
        choices = (('modern', 'As it is now: Day/Night/Eye comfort switch, button rows, sliders, chart types'),
                   ('week1', 'Week 1 proposal: the layout proposed in Week 1'),
                   ('classic', 'Classic: the original look'))
        groups['site'] += ui.card('Public site view', settings_form('settings/view', t, 'Save view', ui.field('How the public site looks', '<select name="view">' + ''.join(
                        f'<option value="{k}"{" selected" if view == k else ""}>{ui.escape(v)}</option>' for k, v in choices) + '</select>')), 'view',
                        note='Classic shows the public site in its original look: day mode only, drop-down lists instead of button rows and sliders, '
                             'line charts only, the original home title, and the page you are on highlighted in the links. '
                             'Week 1 proposal is Classic arranged as proposed in Week 1: Help, Status and Report a problem in the header, Admin sign in alone in the footer, '
                             'and the four details in one row. Every calculation and feature is the same in all three views. '
                             'Visitors see the change the next time a page loads. Use the preview under Site layout to see a view before saving it.',
                        status={'classic': ('Classic', 'warn'), 'week1': ('Week 1 proposal', 'warn')}.get(view, ('As it is now', 'ok')))
        groups['layout'] += layout_card(repo, t, view) + items_card(repo, t)
        from marketmirror.core import secrets as _secrets
        providers = (('FRED (Federal Reserve Bank of St. Louis)', _secrets.is_set(_secrets.FRED_KEY), 'Mortgage rates, inflation, the FHFA index and the economic indicators',
                      'Sign in to the server and run <code>python api/fred_key.py</code> from the backend folder. It asks for the key without showing it, tests it with FRED and saves it.'),
                     ('Zillow', True, 'Home values and rents', 'Public files; no key is needed.'),
                     ('Robert Shiller, Yale University', True, 'Stock returns and the long-run indicators', 'Public file; no key is needed.'))
        missing = [name for name, ready, _, _ in providers if not ready]
        rows = [[ui.escape(name), ui.status_tag('All set', 'ok') if ready else ui.status_tag('Needs setup', 'warn'), ui.escape(what),
                 f'<details><summary>{"Replace key" if ready and "FRED" in name else "Set up" if not ready else "Details"}</summary><p>{how}</p></details>'] for name, ready, what, how in providers]
        groups['data'] += ui.card('API settings', f'<details class="review"{" open" if missing else ""}><summary>'
                                  + ('All set: every data provider is ready' if not missing else 'Needs setup: ' + ui.escape(', '.join(missing))) + '</summary>'
                                  + ui.table(['Provider', 'Status', 'What it supplies', 'Edit or replace'], rows, 'Data providers')
                                  + '<p class="hint">Keys are kept only in the server\'s settings file, never in the database or on any page. No key or part of a key is ever shown here.</p></details>',
                                  'fred', note='The data update schedule and the missing-data rules are on <a href="/admin/data#schedule">Data updates</a>.',
                                  status=('All set', 'ok') if not missing else ('Needs setup', 'warn'))
        groups['calc'] += calculations_card(repo, t)
        e = email_settings(repo)
        groups['alerts'] += ui.card('Notifications', settings_form('settings/email', t, 'Save settings', ui.check('enabled', 'Send alerts by email', e['enabled'] and e['alerts']))
                        + ui.actions(ui.form('settings/test-email', t, 'Send test email', style='secondary')),
                        'email', note='Alerts always appear in Alerts. Email is optional and never used for sign-in. See <a href="/admin/instructions/Email.txt">Email.txt</a>.')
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
        groups['site'] += ui.card('Maintenance notices', listing + ui.form('settings/notice', t, 'Add maintenance notice', create), 'notices',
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
                                               'The database is backed up first, but model files are not in that backup. The public site then shows no model forecasts; comparisons continue '
                                               'the trend of the last ten years of data until a new model is trained, tested and approved.', 'Clear all models', True),
                                      disabled_reason=locked or (None if total else 'There are no saved models.')), 'clear-models',
                                      note=f'Saved models now: {ui.escape(summary)}. Use this to start over, for example after changing the model inputs. Downloaded data and settings are kept. '
                                           'To remove one model instead, use Delete on <a href="/admin/model-library">Models</a>.')
        plan = advanced.purge_plan(repo)
        scope = ui.table(['Table', 'Rows now', 'After the purge'], [[ui.escape(name), f'{n:,}', ui.status_tag('Kept (sign-in)', 'ok') if keep else ui.status_tag('Emptied', 'bad')]
                                                                    for name, n, keep in plan['tables']], 'What the purge changes')
        purge = ('<div class="danger-zone"><h3>Purge the application database</h3>'
                 f'<p>Every table is emptied except administrator sign-in (accounts, authenticators, recovery codes and sessions): {plan["emptied"]:,} rows in all, '
                 f'plus {plan["model_folders"]:,} model folders, the Model Tuning results and job output. Settings go back to their defaults. Backup files are kept.</p>'
                 '<p><strong>What visitors see afterward:</strong> the public site has no market data and no forecasts, so comparisons cannot run until you update data on '
                 'Data updates, then train, test and approve a model.</p>'
                 f'<details class="review"><summary>See every table and what happens to it</summary>{scope}</details>'
                 + ui.form('settings/advanced/purge-database', t, 'Purge the application database',
                           ui.check('confirm', 'I understand every table except sign-in is emptied, including the model in use and all market data', False)
                           + ui.field('Type PURGE to confirm', '<input name="word" autocomplete="off" required pattern="PURGE">') + ui.security_fields(), 'danger',
                           confirm=('Purge the application database?', 'A backup is made and checked first. Then every table except administrator sign-in is emptied, model files are deleted '
                                    'and settings go back to their defaults. The public site has no data or forecasts until you update data and approve a model.', 'Purge database', True),
                           disabled_reason=locked) + '</div>')
        groups['advanced'] += ui.card('Danger zone', purge, 'purge',
                                      note='Kept apart from everyday actions on purpose. To undo a purge, restore the backup made just before it on Backup and restore.')
        from marketmirror.admin.context import MAX_PARALLEL
        from marketmirror.operations import resources
        ctx.repo = repo
        slots = ctx.parallel_limit()
        groups['jobs'] = ui.card('Training and testing jobs', ui.form('settings/jobs', t, 'Save',
                                 '<div class="fields two">' + ui.field('Most training and testing jobs at once', ui.number('max_parallel', 1, MAX_PARALLEL, slots),
                                                                     f'1 to {MAX_PARALLEL}. Extra jobs wait in the queue and start by themselves, even when RAM is free.') + '</div>', 'secondary'),
                                 'jobs', note=f'Each job runs in its own process. The {resources.CEILING:.0f}% server RAM ceiling applies even when a slot is open: a job that would pass it waits. '
                                              'Data updates always run alone, never beside training or testing. Model Tuning has its own CPU limit on its page.')
        body = head + ui.tabs('settingsTabs', [('tab-site', 'Public site', groups['site']), ('tab-layout', 'Site layout (beta)', groups['layout']),
                                               ('tab-data', 'API settings', groups['data']), ('tab-calc', 'Calculations', groups['calc']),
                                               ('tab-jobs', 'Jobs', groups['jobs']), ('tab-alerts', 'Notifications', groups['alerts']), ('tab-advanced', 'Advanced', groups['advanced'])], 'Settings')
        return ctx.page('Settings', body, row, active='settings')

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
                # Each action shows its password and code boxes only after it is chosen, so the list stays easy to scan.
                actions = ui.actions(
                    '<details class="row-action"><summary class="btn btn-secondary">Reset sign-in…</summary>'
                    + ui.form('settings/accounts/reset', t, 'Reset sign-in', ui.hidden(username=name) + ui.security_fields(), 'secondary',
                              confirm=(f'Reset sign-in for {name}?', f'{name} gets a new temporary password and must set up a new password and authenticator. Their old phone and recovery codes stop working.', 'Reset sign-in', True))
                    + '</details>',
                    '<details class="row-action"><summary class="btn btn-danger">Remove…</summary>'
                    + ui.form('settings/accounts/remove', t, 'Remove account', ui.hidden(username=name) + ui.security_fields(), 'danger',
                              confirm=(f'Remove {name}?', f'{name} can no longer sign in. This cannot be undone. At least one other administrator who can sign in should remain.', 'Remove account', True))
                    + '</details>')
            rows.append([ui.escape(name), ui.status_tag(labels[status], 'ok' if status == 'active' else 'warn'), actions])
        add = ui.form('settings/accounts/add', t, 'Add administrator', ui.field('Username (3–32 lowercase letters, digits or underscores)',
                      '<input name="username" pattern="[a-z][a-z0-9_]{2,31}" maxlength="32" autocomplete="off" required>') + ui.security_fields(), 'primary',
                      confirm=('Add an administrator?', 'Market Mirror creates a temporary password and shows it once. Give the username and temporary password to the new administrator in person.', 'Add administrator', False))
        body += ui.card('Administrator accounts', '<div class="stack-on-phone">' + ui.table(['Username', 'Status', 'Actions'], rows, 'Administrator accounts') + '</div>', 'accounts',
                        note=f'Each administrator has their own password, authenticator and recovery codes. A new or reset account signs in with a temporary password '
                             f'(valid {enrollment.TEMPORARY_HOURS} hours) and then sets up their own password and authenticator. Use Reset sign-in for a lost phone or forgotten password.')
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
        try:
            values = calc_settings.preset(data['preset']) if data.get('preset') else data
            calc_settings.save(request.app.state.repo, values)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Calculation settings changed' + (f" to the {data['preset']} preset" if data.get('preset') else ''))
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
        return ctx.back('/admin/settings#tab-jobs')

    @router.post('/admin/settings/schedule')
    async def save_schedule(request: Request):
        _, data = await ctx.protected(request)
        try:
            automation.save_policy(request.app.state.repo, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Data update and test schedule changed')
        return ctx.back('/admin/data#schedule')

    @router.post('/admin/settings/view')
    async def save_view(request: Request):
        _, data = await ctx.protected(request)
        view = data.get('view', '')
        if view not in ('modern', 'classic', 'week1'):
            raise HTTPException(422, 'Choose As it is now, Week 1 proposal or Classic.')
        from marketmirror.operations import automation as _auto
        _auto.save(request.app.state.repo, 'site_view', {'view': view})
        request.app.state.repo.event('settings', f'Public site view set to {view}')
        return ctx.back('/admin/settings#view')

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
        form = await request.form(max_files=1, max_fields=4, max_part_size=page_items.MAX_BYTES + 1024)
        if not _secrets.compare_digest(str(form.get('token', '')), row['csrf']):
            raise HTTPException(403, 'This form has expired. Reload the page and try again.')
        upload = form.get('file')
        if upload is None or not hasattr(upload, 'read'):
            raise HTTPException(422, 'Choose a picture to upload.')
        try:
            ident = page_items.upload(request.app.state.repo, form.get('name'), await upload.read(), row['username'])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', f'Custom picture {ident} uploaded')
        return ctx.back('/admin/settings#items')

    @router.post('/admin/settings/images/delete')
    async def delete_image(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.web import page_items
        if not str(data.get('id', '')).isdigit() or not page_items.remove(request.app.state.repo, int(data['id'])):
            raise HTTPException(422, 'That picture is already gone.')
        request.app.state.repo.event('settings', f'Custom picture {data["id"]} deleted; its places use the original picture again')
        return ctx.back('/admin/settings#items')

    @router.post('/admin/settings/layout')
    async def save_layout(request: Request):
        _, data = await ctx.protected(request)
        import json
        from marketmirror.web import site_layout
        try:
            layout = json.loads(data.get('layout') or '{}')
            if not isinstance(layout, dict):
                raise ValueError('The layout could not be read. Reload the page and try again.')
            layout['beta'] = data.get('beta') == '1'
            site_layout.save(request.app.state.repo, layout)
        except (ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(422, str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else 'The layout could not be read.')
        request.app.state.repo.event('settings', 'Beta layout ' + ('turned on' if layout['beta'] else 'turned off') + ' and arrangement saved')
        return ctx.back('/admin/settings#layout')

    @router.post('/admin/settings/gaps')
    async def save_gaps(request: Request):
        _, data = await ctx.protected(request)
        try:
            gap_policy.save(request.app.state.repo, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('settings', 'Interpolation gap limit changed; run a data update to apply it')
        return ctx.back(ctx.same_site(request, '/admin/data') + '#schedule')

    @router.post('/admin/settings/email')
    async def save_email(request: Request):
        def change(repo, data):
            enabled = data.get('enabled') == '1'
            if enabled and not all(os.getenv(k, '').strip() for k in ('MM_EMAIL_ADDRESS', 'MM_EMAIL_APP_PASSWORD', 'MM_ADMIN_EMAILS')):
                raise ValueError('Set the email account and administrator inbox on the server first (Email.txt).')
            automation.save(repo, 'email_alerts', {'enabled': enabled, 'alerts': enabled})
        return await saved(request, change, 'Email notifications changed', 'email')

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
        return ctx.back('/admin/settings#tab-advanced')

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
        return ctx.back('/admin/settings#tab-advanced')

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
        from marketmirror.forecasting import settings_sweep
        if settings_sweep.state().get('status') in ('running', 'paused'):
            raise HTTPException(409, 'Stop Model Tuning first, then purge.')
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
        return ctx.back('/admin/settings#tab-advanced')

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
