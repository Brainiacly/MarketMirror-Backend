# /marketmirror/admin/pages/designs_page.py
"""Models > Designs: the hybrid designs test. Each design from the offline simulations is scored on today's verified data, on the same six
sections the Test page uses, against the real numbers. It trains no model and changes nothing the website shows."""
import json

from fastapi import HTTPException, Request

from marketmirror.admin import ui
from marketmirror.forecasting import hybrid_designs

KEEP = 20


def saved_runs(root):
    """Finished runs, newest first."""
    base = root / 'runtime' / 'designs'
    if not base.is_dir():
        return []
    out = []
    for path in sorted(base.glob('*.json'), reverse=True)[:KEEP]:
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        data['name'] = path.stem
        out.append(data)
    return out


def busy(ctx):
    running = any(j.get('args', [''])[0] == 'designs' for j in ctx.active(('test',)))
    waiting = any(e.get('args', [''])[0] == 'designs' for e in ctx.queue)
    return 'running' if running else 'waiting' if waiting else None


def cell(value, limit):
    if value is None:
        return '<span class="muted">Not scored</span>'
    tag = ui.status_tag('Pass', 'ok') if value <= limit else ui.status_tag('Miss', 'bad')
    return f'{value:.2f}% {tag}'


def board_table(run, tier):
    rows = run['board'].get(tier, [])
    limit = run['limit'].get(tier, 5.0)
    labels = run['sections']
    body = []
    for r in rows:
        title = ui.escape(r['title']) + (' ' + ui.status_tag('Tested on one event', 'warn') if r.get('one_event') else '')
        every = f"{r['every_seed']} of {r['sections']}"
        body.append([title] + [cell(m, limit) for m in r['means']] + [f"<strong>{r['passed']} of {r['sections']}</strong>", every])
    short = [label.replace('Earlier ', '').replace('Newest ', 'Newest: ').replace('Downturn ', 'Downturn: ') for label in labels]
    return ui.table(['Design'] + short + ['Passed (average)', 'Passed on every seed'], body,
                    caption=f'{hybrid_designs.TITLES.get(tier, tier)}: average 12-month miss against the real numbers')


def run_card(run, first):
    when = ui.when(run.get('finished'))
    seeds = run['seeds']
    start = run.get('first', 0)
    start = (start if isinstance(start, int) else 0) + 1
    head = (f"<p>Finished {when} · seeds {start} to {start + seeds - 1} · {run['years']} made-up years · {run.get('trees', '')} trees per forest · "
            f"history {ui.escape(run.get('history', ''))}. A section passes when the average 12-month miss is within "
            f"{run['limit'].get('home', 5.0):g}% of the real numbers.</p>")
    parts = ''.join(f'<h3>{ui.escape(hybrid_designs.TITLES.get(t, t))}</h3>' + board_table(run, t) for t in run['tiers'])
    caveat = ('<p class="hint">The strain rule (hot housing and hot rates at once) switched on in only one place in the whole history, spring 2022, '
              'just before the downturn it is scored on. It has been tested on one event, so its downturn score is not yet proof. '
              'The boom trigger (hot housing and cheap money at once) switched on six times: 1998, 2001, 2002 to 2003, 2005, 2012 to 2013 and '
              '2020 to 2021. Five were followed by rises of 9% to 18%; the 2005 one by a rise of about 1%.</p>')
    title = 'Latest results' if first else f"Earlier run {run['name']}"
    return ui.card(title, head + parts + caveat, 'designs-latest' if first else f"designs-{run['name']}")


