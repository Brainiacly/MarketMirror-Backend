# /marketmirror/admin/pages/recovery.py
"""BACKUP & RECOVERY: database backups (CREATE BACKUP, RESTORE BACKUP with a confirmation that names the backup) and previous approved models (RESTORE MODEL after review and confirmation)."""
from datetime import datetime
from urllib.parse import quote
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from marketmirror.database import read
from marketmirror.admin import ui
from marketmirror.admin.context import COOKIE
from marketmirror.admin.pages.models import accuracy


def mb(n):
    return f'{n / 1e9:.2f} GB' if n >= 1e9 else f'{n / 1e6:.1f} MB' if n >= 1e5 else f'{n / 1e3:.0f} KB'


def _bar(parts, label):
    total = sum(v for _, v, _ in parts) or 1
    bar = ''.join(f'<span style="flex:{max(v / total, .004):.4f};background:{c}" title="{ui.escape(n)}: {mb(v)}"></span>' for n, v, c in parts)
    keys = ''.join(f'<li><span class="swatch" style="background:{c}"></span>{ui.escape(n)} <strong>{mb(v)}</strong> ({v / total * 100:.1f}%)</li>' for n, v, c in parts)
    return f'<div class="stack-bar" role="img" aria-label="{ui.escape(label)}">{bar}</div><ul class="stack-keys">{keys}</ul>'


def storage_chart(use):
    """Two bars: the whole disk (used and free), then what Market Mirror itself uses, each on its own scale so small parts stay visible."""
    used = use['backups'] + use['models'] + use['other']
    out = f'<p class="big-number">{mb(used)} <small>used by Market Mirror</small></p>'
    if use.get('free') is not None and use.get('disk'):
        taken = max(0, use['disk'] - use['free'])
        out += '<h3>Whole disk</h3>' + _bar([('Used', taken, '#64748b'), ('Free', use['free'], 'var(--surface-grey)')], 'Whole disk: used and free')
    out += '<h3>Within Market Mirror</h3>' + _bar([('Backups', use['backups'], '#3b82f6'), ('Models', use['models'], '#8b5cf6'), ('Other program files', use['other'], '#14b8a6')],
                                                  'Market Mirror storage by kind')
    return out


def memory_chart(ram, users):
    """Server memory now, and what is using it. The site keeps its forecasting library loaded so pages and jobs start fast, so some memory is
    always in use even when nothing runs."""
    total = ram.get('total_mb') or 0
    out = f'<p class="big-number">{ram.get("percent", 0):.0f}% <small>of {total / 1024:.1f} GB in use</small></p>' if total else '<p>Memory could not be read on this server.</p>'
    if total:
        used = ram.get('used_mb', 0)
        out += '<h3>Whole server</h3>' + _bar([('In use', used * 2**20, '#64748b'), ('Free', max(0, total - used) * 2**20, 'var(--surface-grey)')], 'Server memory: in use and free')
    if users:
        colors = ('#3b82f6', '#8b5cf6', '#14b8a6', '#f59e0b', '#ef4444', '#94a3b8')
        out += '<h3>What is using it</h3>' + _bar([(label, mbs * 2**20, colors[i % len(colors)]) for i, (label, mbs) in enumerate(users)], 'Server memory by program')
    return out


def backup_check(path):
    """Complete when the dump ends with the line mysqldump writes after the last table."""
    try:
        with path.open('rb') as f:
            f.seek(max(0, path.stat().st_size - 400))
            tail = f.read()
    except OSError:
        return ui.status_tag('Cannot read', 'bad')
    return ui.status_tag('Complete', 'ok') if b'Dump completed' in tail else ui.status_tag('Incomplete', 'bad')


def created(path):
    from marketmirror.admin.ui import local_time
    moment = local_time(datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat())
    return ui.escape(moment.strftime('%Y-%m-%d %H:%M:%S ') + (moment.tzname() or '')) if moment else ui.when(datetime.fromtimestamp(path.stat().st_mtime).isoformat())


def delete_form(t, name, newest, locked):
    if newest:
        return '<span class="hint">Protected copy, always kept</span>'
    return ui.form('recovery/delete', t, 'Delete', ui.hidden(backup=name), 'danger',
                   confirm=('Delete this backup?', f'{name} is removed from the server. This cannot be undone.', 'Delete backup', True), disabled_reason=locked)


