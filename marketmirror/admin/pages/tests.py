# /marketmirror/admin/pages/tests.py
"""TESTS AND LOGS (Figure 22): system tests of the program (model accuracy tests are on Models)."""
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from marketmirror.admin import ui
from marketmirror.admin.context import LOGS

KINDS = {'startup': 'Critical tests at server start', 'weekly': 'Full suite on the weekly schedule', 'manual': 'Full suite started by an administrator'}


def result(r):
    return ui.status_tag('Running', 'neutral') if r['passed'] is None else ui.status_tag('Passed', 'ok') if r['passed'] else ui.status_tag('Failed', 'bad')


def register(router, ctx):
    @router.get('/admin/tests')
    def tests_page(request: Request, log: str = 'jobs', runs_shown: str = 'all'):
        row = ctx.require(request)
        log = log if log in LOGS else 'jobs'  # checked first: the value goes into links on this page
        runs_shown = runs_shown if runs_shown in ('all', 'passed', 'failed') else 'all'
        repo = request.app.state.repo
        from marketmirror.operations import test_record
        runs = test_record.runs(repo)
        busy = ctx.running('tests') is not None
        categories = ui.table(['Category', 'When it runs'], [['Critical tests', 'Every time the server starts; the server does not start if one fails.'],
                                                            ['Full suite', 'Weekly, at the time set in Settings, or when you select Run all tests.'],
                                                            ['Coverage', 'Measured during full runs; see the summary below.']], 'Test categories')
        body = ui.heading('System tests and logs', 'System tests check that the Market Mirror program itself works: pages, calculations, data checks and security. '
                          'They do not measure forecast accuracy; model tests are on <a href="/admin/testing">Testing</a>. <a href="/admin/learn#tests">Learn more</a>')
        body += '<!--latest-results-->'
        status = tests_status(repo)
        run = '' if busy else ui.actions(ui.form('tests/run', row['csrf'], 'Run all tests', confirm=('Run all tests?', 'The full suite takes several minutes. The site stays available while it runs.', 'Run all tests', False)))
        tag = ui.status_tag('Running', 'warn') if busy else (ui.status_tag('Last run passed', 'ok') if status['passed'] else ui.status_tag('Last run failed', 'bad') if status['passed'] is False else ui.status_tag('Not run yet'))
        body += (f'<section class="card" id="tests-run" data-job-url="/admin/tests/status" data-running="{str(busy).lower()}" data-label="test-label" data-log="test-output">'
                 f'<div class="card-head"><h2>Run system tests {tag}</h2><p id="test-label" role="status" aria-live="polite">{ui.escape(status["label"])}</p></div>'
                 + run + ui.output('test-output', status['log'], 'Latest test run output') + '</section>')
        body += ui.card('Test categories', categories)
        runs_shown = runs_shown if runs_shown in ('all', 'passed', 'failed') else 'all'
        listed = [r for r in runs if runs_shown == 'all' or (runs_shown == 'passed' and r['passed']) or (runs_shown == 'failed' and r['passed'] is False)]
        rows = [[f'<a href="/admin/tests/{int(r["id"])}">#{int(r["id"])} {ui.escape(KINDS.get(r["kind"], r["kind"]))}</a>', ui.when(r['started_at']), ui.when(r['finished_at']), result(r),
                 str(max(0, (r['failed'] or 0) - (1 if r['passed'] is False else 0))) if r['passed'] is False else '0'] for r in listed]
        picker_runs = ('<div class="segmented" role="group" aria-label="Show runs">' + ''.join(
            f'<a href="/admin/tests?runs_shown={k}&log={log}#previous"{" aria-current=\"true\"" if k == runs_shown else ""}>{v}</a>'
            for k, v in (('all', 'All'), ('passed', 'Passed'), ('failed', 'Failed'))) + '</div>')
        def summary_of(title, r, empty):
            # One box per kind of run, so the server-start check and the latest full suite are both visible (team review).
            if not r:
                return f'<div class="run-box"><h3>{title}</h3><p>{empty}</p></div>'
            detail = test_record.one(repo, r['id'])
            names = detail['failures'] if detail else []
            return (f'<div class="run-box"><h3>{title}</h3><p><a href="/admin/tests/{int(r["id"])}">Run #{int(r["id"])}</a> · {ui.escape(KINDS.get(r["kind"], r["kind"]))}<br>'
                    f'{ui.when(r["started_at"])} · {result(r)}</p>'
                    + ('<p><strong>What failed:</strong></p><ul>' + ''.join(f'<li><code>{ui.escape(n)}</code></li>' for n in names[:20]) + '</ul>' if names else '') + '</div>')
        start_run = next((r for r in runs if r['kind'] == 'startup'), None)
        full_run = next((r for r in runs if r['kind'] != 'startup'), None)
        top = ('<div class="run-boxes">' + summary_of('Last server start', start_run, 'None recorded yet.')
               + summary_of('Latest full suite', full_run, 'None yet. Select Run all tests, or wait for the weekly run.') + '</div>')
        clear_runs = ui.form('tests/clear-runs', row['csrf'], 'Clear previous runs', style='secondary',
                             confirm=('Clear the list of previous runs?', 'Every recorded test run is removed from this list. New runs are recorded as usual.', 'Clear runs', True)) if rows else ''
        passed = sum(1 for r in runs if r['passed']); failed = sum(1 for r in runs if r['passed'] == 0)
        chart = (f'<div class="pass-bar" role="img" aria-label="{passed} passed, {failed} failed of the last {len(runs)} runs">'
                 f'<span class="ok" style="flex:{passed}">{passed} passed</span><span class="bad" style="flex:{failed}">{failed} failed</span></div>') if passed or failed else ''
        body += ui.card('Previous runs', chart + picker_runs + (ui.table(['Run', 'Started', 'Finished', 'Result', 'Failing tests'], rows, 'Previous test runs') if rows else '<p>No test runs match.</p>') + ui.actions(clear_runs),
                        'previous', note='Select a run for its details. The bar shows how many of the last runs passed. Clear previous runs deletes the saved history; Clear on an output box only hides it.')
        body = body.replace('<!--latest-results-->', ui.card('Latest results', top, 'latest', note='The critical tests run at every server start; the full suite runs weekly or when you select Run all tests. Every run is kept under Previous runs.'
                                     + ui.info('About system tests', '<p>Critical tests: a short set that must pass before the server starts, so a broken update never goes live.</p>'
                                               '<p>Full suite: every test, including pages in a real browser. It takes several minutes and the site stays up while it runs.</p>'
                                               '<p>These check the program. How accurate the forecasts are is checked on Models, Test.</p>')))
        summary = '\n\n'.join(p.read_text(encoding='utf-8', errors='replace') for p in (ctx.reports / n for n in ('startup-summary.txt', 'python-summary.txt', 'javascript-summary.txt')) if p.is_file())
        body += ui.card('Results and coverage summary', ui.output('summary', summary or 'No summary yet.', 'Summary'))
        log = log if log in LOGS else 'jobs'
        picker = '<div class="segmented" role="group" aria-label="Logs">' + ''.join(
            f'<a href="/admin/tests?log={key}#logs"{" aria-current=\"true\"" if key == log else ""}>{label}</a>' for key, (_, label) in LOGS.items()) + '</div>'
        clear_log = ui.form('tests/logs/clear', row['csrf'], 'Clear log', f'<input type="hidden" name="log" value="{log}">', 'secondary',
                            confirm=(f'Clear the {LOGS[log][1].lower()} log?', 'The log file is emptied. This cannot be undone; copy it first if you need it.', 'Clear log', True))
        body += ui.card('Logs', picker + ui.output('log', ctx.tail(log, 30000), LOGS[log][1]) + ui.actions(clear_log), 'logs')
        return ctx.page('System tests and logs', body, row, active='tests')

    def tests_status(repo=None):
        job = ctx.running('tests')
        if job:
            import time
            return {'running': True, 'passed': None, 'log': ctx.tail('manual-tests', 12000),
                    'label': f"The full test suite is running ({int(time.monotonic() - job['started'])} seconds so far). This page updates when it finishes."}
        # One answer for the whole page: the newest recorded run (startup, weekly or manual), the same run Latest results shows.
        from marketmirror.operations import test_record
        repo = repo if repo is not None else ctx.repo
        recorded = test_record.runs(repo, 1) if repo is not None else []
        latest = recorded[0] if recorded else None
        passed = None if not latest else latest['passed']
        name = KINDS.get(latest['kind'], latest['kind']).lower() if latest else ''
        label = ('No test run has been recorded yet.' if not latest else
                 f'The last recorded run (#{latest["id"]}, {name}) passed.' if passed else
                 f'The last recorded run (#{latest["id"]}, {name}) failed. Its details name what failed.' if passed is False else
                 f'The last recorded run (#{latest["id"]}, {name}) has not finished.')
        return {'running': False, 'passed': passed, 'label': label, 'log': ctx.tail('manual-tests', 12000), 'run': latest['id'] if latest else None}

    @router.get('/admin/tests/status')
    def tests_status_json(request: Request):
        ctx.require(request)
        return JSONResponse(tests_status(request.app.state.repo), headers={'Cache-Control': 'no-store'})

    @router.get('/admin/tests/{ident}')
    def test_run(ident: int, request: Request):
        row = ctx.require(request)
        from marketmirror.operations import test_record
        r = test_record.one(request.app.state.repo, ident)
        if not r:
            raise HTTPException(404, 'Test run not found')
        facts = ui.table(['Item', 'Value'], [['Category', ui.escape(KINDS.get(r['kind'], r['kind']))], ['Started', ui.when(r['started_at'])],
                                             ['Finished', ui.when(r['finished_at'])], ['Result', result(r)]]
                         + [['Failed test', ui.escape(name)] for name in r['failures']], 'Test run')
        body = ui.heading('Test run details', '<a href="/admin/tests">Back to System tests and logs</a>') + ui.card('Run', facts + ui.output('run-summary', r['summary'] or 'No details recorded.', 'Details'))
        return ctx.page('Test run', body, row, active='tests')

    @router.post('/admin/tests/clear-runs')
    async def tests_clear_runs(request: Request):
        await ctx.protected(request)
        from marketmirror.operations import test_record
        repo = request.app.state.repo
        n = test_record.clear_finished(repo)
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
