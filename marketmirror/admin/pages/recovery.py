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


def register(router, ctx):
    @router.get('/admin/recovery')
    def recovery_page(request: Request):
        row = ctx.require(request)
        t = row['csrf']
        from marketmirror.operations import backup_tools
        from marketmirror.forecasting.five_series import BASELINE_POLICY
        backups = backup_tools.available_backups()[:30]
        locked = 'Another job is running. Wait for it to finish.' if ctx.busy() else None
        body = ui.heading('Backup & recovery', 'The database is backed up before every data load and kept for 90 days.')
        listing = ui.table(['Backup', 'Created', 'Size'], [[ui.escape(b.name), ui.when(datetime.fromtimestamp(b.stat().st_mtime).isoformat()),
                                                          f'{b.stat().st_size / 1e6:.1f} MB'] for b in backups], 'Database backups') if backups else '<p>No backups yet.</p>'
        body += ui.card('Database backups', listing + ui.actions(ui.form('recovery/backup', t, 'Create backup', style='secondary', disabled_reason=locked)), 'backups')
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
                       f'<details class="review"><summary>Review model</summary>{accuracy(m["metadata_json"])}</details>'
                       + ui.actions(ui.form('models/transition', t, 'Restore model', ident, 'secondary',
                                            confirm=('Restore this model?', f'Model {m["id"][:8]} becomes the approved model and the data is republished. The current model becomes a previous version.', 'Restore model', False),
                                            disabled_reason=locked)) + '</article>')
        body += ui.card('Previous approved models', models or '<p>No previous models can be restored.</p>')
        body += ctx.job_panel(row)
        return ctx.page('Backup & recovery', body, row, active='recovery')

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
        return ctx.back('/admin/recovery#backups')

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
