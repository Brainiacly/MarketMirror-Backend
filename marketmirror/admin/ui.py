# /marketmirror/admin/ui.py
"""Building blocks for the administrator pages: the page frame, sidebar, buttons, forms, tables and messages."""
import os
from html import escape
from string import Template
from fastapi.responses import HTMLResponse
from marketmirror.core.display_dates import display_dates

# The sidebar is the Dashboard and the eight windows of the report's Figure 30, in the same order (Figure 34).
# A window with more than one page shows them as tabs across its top. Every page keeps its own address.
# Each item: (key, address, short sidebar label of one or two words, the window's full name shown on hover and as its page title, icon).
SECTIONS = (('dashboard', '/admin', 'Dashboard', 'Dashboard', '▦'), ('data', '/admin/data', 'Data', 'Data updates', '⇅'),
            ('workflow', '/admin/models', 'Models', 'Models', '◈'), ('tests', '/admin/tests', 'Tests', 'System tests and logs', '✓'), ('alerts', '/admin/alerts', 'Alerts', 'Alerts', '!'),
            ('settings', '/admin/settings', 'Settings', 'Settings', '⚙'), ('accounts', '/admin/accounts', 'Accounts', 'Accounts', '☺'), ('backups', '/admin/backups', 'Backups', 'Backup and restore', '⟲'))
# Settings > Site look > Admin sidebar: what each sidebar item shows.
SIDEBAR_SHOWS = {'both': 'Icons and words', 'words': 'Words only', 'icons': 'Icons only'}
# The tabs inside Models, in order: (key, address, label, None: unnumbered).
WORKFLOW = (('models', '/admin/models', 'Train', None), ('testing', '/admin/testing', 'Test', None), ('search', '/admin/search', 'Search', None), ('designs', '/admin/designs', 'Designs', None), ('library', '/admin/model-library', 'Saved models', None), ('audit', '/admin/audit', 'Score check', None))
STEPS = {key: n for key, _, _, n in WORKFLOW}
# Each section's tabs: section -> ((page key, address, label), ...). A section with one page has no tab strip.
GROUPS = {'data': (('data', '/admin/data', 'Update data'), ('held', '/admin/held', 'Held revisions'), ('sources', '/admin/sources', 'Sources and rules')),
          'workflow': tuple((key, href, label) for key, href, label, _ in WORKFLOW),
          'alerts': (('alerts', '/admin/alerts', 'Alerts'), ('messages', '/admin/messages', 'Visitor reports'))}
SECTION_OF = {key: section for section, pages in GROUPS.items() for key, *_ in pages}
IN_WORKFLOW = {key for key, *_ in WORKFLOW}


PUBLIC_SITE = 'https://brainiacly.github.io/MarketMirror/'


def public_site():
    """Where Main site, Cancel and signing out lead: the public website on GitHub Pages. A local preview address (MM_LOCAL_FRONTEND_ORIGIN) is used
    only on a development computer, never on the production server, and MM_PUBLIC_SITE_URL must be an https address."""
    chosen = os.getenv('MM_PUBLIC_SITE_URL', '').strip()
    if chosen.startswith('https://'):
        return chosen if chosen.endswith('/') else chosen + '/'
    local = os.getenv('MM_LOCAL_FRONTEND_ORIGIN', '').strip()
    if local and os.getenv('MM_DEPLOYMENT', 'development').strip().lower() == 'development':
        return local + '/'
    return PUBLIC_SITE


HEADERS = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY'}


def job_running():
    """Replaced by the admin context with a check of its running jobs."""
    return False


