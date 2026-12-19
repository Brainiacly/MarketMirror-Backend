# /marketmirror/admin/pages/tests.py
"""TESTS AND LOGS (Figure 22): system tests of the program (model accuracy tests are on Models). RUN ALL TESTS with its output, test categories, previous runs and the details of a
selected run, and the readable, copyable operational logs (COPY OUTPUT)."""
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from marketmirror.admin import ui
from marketmirror.admin.context import LOGS

KINDS = {'startup': 'Critical tests at server start', 'weekly': 'Full suite on the weekly schedule', 'manual': 'Full suite started by an administrator'}


def result(r):
    return ui.status_tag('Running', 'neutral') if r['passed'] is None else ui.status_tag('Passed', 'ok') if r['passed'] else ui.status_tag('Failed', 'bad')


def register(router, ctx):
    @router.get('/admin/tests')
    def tests_page(request: Request, log: str = 'jobs'):
        row = ctx.require(request)
        repo = request.app.state.repo
        from sqlalchemy import select
        from marketmirror.database.schema import test_runs
        runs = repo.rows(select(test_runs).order_by(test_runs.c.id.desc()).limit(20))
        busy = ctx.running('tests') is not None
        categories = ui.table(['Category', 'When it runs'], [['Critical tests', 'Every time the server starts; the server does not start if one fails.'],
                                                            ['Full suite', 'Weekly, at the time set in Settings, or when you select Run all tests.'],
                                                            ['Coverage', 'Measured during full runs; see the summary below.']], 'Test categories')
        body = ui.heading('Tests and logs', 'System tests check that the Market Mirror program itself works: pages, calculations, data checks and security. '
                          'They do not measure forecast accuracy; model tests are on <a href="/admin/models#candidates">Models, step 3</a>. <a href="/admin/learn#tests">Learn more</a>')
        status = tests_status()
        run = '' if busy else ui.actions(ui.form('tests/run', row['csrf'], 'Run all tests', confirm=('Run all tests?', 'The full suite takes several minutes. The site stays available while it runs.', 'Run all tests', False)))
        tag = ui.status_tag('Running', 'warn') if busy else (ui.status_tag('Last run passed', 'ok') if status['passed'] else ui.status_tag('Last run failed', 'bad') if status['passed'] is False else ui.status_tag('Not run yet'))
        body += (f'<section class="card" id="tests-run" data-job-url="/admin/tests/status" data-running="{str(busy).lower()}" data-label="test-label" data-log="test-output">'
                 f'<div class="card-head"><h2>Run system tests {tag}</h2><p id="test-label" role="status" aria-live="polite">{ui.escape(status["label"])}</p></div>'
                 + run + ui.output('test-output', status['log'], 'Latest test run output') + '</section>')
        body += ui.card('Test categories', categories)
        rows = [[f'<a href="/admin/tests/{int(r["id"])}">{ui.escape(KINDS.get(r["kind"], r["kind"]))}</a>', ui.when(r['started_at']), ui.when(r['finished_at']), result(r)] for r in runs]
        clear_runs = ui.form('tests/clear-runs', row['csrf'], 'Clear previous runs', style='secondary',
                             confirm=('Clear the list of previous runs?', 'Every recorded test run is removed from this list. New runs are recorded as usual.', 'Clear runs', True)) if rows else ''
        passed = sum(1 for r in runs if r['passed']); failed = sum(1 for r in runs if r['passed'] == 0)
        chart = (f'<div class="pass-bar" role="img" aria-label="{passed} passed, {failed} failed of the last {len(runs)} runs">'
                 f'<span class="ok" style="flex:{passed}">{passed} passed</span><span class="bad" style="flex:{failed}">{failed} failed</span></div>') if passed or failed else ''
        body += ui.card('Previous runs', chart + (ui.table(['Run', 'Started', 'Finished', 'Result'], rows, 'Previous test runs') if rows else '<p>No test runs recorded yet.</p>') + ui.actions(clear_runs),
                        note='Select a run for its details. The bar shows how many of the last runs passed.')
        summary = '\n\n'.join(p.read_text(encoding='utf-8', errors='replace') for p in (ctx.reports / n for n in ('startup-summary.txt', 'python-summary.txt', 'javascript-summary.txt')) if p.is_file())
        body += ui.card('Results and coverage summary', ui.output('summary', summary or 'No summary yet.', 'Summary'))
        log = log if log in LOGS else 'jobs'
        picker = '<div class="segmented" role="group" aria-label="Logs">' + ''.join(
            f'<a href="/admin/tests?log={key}#logs"{" aria-current=\"true\"" if key == log else ""}>{label}</a>' for key, (_, label) in LOGS.items()) + '</div>'
        clear_log = ui.form('tests/logs/clear', row['csrf'], f'Clear {LOGS[log][1].lower()} log', f'<input type="hidden" name="log" value="{log}">', 'secondary',
                            confirm=(f'Clear the {LOGS[log][1].lower()} log?', 'The log file is emptied. This cannot be undone; copy it first if you need it.', 'Clear log', True))
        body += ui.card('Logs', picker + ui.output('log', ctx.tail(log, 200000), LOGS[log][1]) + ui.actions(clear_log), 'logs')
        return ctx.page('Tests and logs', body, row, active='tests')

    def tests_status():
        job = ctx.running('tests')
        if job:
            import time
            return {'running': True, 'passed': None, 'log': ctx.tail('manual-tests', 12000),
                    'label': f"The full test suite is running ({int(time.monotonic() - job['started'])} seconds so far). This page updates when it finishes."}
        last = ctx.jobs.get('tests')
        passed = None if not last else last['process'].returncode == 0
        label = 'No tests have been started from this page since the server started.' if not last else \
            ('The last run passed. Its results are listed under Previous runs.' if passed else 'The last run failed. See the output below and the run under Previous runs.')
        return {'running': False, 'passed': passed, 'label': label, 'log': ctx.tail('manual-tests', 12000)}

    @router.get('/admin/tests/status')
    def tests_status_json(request: Request):
        ctx.require(request)
        return JSONResponse(tests_status(), headers={'Cache-Control': 'no-store'})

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
        body = ui.heading('Test run details', '<a href="/admin/tests">Back to Tests and logs</a>') + ui.card('Run', facts + ui.output('run-summary', r['summary'] or 'No details recorded.', 'Details'))
        return ctx.page('Test run', body, row, active='tests')

    @router.post('/admin/tests/clear-runs')
    async def tests_clear_runs(request: Request):
        await ctx.protected(request)
        from sqlalchemy import delete
        from marketmirror.database.schema import test_runs
        repo = request.app.state.repo
        with repo.engine.begin() as c:
            n = c.execute(delete(test_runs).where(test_runs.c.passed.is_not(None))).rowcount
        repo.event('tests', f'Cleared {n} previous test runs')
        return ctx.back('/admin/tests')

    @router.post('/admin/tests/logs/clear')
    async def tests_clear_log(request: Request):
        _, data = await ctx.protected(request)
        name = data.get('log', '')
        if name not in LOGS:
            raise HTTPException(404, 'Unknown log')
        if (name == 'jobs' and ctx.busy()) or (name == 'manual-tests' and ctx.running('tests')):
            raise HTTPException(409, 'That log is in use by a running job. Wait for it to finish.')
        path = ctx.reports / LOGS[name][0]
        if path.is_file():
            path.write_text('', encoding='utf-8')
        request.app.state.repo.event('tests', f'Cleared the {LOGS[name][1].lower()} log')
        return ctx.back(f'/admin/tests?log={name}#logs')

    @router.post('/admin/tests/run')
    async def tests_run(request: Request):
        await ctx.protected(request)
        ctx.start_tests()
        return ctx.back('/admin/tests#tests-run')
