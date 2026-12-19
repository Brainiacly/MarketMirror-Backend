# /marketmirror/admin/pages/recovery.py
"""BACKUP & RECOVERY: database backups (CREATE BACKUP, RESTORE BACKUP with a confirmation that names the backup)
and previous approved models (RESTORE MODEL after review and confirmation)."""
from datetime import datetime
from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
from marketmirror.database import read
from marketmirror.admin import ui
from marketmirror.admin.context import COOKIE
from marketmirror.admin.pages.models import accuracy


def mb(n):
    return f'{n / 1e9:.2f} GB' if n >= 1e9 else f'{n / 1e6:.1f} MB' if n >= 1e5 else f'{n / 1e3:.0f} KB'


def storage_chart(use):
    """A stacked bar of disk use with a legend."""
    parts = [('Backups', use['backups'], '#3b82f6'), ('Models', use['models'], '#8b5cf6'), ('Other program files', use['other'], '#14b8a6')]
    if use.get('free') is not None:
        parts.append(('Free space', use['free'], 'var(--surface-grey)'))
    total = sum(p[1] for p in parts) or 1
    bar = ''.join(f'<span style="flex:{max(v / total, .004):.4f};background:{c}" title="{ui.escape(n)}: {mb(v)}"></span>' for n, v, c in parts)
    keys = ''.join(f'<li><span class="swatch" style="background:{c}"></span>{ui.escape(n)} <strong>{mb(v)}</strong></li>' for n, v, c in parts)
    used = use['backups'] + use['models'] + use['other']
    return (f'<p class="big-number">{mb(used)} <small>used by Market Mirror</small></p><div class="stack-bar" role="img" aria-label="Disk use">{bar}</div>'
            f'<ul class="stack-keys">{keys}</ul>')


def register(router, ctx):
    @router.get('/admin/backups')
    def recovery_page(request: Request):
        row = ctx.require(request)
        t = row['csrf']
        from marketmirror.operations import backup_tools
        from marketmirror.forecasting.five_series import BASELINE_POLICY
        backups = backup_tools.available_backups()[:30]
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        body = ui.heading('Backup and restore', 'The database is backed up before every data load and kept for 90 days.')
        def remove(b, newest):
            if newest:
                return '<span class="hint">Newest, kept</span>'
            return ui.form('recovery/delete', t, 'Delete', ui.hidden(backup=b.name), 'danger',
                           confirm=('Delete this backup?', f'{b.name} is removed from the server. This cannot be undone.', 'Delete backup', True), disabled_reason=locked)
        listing = ui.table(['Backup', 'Created', 'Size', ''], [[ui.escape(b.name), ui.when(datetime.fromtimestamp(b.stat().st_mtime).isoformat()),
                                                              mb(b.stat().st_size), remove(b, i == 0)] for i, b in enumerate(backups)], 'Database backups') if backups else '<p>No backups yet.</p>'
        body += ui.card('Storage used', storage_chart(backup_tools.storage()), 'storage',
                        note='Space used on the server by backups, saved models and other program files, and the free space left on the disk.')
        body += ui.card('Database backups', listing + ui.actions(ui.form('recovery/backup', t, 'Create backup', style='secondary', disabled_reason=locked)), 'backups',
                        note='Delete old copies you no longer need. The newest backup is always kept; backups older than 90 days are removed automatically.')
        if backups:
            options = ''.join(f'<option value="{ui.escape(b.name)}">{ui.escape(b.name)}</option>' for b in backups)
            restore = (ui.field('Backup to restore', f'<select name="backup" required>{options}</select>')
                       + ui.check('confirm', 'I understand this replaces every table in the current database', False) + ui.security_fields())
            body += ui.card('Restore a backup', ui.form('recovery/restore', t, 'Restore backup', restore, 'danger',
                                                        confirm=('Restore this backup?', 'Every table is replaced with the selected backup. A backup of the current database is made first, and you will be signed out.', 'Confirm restore', True),
                                                        disabled_reason=locked),
                            note='Use this only to recover from a problem. Enter your password and a new code to confirm it is you.')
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
        body += ctx.job_panel(row)
        return ctx.page('Backup and restore', body, row, active='backups')

    def repo_models(request):
        return request.app.state.repo.rows(read.model_rows())

    @router.post('/admin/recovery/backup')
    async def create_backup(request: Request):
        await ctx.protected(request)
        from marketmirror.operations import backup_tools
        with ctx.lock:
            if ctx.busy():
                raise HTTPException(409, 'Wait for the current job to finish.')
            try:
                path = backup_tools.backup()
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
                raise HTTPException(500, 'The restore failed. The backup made just before it is listed under Database backups.') from exc
        repo.event('admin' if result['verified'] else 'failed', f"Database restored from {result['restored']}; verification {'passed' if result['verified'] else 'FAILED'}; safety backup {result['safety_backup']}")
        response = RedirectResponse('/admin/login', 303)
        response.delete_cookie(COOKIE)
        return response