def page(root, title, body, row=None, status=200, active=None, logo=None, sidebar_shows='both'):
    template = Template((root / 'admin_ui' / 'templates' / 'shell.html').read_text(encoding='utf-8'))
    if row:
        current = SECTION_OF.get(active, active)
        held = int(row.get('held') or 0) if hasattr(row, 'get') else 0
        links = ''.join(f'<a href="{href}" title="{name}" aria-label="{name}"{" aria-current=\"page\"" if key == current else ""}><span class="icon" aria-hidden="true">{icon}</span>'
                        f'<span class="label">{label}</span>' + (f'<span class="nav-count"><span aria-hidden="true">{held}</span><span class="visually-hidden">{held} held revisions waiting</span></span>' if key == 'data' and held else '') + '</a>'
                        for key, href, label, name, icon in SECTIONS)
        sidebar = ('<aside class="sidebar" id="sidebar"><button class="sidebar-toggle" type="button" id="sidebarToggle" aria-expanded="true" aria-controls="sidebarNav" title="Collapse sidebar">'
                   '<span class="icon" aria-hidden="true">«</span><span class="label">Collapse sidebar</span></button>'
                   f'<nav id="sidebarNav" aria-label="Administration">{links}</nav></aside>')
        name = str(row['username'])
        account = (f'<a class="top-link" href="{escape(public_site())}?admin=1" data-keep-theme title="Open the public site; you stay signed in here">'
                   '<span aria-hidden="true">⌂</span><span class="top-link-text">&nbsp;Site</span></a>'
                   f'<span class="who" title="Signed in"><span class="avatar" aria-hidden="true">{escape(name[:1].upper())}</span>'
                   f'<span class="visually-hidden">Signed in as </span><span class="who-name">{escape(name[:1].upper() + name[1:])}</span></span>'
                   + form('logout', row['csrf'], 'Logout', style='secondary'))
        layout = 'with-sidebar' + ('' if sidebar_shows not in ('words', 'icons') else f' side-{sidebar_shows}')
    else:
        sidebar, layout = '', 'no-sidebar'
        account = f'<a class="top-link" href="{escape(public_site())}" data-keep-theme title="Open the public site"><span aria-hidden="true">⌂</span>&nbsp;Site</a>'
    home = '/admin' if row else escape(public_site())
    # Every signed-in page shows a progress bar under the top bar while a data, training or test job runs.
    # Drawn already showing while a job runs, so the page does not drop down when the first progress check comes back.
    jobbar = (f'<div class="job-bar" id="jobBar" role="region" aria-label="Job progress" data-url="/admin/job"{"" if job_running() else " hidden"}><div class="job-bar-text"><span class="job-dot" aria-hidden="true"></span>'
              '<strong id="jobBarTitle">Working</strong><span id="jobBarDetail" role="status" aria-live="polite"></span>'
              '<span class="job-bar-step" id="jobBarStep" hidden><button type="button" id="jobBarPrev" aria-label="Previous job">‹</button>'
              '<span id="jobBarCount"></span><button type="button" id="jobBarNext" aria-label="Next job">›</button></span>'
              '<a href="/admin/models#train-model" id="jobBarLink">Watch</a></div><div class="job-bar-track"><div class="job-bar-fill" id="jobBarFill"></div></div></div>') if row else ''
    # The page title sits in the middle of the top bar (like the public site) to give the page more room.
    import re as _re
    found = _re.search(r'<h1[^>]*>(.*?)</h1>', body, _re.S)
    toptitle = ''
    if found:
        toptitle = f'<h1 class="top-title">{found.group(1)}</h1>'
        body = body[:found.start()] + body[found.end():]
        body = body.replace('<div class="page-head"></div>', '')
    if row and active in SECTION_OF:
        # The pages of this window as tabs across the top.
        section = SECTION_OF[active]
        name = next(full for key, _, _, full, _ in SECTIONS if key == section)
        strip = ''.join(f'<span class="wf-tab"><a href="{href}" class="wf-step"{" aria-current=\"page\"" if key == active else ""}>{escape(label)}</a></span>'
                        for key, href, label in GROUPS[section])
        body = f'<nav class="workflow-tabs" aria-label="{escape(name)}">{strip}</nav>' + body
    site = escape(public_site())
    # The same footer as the public site: one bar across the bottom of the window on every page, with the mark, the note and short links.
    links = (f'<a href="{site}index.html#about" data-keep-theme>About</a><a class="footer-credits" href="{site}credits.html" data-keep-theme>Credits and licenses</a>'
             + ('<a href="/admin/learn">Learn</a>' if row else ''))
    footer = ('<footer class="site-footer admin-footer"><span class="footer-note"><img class="footer-mark" src="/static/brand.png" alt="" width="28" height="28">'
              'Market Mirror is an educational simulator, not financial advice.</span>'
              f'<nav class="footer-links" aria-label="Site information">{links}</nav></footer>')
    html = template.substitute(title=escape(title), sidebar=sidebar, account=account, body=body, layout=layout, home=home, jobbar=jobbar, toptitle=toptitle, footer=footer)
    if logo:
        # A logo chosen in Settings > Pictures and charts replaces the built-in one in the top bar.
        html = html.replace('<img src="/static/brand.png" alt="" width="40" height="40">', f'<img class="custom-logo" src="{escape(logo)}" alt="" height="40">', 1)
    return HTMLResponse(html, status_code=status, headers=HEADERS)


