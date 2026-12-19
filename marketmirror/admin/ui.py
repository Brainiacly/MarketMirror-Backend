# /marketmirror/admin/ui.py
"""Building blocks for the administrator pages: the page frame, sidebar, buttons, forms, tables and messages.

Every page uses these helpers so buttons, spacing and messages look and behave the same everywhere
(UI design: Interface Templates; Interface Objects, Actions and Icons)."""
import os
from html import escape
from string import Template
from fastapi.responses import HTMLResponse
from marketmirror.core.display_dates import display_dates

# Sidebar sections: the windows of the Administrator Window Navigation Diagram (Figure 22).
SECTIONS = (('dashboard', '/admin', 'Dashboard', '▦'), ('data', '/admin/data', 'Data updates', '⇅'),
            ('held', '/admin/held', 'Held revisions', '∥'), ('models', '/admin/models', 'Training', '◈'), ('testing', '/admin/testing', 'Testing', '◎'), ('library', '/admin/model-library', 'Models', '▤'),
            ('tests', '/admin/tests', 'Tests and logs', '✓'), ('alerts', '/admin/alerts', 'Alerts', '!'), ('messages', '/admin/messages', 'Messages', '✉'),
            ('settings', '/admin/settings', 'Settings', '⚙'), ('accounts', '/admin/accounts', 'Accounts', '☺'),
            ('backups', '/admin/backups', 'Backup and restore', '⟲'), ('learn', '/admin/learn', 'Learn', '?'))
# The model workflow in order; these sidebar items carry their step number.
STEPS = {'data': 1, 'held': 2, 'models': 3, 'testing': 4, 'library': 5}


def public_site():
    """Where RETURN TO MARKET MIRROR and CANCEL lead: the public website."""
    return (os.getenv('MM_PUBLIC_SITE_URL', '').strip() or (os.getenv('MM_LOCAL_FRONTEND_ORIGIN', '').strip() + '/' if os.getenv('MM_LOCAL_FRONTEND_ORIGIN', '').strip() else '')
            or 'https://brainiacly.github.io/MarketMirror/')


HEADERS = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY'}


def page(root, title, body, row=None, status=200, active=None):
    template = Template((root / 'admin_ui' / 'templates' / 'shell.html').read_text(encoding='utf-8'))
    if row:
        links = ''.join(f'<a href="{href}" title="{label}"{" aria-current=\"page\"" if key == active else ""}>{f'<span class="step-num" aria-label="Step {STEPS[key]}">{STEPS[key]}</span>' if key in STEPS else '<span class="step-num blank" aria-hidden="true"></span>'}<span class="icon" aria-hidden="true">{icon}</span>'
                        f'<span class="label">{label}</span></a>' for key, href, label, icon in SECTIONS)
        sidebar = ('<aside class="sidebar" id="sidebar"><button class="sidebar-toggle" type="button" id="sidebarToggle" aria-expanded="true" aria-controls="sidebarNav">'
                   '<span class="icon" aria-hidden="true">«</span><span class="label">Collapse sidebar</span></button>'
                   f'<nav id="sidebarNav" aria-label="Administration">{links}</nav></aside>')
        name = str(row['username'])
        account = (f'<a class="top-link" href="{escape(public_site())}" data-keep-theme title="Open the public site; you stay signed in here">'
                   '<span aria-hidden="true">⌂</span><span class="top-link-text">&nbsp;Main site</span></a>'
                   f'<span class="who" title="Signed in"><span class="avatar" aria-hidden="true">{escape(name[:1].upper())}</span>'
                   f'<span class="visually-hidden">Signed in as </span><span class="who-name">{escape(name[:1].upper() + name[1:])}</span></span>'
                   + form('logout', row['csrf'], 'Sign out', style='secondary'))
        layout = 'with-sidebar'
    else:
        sidebar, layout = '', 'no-sidebar'
        account = f'<a class="top-link" href="{escape(public_site())}" data-keep-theme><span aria-hidden="true">⌂</span>&nbsp;Main site</a>'
    home = '/admin' if row else escape(public_site())
    # Every signed-in page shows a progress bar under the top bar while a data, training or test job runs.
    jobbar = ('<div class="job-bar" id="jobBar" data-url="/admin/job" hidden><div class="job-bar-text"><span class="job-dot" aria-hidden="true"></span>'
              '<strong id="jobBarTitle">Working</strong><span id="jobBarDetail" role="status" aria-live="polite"></span>'
              '<a href="/admin/models#train-model" id="jobBarLink">Watch</a></div><div class="job-bar-track"><div class="job-bar-fill" id="jobBarFill"></div></div></div>') if row else ''
    # The page title sits in the middle of the top bar (like the public site) to give the page more room.
    import re as _re
    found = _re.search(r'<h1[^>]*>(.*?)</h1>', body, _re.S)
    toptitle = ''
    if found:
        toptitle = f'<h1 class="top-title">{found.group(1)}</h1>'
        body = body[:found.start()] + body[found.end():]
        body = body.replace('<div class="page-head"></div>', '')
    if row and active in STEPS:
        # The model workflow as numbered tabs across the top of each step's page.
        steps = sorted((STEPS[key], key, href, label) for key, href, label, _ in SECTIONS if key in STEPS)
        strip = ''.join(f'<a href="{href}" class="wf-step"{" aria-current=\"step\"" if key == active else ""}><span class="wf-num">{n}</span>{escape(label)}</a>'
                        for n, key, href, label in steps)
        body = f'<nav class="workflow-tabs" aria-label="Model workflow steps">{strip}</nav>' + body
    html = template.substitute(title=escape(title), sidebar=sidebar, account=account, body=body, layout=layout, home=home, jobbar=jobbar, toptitle=toptitle)
    return HTMLResponse(html, status_code=status, headers=HEADERS)