def start_form(token, state):
    tiers = ''.join(ui.check(f'tier_{t}', hybrid_designs.TITLES[t], t == 'home') for t in hybrid_designs.TIERS)
    fields = ('<div class="fields two">'
              + ui.field('Seeds', ui.number('seeds', 1, 10, 5), 'Each seed makes its own made-up years and forests. The result counts only if it holds on every seed.')
              + ui.field('First seed', ui.number('first', 1, 91, 1), 'Start at 6 with 5 seeds to check a result on seeds it has never seen.')
              + ui.field('Made-up years', ui.number('years', 0, 1200, 250, step=10), '250 to 500 passed in the simulations; 550 and above missed the boom.')
              + ui.field('Trees per forest', ui.number('trees', 50, 1000, 300, step=50), 'More trees: steadier, slower.')
              + '</div>'
              + f'<div class="field"><span class="field-label">Home values</span><div class="seg-row">{tiers}</div></div>'
              + '<p class="hint">About 1 to 3 minutes per seed for each home value on this server; it uses one job slot and runs beside training.</p>')
    confirm = ('Start the hybrid designs test?', 'It scores every design on today\'s verified data. It trains no model and changes nothing the '
               'website shows.', 'Start test', False)
    locked = {'running': 'The hybrid designs test is running.', 'waiting': 'The hybrid designs test is waiting for a job slot.'}.get(state)
    return ui.form('designs/start', token, 'Start test', fields, confirm=confirm, disabled_reason=locked)


def register(router, ctx):
    @router.get('/admin/designs')
    def designs_page(request: Request):
        row = ctx.require(request)
        state = busy(ctx)
        if state:
            ctx.watch()
        body = ui.heading('Hybrid designs', 'The designs that passed in the offline simulations, tested for real on today\'s verified data. '
                          'Each one is scored on the same six sections as the Test page: the newest 24 months, the four 24-month periods before '
                          'them and the housing downturn. '
                          + ui.info('How the designs are tested', '<p>For every section a design sees only the months before it starts, and each '
                                    'forecast uses only months up to its own date. Blend weights are chosen on the 48 checking months just before the '
                                    'section, never on the section itself.</p><p>Training history is Zillow, and before March 2000 the FHFA San Diego '
                                    'index rescaled to meet it. Made-up years are real stretches of that earlier history in new orders, slightly '
                                    'resized; they are used for training only and never scored.</p>'))
        if state:
            body += ui.card('Now', f'<p>The test is {"running" if state == "running" else "waiting for a job slot"}. '
                            'Follow it in the job log; <a href="/admin/designs">reload</a> when it finishes.</p>', 'designs-now', status=('Running', 'warn'))
        runs = saved_runs(ctx.root)
        for n, run in enumerate(runs[:3]):
            body += run_card(run, n == 0)
        if not runs:
            body += ui.card('Results', '<p>No runs yet.</p>', 'designs-latest')
        body += ui.card('Start a test', start_form(row['csrf'], state), 'designs-start')
        return ctx.page('Designs', body, row, active='designs')

    @router.post('/admin/designs/start')
    async def designs_start(request: Request):
        _, data = await ctx.protected(request)
        try:
            seeds = int(data.get('seeds', 5))
            first = int(data.get('first', 1))
            years = int(data.get('years', 250))
            trees = int(data.get('trees', 300))
        except (TypeError, ValueError) as exc:
            raise HTTPException(422, 'Check the test settings.') from exc
        if not (1 <= seeds <= 10 and 1 <= first <= 91 and 0 <= years <= 1200 and 50 <= trees <= 1000):
            raise HTTPException(422, 'Seeds 1 to 10, first seed 1 to 91, made-up years 0 to 1200, trees 50 to 1000.')
        tiers = [t for t in hybrid_designs.TIERS if data.get(f'tier_{t}')] or ['home']
        if busy(ctx):
            raise HTTPException(409, 'The hybrid designs test is already running or waiting.')
        args = ['designs', f'seeds={seeds}', f'first={first - 1}', f'years={years}', f'trees={trees}', 'tiers=' + ','.join(tiers)]
        ctx.start_job(f'Hybrid designs test (seeds {first} to {first + seeds - 1}, {years} made-up years)', args, stoppable=True, repo=request.app.state.repo)
        request.app.state.repo.event('admin', f'Hybrid designs test started: seeds {first} to {first + seeds - 1}, {years} made-up years, {", ".join(tiers)}')
        return ctx.back('/admin/designs#designs-now', stay=False)