def heading(title, intro=''):
    return f'<div class="page-head"><h1>{escape(title)}</h1>{f"<p>{intro}</p>" if intro else ""}</div>'


def tabs(ident, parts, label):
    """Tabs: parts is [(id, title, html)]."""
    head = ''.join(f'<button type="button" role="tab" id="tab-{escape(pid)}" aria-controls="{escape(pid)}" aria-selected="{"true" if n == 0 else "false"}"'
                   f'{"" if n == 0 else " tabindex=-1"}>{escape(title)}</button>' for n, (pid, title, _) in enumerate(parts))
    panels = ''.join(f'<div class="tab-panel" role="tabpanel" id="{escape(pid)}" aria-labelledby="tab-{escape(pid)}" tabindex="0">{html}</div>' for pid, _, html in parts)
    return f'<div class="tabs" id="{escape(ident)}" data-tabs><div class="tab-list" role="tablist" aria-label="{escape(label)}">{head}</div>{panels}</div>'


def card(title, body, ident='', note='', status=None):
    """status=(label, kind) puts a status tag beside the title."""
    tag = f' {status_tag(*status)}' if status else ''
    return (f'<section class="card"{f" id=\"{ident}\"" if ident else ""}><div class="card-head"><h2>{escape(title)}{tag}</h2>'
            f'{f"<p>{note}</p>" if note else ""}</div>{body}</section>')


def form(action, token, label, extra='', style='primary', confirm=None, disabled_reason=None, land=None):
    """A POST form with the CSRF token. land: the id of the part of the page to show after it is sent."""
    attrs = f' data-land="{escape(land)}"' if land else ''
    if confirm:
        title, message, action_label, danger = confirm
        attrs += (f' data-confirm-title="{escape(title)}" data-confirm="{escape(message)}" data-confirm-action="{escape(action_label)}"'
                 f'{" data-danger" if danger else ""}')
    disabled = f' disabled aria-describedby="why-{escape(action.replace("/", "-"))}"' if disabled_reason else ''
    why = f'<p class="why" id="why-{escape(action.replace("/", "-"))}">{escape(disabled_reason)}</p>' if disabled_reason else ''
    return (f'<form method="post" action="/admin/{action}"{attrs}><input type="hidden" name="token" value="{escape(token)}">'
            f'{extra}<button class="btn btn-{style}"{disabled}>{escape(label)}</button>{why}</form>')


def hidden(**values):
    return ''.join(f'<input type="hidden" name="{escape(k)}" value="{escape(str(v))}">' for k, v in values.items())


def actions(*parts):
    return '<div class="actions">' + ''.join(parts) + '</div>'


def table(headers, rows, caption=''):
    head = ''.join(f'<th scope="col">{escape(h)}</th>' for h in headers)
    body = ''.join('<tr>' + ''.join(f'<td>{cell}</td>' for cell in r) + '</tr>' for r in rows)
    cap = f'<caption class="visually-hidden">{escape(caption)}</caption>' if caption else ''
    return f'<div class="table-wrap" tabindex="0" role="region" aria-label="{escape(caption or headers[0])}"><table>{cap}<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def status_tag(label, kind='neutral'):
    """Descriptive labels, not color alone: kind is ok, warn, bad or neutral."""
    return f'<span class="tag {kind}">{escape(label)}</span>'


def message(text, kind='info'):
    return f'<p class="message {kind}" role="status">{text}</p>'


def output(ident, text, label='Output'):
    """Selectable diagnostic output with a Copy output button (UI design: Alerts and Operational Logs)."""
    return (f'<details class="output"><summary class="output-head"><strong>{escape(label)}</strong><span class="hint">Show or hide the full output</span></summary>'
            f'<span class="output-buttons"><button class="btn btn-secondary" type="button" data-copy="{ident}" aria-label="Copy {escape(label.lower())}">Copy</button>'
            f'<button class="btn btn-secondary" type="button" data-clear="{ident}" title="Clears this view; the saved log is not changed" aria-label="Clear this view of {escape(label.lower())}">Clear</button></span>'
            f'<pre id="{ident}" class="log" role="log" tabindex="0" aria-label="{escape(label)} (scrolls inside this box)">{escape(text)}</pre></details>')


def field(label, control, note=''):
    return f'<label class="field"><span class="field-label">{escape(label)}</span>{control}{f"<span class=\"note\">{escape(note)}</span>" if note else ""}</label>'