def restore_form(t, name, locked, compact=False):
    """Restore asks for the password and a code only after it is opened, so the list stays easy to scan."""
    inner = (ui.hidden(backup=name) + ui.check('confirm', 'I understand this replaces every table in the current database', False) + ui.security_fields())
    form = ui.form('recovery/restore', t, 'Restore backup', inner, 'danger',
                   confirm=('Restore this backup?', f'Every table is replaced with {name}. A backup of the current database is made first, and you will be signed out.', 'Confirm restore', True),
                   disabled_reason=locked)
    return ui.dialog('Restore', f'Restore {name}', form, intro='Every table is replaced with this backup. A backup of the current database is made first.') if compact else form


def models_table(models, label, pick=None):
    """Models on record (from the database or a backup): what each was, its size settings and inputs, its last test's errors, and whether its files are still here.
    pick=(form id, group): a Select column whose boxes belong to that form."""
    from marketmirror.operations.record_view import STATE_WORDS, FORECASTS
    from marketmirror.data import indicators
    from marketmirror.admin.pages.data import SERIES
    if not models:
        return '<p>No models on record.</p>'

    def errors(m):
        shown = []
        for k in FORECASTS:
            e = m['errors'].get(k) or {}
            if e.get('lstm') is not None:
                unit = ' pts' if k == 'stock' else '%'
                beat = e.get('baseline') is not None and e['lstm'] < e['baseline']
                shown.append(f'<li>{ui.escape(SERIES.get(k, k))}: LSTM {e["lstm"]:.2f}{unit}'
                             + (f' vs baseline {e["baseline"]:.2f}{unit} ' + (ui.status_tag('beat', 'ok') if beat else ui.status_tag('missed', 'bad')) if e.get('baseline') is not None else '') + '</li>')
        return f'<details class="row-more"><summary>Test errors</summary><ul class="plain">{"".join(shown)}</ul></details>' if shown else '<span class="hint">Not tested</span>'

    def settings(m):
        lr = f'{float(m["learning_rate"]):.3g}' if m.get('learning_rate') not in (None, '') else '?'
        return ui.escape(f'{m["layers"]} × {m["hidden"]} units, lookback {m["lookback"]}, alpha {lr}, seed {m["seed"]}')

    def where(m):
        if m['state'] != 'deleted' and m['files_on_server']:
            return f'<a href="/admin/models/{ui.escape(m["id"])}">Open model</a>'
        return ui.status_tag('Files deleted: record only', 'neutral') if m['state'] == 'deleted' else ui.status_tag('Not on the server now', 'warn')
    rows = [[ui.escape(m['name']), ui.status_tag(STATE_WORDS.get(m['state'], m['state']), 'ok' if m['state'] == 'approved' else 'bad' if m['state'] in ('rejected', 'deleted') else 'neutral'),
             ui.escape(m['made'][:16]), settings(m), ui.escape(', '.join(indicators.names(m['inputs'])) or 'none'), errors(m), where(m)] for m in models]
    heads = ['Model', 'State', 'Made', 'Size settings', 'Extra inputs', 'Last test', 'Now']
    if pick:
        form, group = pick
        rows = [[f'<input type="checkbox" name="pick_{ui.escape(m["id"])}" value="1" form="{ui.escape(form)}" data-pick="{ui.escape(group)}" aria-label="Select {ui.escape(m["name"])}">'] + r
                for m, r in zip(models, rows)]
        heads = ['Select'] + heads
    return ui.table(heads, rows, label)