def heading(title, intro=''):
    return f'<div class="page-head"><h1>{escape(title)}</h1>{f"<p>{intro}</p>" if intro else ""}</div>'


def tabs(ident, parts, label):
    """Tabs: parts is [(id, title, html)]. One panel shows at a time (admin.mjs initTabs); a link to a section inside a
    panel opens that panel. Without scripts every panel shows, one after another."""
    head = ''.join(f'<button type="button" role="tab" id="tab-{escape(pid)}" aria-controls="{escape(pid)}" aria-selected="{"true" if n == 0 else "false"}"'
                   f'{"" if n == 0 else " tabindex=-1"}>{escape(title)}</button>' for n, (pid, title, _) in enumerate(parts))
    panels = ''.join(f'<div class="tab-panel" role="tabpanel" id="{escape(pid)}" aria-labelledby="tab-{escape(pid)}" tabindex="0">{html}</div>' for pid, _, html in parts)
    return f'<div class="tabs" id="{escape(ident)}" data-tabs><div class="tab-list" role="tablist" aria-label="{escape(label)}">{head}</div>{panels}</div>'


def card(title, body, ident='', note='', status=None):
    """status=(label, kind) puts a status tag beside the title."""
    tag = f' {status_tag(*status)}' if status else ''
    return (f'<section class="card"{f" id=\"{ident}\"" if ident else ""}><div class="card-head"><h2>{escape(title)}{tag}</h2>'
            f'{f"<p>{note}</p>" if note else ""}</div>{body}</section>')


def form(action, token, label, extra='', style='primary', confirm=None, disabled_reason=None):
    """A POST form with the CSRF token. confirm=(title, message, action, danger) asks first (UI design: confirmation messages).
    disabled_reason shows the button greyed out with the reason next to it (constraint-based design)."""
    attrs = ''
    if confirm:
        title, message, action_label, danger = confirm
        attrs = (f' data-confirm-title="{escape(title)}" data-confirm="{escape(message)}" data-confirm-action="{escape(action_label)}"'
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
    return (f'<div class="output"><div class="output-head"><strong>{escape(label)}</strong>'
            f'<span class="output-buttons"><button class="btn btn-secondary" type="button" data-copy="{ident}">Copy output</button>'
            f'<button class="btn btn-secondary" type="button" data-clear="{ident}" title="Clears this view; the saved log is not changed">Clear output</button></span></div>'
            f'<pre id="{ident}" class="log" tabindex="0">{escape(text)}</pre></div>')


def field(label, control, note=''):
    return f'<label class="field"><span class="field-label">{escape(label)}</span>{control}{f"<span class=\"note\">{escape(note)}</span>" if note else ""}</label>'


def number(name, lo, hi, value, step=1):
    return f'<input type="number" name="{name}" min="{lo}" max="{hi}" step="{step}" value="{escape(str(value))}" required>'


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