def info(label, text):
    """A small "i" button that opens a short explanation (the browser's built-in popover: click, tap or Enter opens it; Esc, a tap outside or Close
    shuts it; no script). Allowed inside a sentence or a note, so it can sit right beside what it explains."""
    import hashlib
    ident = 'info-' + hashlib.sha1((label + text).encode()).hexdigest()[:10]
    flat = (text.replace('<p>', '').replace('</p>', '<br><br>').replace('<ul>', '').replace('</ul>', '').replace('<li>', '• ').replace('</li>', '<br>'))
    while flat.endswith('<br>'):
        flat = flat[:-4]
    return (f'<button type="button" class="info-tip" popovertarget="{ident}" aria-label="{escape(label)}" title="{escape(label)}"><span aria-hidden="true">i</span></button>'
            f'<span id="{ident}" popover class="info-text" role="note"><strong class="info-title">{escape(label)}</strong><br>{flat}'
            f'<br><button type="button" class="btn btn-secondary info-close" popovertarget="{ident}" popovertargetaction="hide">Close</button></span>')


def dialog(label, title, content, style='secondary', intro=''):
    """A button that opens a centered panel over the page (the browser's popover: no script). Used for row actions so their boxes span a readable
    width instead of squeezing into one table column."""
    import hashlib
    ident = 'dlg-' + hashlib.sha1((label + title + content).encode()).hexdigest()[:10]
    lead = f'<p class="note">{intro}</p>' if intro else ''
    return (f'<button type="button" class="btn btn-{style} dialog-open" popovertarget="{ident}">{escape(label)}</button>'
            f'<div id="{ident}" popover class="action-dialog" role="dialog" aria-labelledby="{ident}-t">'
            f'<div class="dialog-head"><h2 id="{ident}-t">{escape(title)}</h2>'
            f'<button type="button" class="dialog-x" popovertarget="{ident}" popovertargetaction="hide" aria-label="Close">×</button></div>'
            f'{lead}{content}</div>')


def exact(value, scale=1):
    """A stored number written out in full for an editable box: every digit kept, no exponent, no float noise (1.2000000000000002 -> 1.2).
    The short format :g keeps only six digits, so 1,209,751 became 1.20975e+06 and saved back as 1,209,750."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    text = f'{round(value * scale, 10):.10f}'.rstrip('0').rstrip('.')
    return '0' if text in ('-0', '') else text


def number(name, lo, hi, value, step=1):
    return f'<input type="number" name="{name}" min="{lo}" max="{hi}" step="{step}" value="{escape(str(value))}" required>'


def pick_tools(group, delete_form=None, delete_label='Delete selected', more=''):
    """Select all and Clear for a group of checkboxes (data-pick="group"), with a count; the delete button, and any buttons in more, stay off until one is ticked."""
    delete = f'<button class="btn btn-danger" form="{escape(delete_form)}" data-pick-needs disabled>{escape(delete_label)}</button>' if delete_form else ''
    return (f'<div class="pick-tools" data-pick-tools="{escape(group)}"><button class="btn btn-secondary" type="button" data-pick-all>Select all</button>'
            f'<button class="btn btn-secondary" type="button" data-pick-none>Clear</button>{more}{delete}<span class="hint" data-pick-count aria-live="polite">None selected</span></div>')


def check(name, label, on):
    return f'<label class="check"><input type="checkbox" name="{name}" value="1"{" checked" if on else ""}> {escape(label)}</label>'


def security_fields():
    return ('<div class="fields two">' + field('Your password', '<input name="password" type="password" autocomplete="current-password" required>')
            + field('Your authenticator or recovery code', '<input name="code" autocomplete="one-time-code" required maxlength="14">') + '</div>')


def local_time(value):
    """Stored times are UTC; show them in the site's time zone (MM_DISPLAY_TZ, default Pacific)."""
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    text = str(value).strip().replace('Z', '+00:00')
    if len(text) < 16 or not text[10:11] in ('T', ' '):
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        zone = ZoneInfo(os.getenv('MM_DISPLAY_TZ', 'America/Los_Angeles') or 'UTC')
    except Exception:
        zone = timezone.utc
    return moment.astimezone(zone)


def when(value, short=False):
    if not value:
        return 'Not yet'
    moment = local_time(value)
    if moment is None:
        text = str(value)
        return escape(display_dates(text[:10] if short else text[:16].replace('T', ' ')))
    if short:
        return escape(display_dates(moment.strftime('%Y-%m-%d')))
    return escape(display_dates(moment.strftime('%Y-%m-%d %H:%M')) + ' ' + (moment.tzname() or ''))
