# /marketmirror/admin/pages/tests.py
"""SYSTEM TESTS: test categories, previous runs with descriptive results, RUN ALL TESTS with its output,
and the details of a selected run."""
from fastapi import HTTPException, Request
from marketmirror.admin import ui

KINDS = {'startup': 'Critical tests at server start', 'weekly': 'Full suite on the weekly schedule', 'manual': 'Full suite started by an administrator'}


def result(r):
    return ui.status_tag('Running', 'neutral') if r['passed'] is None else ui.status_tag('Passed', 'ok') if r['passed'] else ui.status_tag('Failed', 'bad')


def register(router, ctx):
    @router.get('/admin/tests')
    def tests_page(request: Request):
        row = ctx.require(request)
        repo = request.app.state.repo
        from sqlalchemy import select
        from marketmirror.database.schema import test_runs
        runs = repo.rows(select(test_runs).order_by(test_runs.c.id.desc()).limit(20))
        busy = ctx.running('tests') is not None
        categories = ui.table(['Category', 'When it runs'], [['Critical tests', 'Every time the server starts; the server does not start if one fails.'],
                                                            ['Full suite', 'Weekly, at the time set in Settings &amp; security, or when you select Run all tests.'],
                                                            ['Coverage', 'Measured during full runs; see the summary below.']], 'Test categories')
        body = ui.heading('System tests', 'Automated tests check calculations, data handling, the model rules, security and every page.')
        body += ui.card('Test categories', categories)
        run = ui.message('The full test suite is running. Results appear below when it finishes.', 'info') if busy else \
            ui.actions(ui.form('tests/run', row['csrf'], 'Run all tests', confirm=('Run all tests?', 'The full suite takes several minutes. The site stays available while it runs.', 'Run all tests', False)))
        body += ui.card('Run tests', run + ui.output('test-output', ctx.tail('manual-tests', 12000), 'Latest test run output'), 'run')
        rows = [[f'<a href="/admin/tests/{int(r["id"])}">{ui.escape(KINDS.get(r["kind"], r["kind"]))}</a>', ui.when(r['started_at']), ui.when(r['finished_at']), result(r)] for r in runs]
        body += ui.card('Previous runs', ui.table(['Run', 'Started', 'Finished', 'Result'], rows, 'Previous test runs') if rows else '<p>No test runs recorded yet.</p>',
                        note='Select a run for its details.')
        summary = '\n\n'.join(p.read_text(encoding='utf-8', errors='replace') for p in (ctx.reports / n for n in ('startup-summary.txt', 'python-summary.txt', 'javascript-summary.txt')) if p.is_file())
        body += ui.card('Results and coverage summary', ui.output('summary', summary or 'No summary yet.', 'Summary'))
        return ctx.page('System tests', body, row, active='tests')

    @router.get('/admin/tests/{ident}')
    def test_run(ident: int, request: Request):
        row = ctx.require(request)
        from sqlalchemy import select
        from marketmirror.database.schema import test_runs
        found = request.app.state.repo.rows(select(test_runs).where(test_runs.c.id == ident))
        if not found:
            raise HTTPException(404, 'Test run not found')
        r = found[0]
        facts = ui.table(['Item', 'Value'], [['Category', ui.escape(KINDS.get(r['kind'], r['kind']))], ['Started', ui.when(r['started_at'])],
                                             ['Finished', ui.when(r['finished_at'])], ['Result', result(r)]], 'Test run')
        body = ui.heading('Test run details', '<a href="/admin/tests">Back to System tests</a>') + ui.card('Run', facts + ui.output('run-summary', r['summary'] or 'No details recorded.', 'Details'))
        return ctx.page('Test run', body, row, active='tests')

    @router.post('/admin/tests/run')
    async def tests_run(request: Request):
        await ctx.protected(request)
        ctx.start_tests()
        return ctx.back('/admin/tests#run')