def register(router, ctx):
    @router.get('/admin/backups')
    def recovery_page(request: Request):
        row = ctx.require(request)
        t = row['csrf']
        from marketmirror.operations import backup_tools
        from marketmirror.forecasting.five_series import BASELINE_POLICY
        backups = backup_tools.available_backups()[:30]
        from marketmirror.operations import record_view

        def holds(b):
            try:
                return ui.escape(record_view.words(record_view.backup_summary(b)))
            except Exception:  # an unreadable file still lists; Check says why
                return '<span class="hint">Could not be read</span>'

        why = backup_tools.reasons()
        good = next((b for b in backups if backup_tools.complete(b)), None)
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        body = ui.heading('Backup and restore', 'The database is backed up once a day when something changed, before every data load and before every restore, '
                          'and kept for 90 days. A backup holds the database: every model\'s record, settings and test scores, the data and the forecasts. '
                          'Model weight files are not in it; export a model on Saved models to keep its files.')
        if good:
            body += ui.card('Latest verified restore point', f'<p class="big-number">{created(good)}</p><p>{ui.escape(why.get(good.name, "Reason not recorded").capitalize())} · {mb(good.stat().st_size)} · {backup_check(good)}</p>'
                            + ui.actions(f'<a class="btn btn-secondary" href="/admin/backups/view?backup={quote(good.name)}">Open and check</a>', restore_form(t, good.name, locked, compact=True)),
                            'latest', note='The newest complete copy. It is protected and cannot be deleted here. Restoring replaces every table in the database; '
                                           'to change only the model in use, restore a model under Previous approved models instead.')
        if backups:
            token = f'<input type="hidden" name="token" value="{ui.escape(t)}">'
            rows = []
            for i, b in enumerate(backups):
                pick = (f'<input type="checkbox" name="pick" form="backupDelete" value="{ui.escape(b.name)}" data-pick="backups" data-latest="{"yes" if i == 0 else "no"}" '
                        f'aria-label="Select the backup from {created(b)}">')
                kept = i == 0 or b == good
                rows.append([pick, f'<a href="/admin/backups/view?backup={quote(b.name)}">{created(b)}</a>' + (' ' + ui.status_tag('Latest', 'ok') if i == 0 else '')
                             + (' ' + ui.status_tag('Latest verified', 'ok') if b == good and i != 0 else ''),
                             ui.escape(why.get(b.name, 'Not recorded').capitalize()), holds(b), backup_check(b), mb(b.stat().st_size), f'<small>{ui.escape(b.name)}</small>',
                             ui.actions(f'<a class="btn btn-secondary" href="/admin/backups/view?backup={quote(b.name)}">Open</a>', restore_form(t, b.name, locked, compact=True),
                                        delete_form(t, b.name, kept, locked))])
            restore = (f'<details class="bulk-restore" id="backupRestore"><summary class="btn btn-secondary" aria-disabled="true">Restore selected</summary>'
                       f'<form method="post" action="/admin/recovery/restore" data-confirm-title="Restore this backup?" '
                       f'data-confirm="Every table is replaced with the selected backup. A backup of the current database is made first, and you will be signed out." '
                       f'data-confirm-action="Confirm restore" data-danger>{token}<input type="hidden" name="backup" id="backupRestoreName" value="">'
                       + ui.check('confirm', 'I understand this replaces every table in the current database', False) + ui.security_fields()
                       + f'<div class="actions"><button class="btn btn-danger"{" disabled" if locked else ""}>Restore backup</button></div></form></details>')
            bar = (f'<div class="bulk-bar" id="backupBar" role="group" aria-label="Actions for the selected backups" hidden>'
                   f'<a class="btn btn-secondary" id="backupOpen" href="#" aria-disabled="true">Open</a>{restore}'
                   f'<button class="btn btn-danger" form="backupDelete" id="backupDeleteButton"{" disabled" if locked else ""}>Delete selected</button>'
                   f'<span class="hint" id="backupCount" role="status" aria-live="polite"></span></div>')
            listing = (bar + f'<form method="post" action="/admin/recovery/delete-many" id="backupDelete" data-confirm-title="Delete the selected backups?" '
                       f'data-confirm="The selected backup files are removed from the server. This cannot be undone. The latest copy is always kept." '
                       f'data-confirm-action="Delete backups" data-danger>{token}</form>' + ui.pick_tools('backups')
                       + ui.table(['Select', 'Created', 'Why it was made', 'What it holds', 'Check', 'Size', 'File', 'Actions'], rows, 'Database backups')
                       + '<script type="module" src="/static/backups.mjs?v=2"></script>')
        else:
            listing = '<p>No backups yet.</p>'
        from marketmirror.operations import resources
        body += ui.card('Memory used', memory_chart(resources.ram(), resources.memory_users()), 'memory',
                        note='Some memory is always in use, even with nothing running: the site keeps its forecasting library (PyTorch) and the data loaded so '
                             'pages and jobs start quickly, and the database keeps its own cache. Training and testing jobs add to it while they run; '
                             'they pause at 80% and stop safely at 85%.')
        body += ui.card('Storage used', storage_chart(backup_tools.storage()), 'storage',
                        note='The first bar is the whole server disk. The second shows only what Market Mirror stores, on its own scale, so small parts stay visible.')
        body += ui.card('Database backups', listing + ui.actions(ui.form('recovery/backup', t, 'Create backup', style='secondary', disabled_reason=locked)), 'backups',
                        note='Newest first. Open shows what a backup holds; Restore puts the whole database back to that copy. '
                             + ui.info('About backups', '<p>What it holds counts the models (deleted ones kept on record too), the verified data and the forecasts.</p>'
                                       '<p>Open shows every model in it with its settings and scores, and every table.</p>'
                                       '<p>Restore replaces the whole database with that copy. To change only the model in use, use Previous approved models below.</p>'
                                       '<p>Check says whether the file is complete. The latest copy is always kept; backups older than 90 days are removed.</p>'))
        previous = [m for m in repo_models(request) if m['state'] == 'retired' and m['metadata_json'].get('protocol') == 'five-v1'
                    and m['metadata_json'].get('eligible') and m['metadata_json'].get('baseline_policy') == BASELINE_POLICY]
        models = ''
        for m in previous:
            ident = ui.hidden(version=m['id'], action='rollback')
            models += (f'<article class="card model"><div class="card-head"><h3>Model {ui.escape(m["id"][:8])}</h3><p>Trained {ui.when(m["metadata_json"].get("trained_at"))}.</p></div>'
                       f'<details class="review"><summary>Review model</summary>{accuracy(m["metadata_json"], "model " + str(m["id"])[:8])}</details>'
                       + ui.actions(ui.form('models/transition', t, 'Restore model', ident, 'secondary',
                                            confirm=('Restore this model?', f'Model {m["id"][:8]} becomes the approved model and the data is republished. The current model becomes a previous version.', 'Restore model', False),
                                            disabled_reason=locked)) + '</article>')
        body += ui.card('Previous approved models', models or '<p>No previous models can be restored.</p>')
        return ctx.page('Backup and restore', body, row, active='backups')

    @router.get('/admin/backups/view')
    def backup_window(request: Request, backup: str = '', table: str = ''):
        row = ctx.require(request)
        t = row['csrf']
        from marketmirror.operations import backup_tools, backup_view
        try:
            path = backup_tools.resolve_backup(backup)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        newest = backup_tools.available_backups()[0].name == path.name
        info = backup_view.summary(path)
        tables = backup_view.read(path, keep=100)
        body = ui.heading(f'Backup {created(path)}', f'<a href="/admin/backups#backups">Back to Backup and restore</a> · <code>{ui.escape(path.name)}</code> · {mb(path.stat().st_size)} · {backup_check(path)}')
        facts = [['Created', created(path)], ['File', f'<code>{ui.escape(path.name)}</code>'], ['Size', mb(path.stat().st_size)], ['Check', backup_check(path)],
                 ['Finished writing', ui.escape(info['completed'] or 'Not recorded: the file may be incomplete')],
                 ['Tables', f'{len(tables):,}'], ['Rows', f'{sum(x["count"] for x in tables):,}']] + [['Made by', ui.escape(h)] for h in info['header']]
        body += ui.card('This backup', ui.table(['Item', 'Value'], facts, 'Backup details')
                        + ui.actions(restore_form(t, path.name, locked), delete_form(t, path.name, newest, locked)), 'actions',
                        note='Restore replaces every table in the database with this copy; a backup of the current database is made first. Delete removes the file from the server.')
        from marketmirror.operations import record_view
        from marketmirror.core.config import ROOT
        held = record_view.from_backup(path)
        on_record = record_view.models_on_record(held, files_root=ROOT)
        body += ui.card('In plain words', f'<p>{ui.escape(record_view.words(record_view.summary(held, on_record)))}.</p>', 'holds',
                        note='Deleted models keep their record, settings and scores; their files are gone. "Open model" means the model is still on the server now.')
        body += ui.card(f'Models in this backup ({len(on_record)})', models_table(on_record, 'Models in this backup'), 'models',
                        note='Every model the database knew about when this backup was made, newest first, with its size settings, extra inputs and the errors from its last test.')
        overview = [[f'<a href="?backup={quote(path.name)}&amp;table={quote(x["name"])}#rows">{ui.escape(x["name"])}</a>', ui.escape(record_view.note(x['name'])), f'{x["count"]:,}', f'{len(x["columns"]):,}',
                     ui.status_tag('Hidden: sign-in secrets', 'neutral') if x['hidden'] else (ui.escape(', '.join(x['masked'])) + ' masked' if x['masked'] else '—')] for x in tables]
        body += ui.card('What is inside', ui.table(['Table', 'What it holds', 'Rows', 'Columns', 'Privacy'], overview, 'Tables in this backup'), 'tables',
                        note='Select a table to see its rows. Passwords, authenticator secrets, recovery codes and sign-in sessions are never shown here.')
        chosen = next((x for x in tables if x['name'] == table), None)
        if chosen:
            if chosen['hidden']:
                rows_html = ui.message(f'{chosen["name"]} holds sign-in secrets, so only its size is shown: {chosen["count"]:,} rows with the columns {", ".join(chosen["columns"])}.', 'ok')
            elif chosen['rows']:
                def cell(v):
                    text = '' if v is None else str(v)
                    return '<span class="hint">NULL</span>' if v is None else ui.escape(text if len(text) <= 160 else text[:160] + '…')
                head = chosen['columns'] if len(chosen['columns']) == len(chosen['rows'][0]) else [f'Column {i + 1}' for i in range(len(chosen['rows'][0]))]
                rows_html = ui.table(head, [[cell(v) for v in r] for r in chosen['rows']], f'Rows of {chosen["name"]}')
                if chosen['count'] > len(chosen['rows']):
                    rows_html += f'<p class="hint">Showing the first {len(chosen["rows"]):,} of {chosen["count"]:,} rows.</p>'
            else:
                rows_html = '<p>This table was empty when the backup was made.</p>'
            body += ui.card(f'Rows of {chosen["name"]}', rows_html, 'rows')
        return ctx.page('Backup', body, row, active='backups')

    def repo_models(request):
        return request.app.state.repo.models()

    @router.post('/admin/recovery/backup')
    async def create_backup(request: Request):
        who, _ = await ctx.protected(request)
        from marketmirror.operations import backup_tools
        with ctx.lock:
            if ctx.busy():
                raise HTTPException(409, 'Wait for the current job to finish.')
            try:
                path = backup_tools.backup(reason=f'made by {who["username"]}' if isinstance(who, dict) and who.get('username') else 'made by an administrator')
            except Exception as exc:
                request.app.state.repo.event('failed', f'Backup failed: {type(exc).__name__}')
                raise HTTPException(500, 'The backup could not be created. Check that mysqldump is installed and the database is running.') from exc
        request.app.state.repo.event('admin', f'Backup created: {getattr(path, "name", path)}')
        return ctx.back('/admin/backups#backups')

    @router.post('/admin/recovery/delete')
    async def delete_backup(request: Request):
        _, data = await ctx.protected(request)
        from marketmirror.operations import backup_tools
        if ctx.busy():
            raise HTTPException(409, 'Wait for the current job to finish.')
        try:
            backup_tools.delete_backup(data.get('backup', ''))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request.app.state.repo.event('admin', f'Backup deleted: {data.get("backup", "")}')
        return ctx.back('/admin/backups#backups')

    @router.post('/admin/recovery/delete-many')
    async def delete_many(request: Request):
        _, _ = await ctx.protected(request)
        from urllib.parse import parse_qs
        from marketmirror.operations import backup_tools
        names = list(dict.fromkeys(parse_qs((await request.body()).decode('utf-8', errors='replace')).get('pick', [])))
        if not names:
            raise HTTPException(422, 'Select at least one backup.')
        if ctx.busy():
            raise HTTPException(409, 'Wait for the current job to finish.')
        removed, refused = [], []
        for name in names:
            try:
                backup_tools.delete_backup(name)
                removed.append(name)
            except ValueError:
                refused.append(name)
        if removed:
            request.app.state.repo.event('admin', f'Backups deleted ({len(removed)}): ' + ', '.join(removed))
        if refused and not removed:
            raise HTTPException(422, 'None of the selected backups can be deleted. The latest copy is always kept.')
        return ctx.back('/admin/backups#backups')

    @router.post('/admin/recovery/restore')
    async def restore(request: Request):
        row, data = await ctx.protected(request)
        repo = request.app.state.repo
        if data.get('confirm') != '1':
            raise HTTPException(422, 'Tick the box to confirm you understand the restore replaces the database.')
        ctx.verify_security(repo, row, data)
        from marketmirror.operations import backup_tools
        with ctx.lock:
            if ctx.busy():
                raise HTTPException(409, 'Wait for the current job to finish.')
            try:
                result = backup_tools.restore(data.get('backup', ''))
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            except Exception as exc:
                repo.event('failed', f'Database restore failed: {type(exc).__name__}')
                raise HTTPException(500, 'The restore failed part way (for example, the database was busy for over a minute), so some tables may not match '
                                         'the backup yet. Select Restore again; the backup made just before it is listed under Database backups.') from exc
        repo.event('admin' if result['verified'] else 'failed', f"Database restored from {result['restored']}; verification {'passed' if result['verified'] else 'FAILED'}; safety backup {result['safety_backup']}")
        response = RedirectResponse('/admin/login', 303)
        response.delete_cookie(COOKIE)
        return response
