# /marketmirror/admin/pages/series.py
"""Data updates > Sources and rules > Add a data series: check a FRED series or a CSV file, pick its date and value columns from what the file holds,
then add it as a possible model input. Every value is checked to be a number before it is saved."""
import re
from datetime import datetime, timezone
from fastapi import Request, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select, insert, delete
from marketmirror.admin import ui

KINDS = {'date': ('Dates', 'ok'), 'number': ('Numbers', 'ok'), 'text': ('Text', 'neutral')}


def key_for(name, taken):
    base = 'x_' + (re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')[:30] or 'series')
    key, n = base, 2
    while key in taken:
        key, n = f'{base[:34]}_{n}', n + 1
    return key


def listing(repo, t):
    from marketmirror.database.design import custom_series
    rows = repo.rows(select(custom_series).order_by(custom_series.c.added_at))
    if not rows:
        return '<p>No series added yet.</p>'
    body = [[ui.escape(r['name']), f'<code>{ui.escape(r["series_key"])}</code>', ui.escape(r['frequency']), f'{ui.escape(r["date_column"])} → {ui.escape(r["value_column"])}',
             ui.dialog('Remove', f'Remove {r["name"]}', ui.form('sources/remove', t, 'Remove this series', ui.hidden(key=r['series_key']), 'danger'),
                       'danger', intro='It is no longer downloaded or offered as a model input. Its stored values and any model that used it are kept.')] for r in rows]
    return ui.table(['Series', 'Key', 'How often', 'Columns used', 'Action'], body, 'Added data series')


def add_card(repo, t, preview=''):
    form = ui.form('sources/check', t, 'Check the file', '<div class="fields two">'
                   + ui.field('Name', '<input name="name" maxlength="100" required placeholder="Rent index (San Diego)">')
                   + ui.field('FRED series ID or https address of a CSV file', '<input name="address" maxlength="1024" required placeholder="CUUSA424SEHA">',
                              'A FRED ID is enough. For another website, use the address of the .csv file itself.')
                   + ui.field('Place', '<select name="area"><option value="San Diego">San Diego</option><option value="U.S.">U.S.</option></select>')
                   + ui.field('Unit', '<input name="unit" maxlength="20" required placeholder="index">') + '</div>'
                   + ui.check('zero_ok', 'Zero is a real value for this series (like a 0/1 flag)', False), 'secondary')
    return ui.card('Add a data series', preview + form + '<h3>Added series</h3>' + listing(repo, t), 'add-series',
                   note='Check the file first: Market Mirror shows every column and what it holds, and you pick the date and value columns.'
                   + ui.info('About adding a series', '<p>An added series is downloaded with the economic indicators and can be ticked as a model input on Train.</p>'
                             '<p>Each value must be a number; dollar signs, commas and % are allowed. A file with words or blanks in the value column is refused, '
                             'so a wrong column never reaches the model.</p><p>Yearly or quarterly data has only one value per year or quarter; '
                             'the other months are left empty, not guessed.</p>'))


def register(router, ctx):
    from marketmirror.data import providers, indicators

    def fetch(address):
        url = providers.safe_address(address)
        try:
            raw = providers.fetch_provider(url).content
        except providers.ProviderError as exc:
            raise ValueError(str(exc)) from exc
        return url, raw

    @router.post('/admin/sources/check')
    async def check_series(request: Request):
        row, data = await ctx.protected(request)
        repo, t = request.app.state.repo, row['csrf']
        name = str(data.get('name', '')).strip()[:100]
        try:
            if not name:
                raise ValueError('Enter a name.')
            url, raw = fetch(data.get('address', ''))
            columns = providers.column_report(raw)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        dates = [c['name'] for c in columns if c['kind'] == 'date']
        numbers = [c['name'] for c in columns if c['kind'] == 'number']
        if not dates or not numbers:
            raise HTTPException(422, 'The file needs one column of dates and one column of numbers. Found: '
                                + ', '.join(f'{c["name"]} ({KINDS[c["kind"]][0].lower()})' for c in columns))
        table = ui.table(['Column', 'Holds', 'Cells with a value', 'First values', 'Last values'],
                         [[ui.escape(c['name']), ui.status_tag(*KINDS[c['kind']]), f'{c["filled"]:,}', ui.escape(', '.join(c['first'])), ui.escape(', '.join(c['last']))] for c in columns],
                         'Columns in the file')
        pick = lambda field, label, names: ui.field(label, f'<select name="{field}">' + ''.join(f'<option>{ui.escape(n)}</option>' for n in names) + '</select>')
        hidden = ui.hidden(name=name, address=url, area=str(data.get('area', 'U.S.')), unit=str(data.get('unit', ''))[:20], zero_ok='1' if data.get('zero_ok') == '1' else '')
        preview = ('<div class="series-preview"><h3>What the file holds</h3>' + table
                   + ui.form('sources/add', t, 'Add this series', hidden + '<div class="fields two">' + pick('date_column', 'Date column', dates)
                             + pick('value_column', 'Value column', numbers) + '</div>', 'primary') + '</div>')
        from marketmirror.admin.pages.settings import sources_body
        return ctx.page('Sources and rules', sources_body(repo, t, preview), row, active='sources')

    @router.post('/admin/sources/add')
    async def add_series(request: Request):
        _, data = await ctx.protected(request)
        repo = request.app.state.repo
        from marketmirror.database.design import custom_series
        from marketmirror.database import seed
        name = str(data.get('name', '')).strip()[:100]
        try:
            url, raw = fetch(data.get('address', ''))
            area = 'San Diego' if data.get('area') == 'San Diego' else 'U.S.'
            adapter = providers.CsvAdapter('check', url, str(data.get('date_column', '')), str(data.get('value_column', '')), 'San Diego, CA' if area == 'San Diego' else 'US')
            rows = adapter.parse(raw)
            zero_ok = data.get('zero_ok') == '1'
            bad = [r for r in rows if (r['value'] < 0 if zero_ok else r['value'] <= 0)]
            if bad:
                raise ValueError(f'{len(bad)} values are {"below zero" if zero_ok else "zero or below"}, first {bad[0]["month"]} = {bad[0]["value"]:g}. Pick another column.')
            unit = str(data.get('unit', '')).strip()[:20]
            if not name or not unit:
                raise ValueError('Enter a name and a unit.')
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        indicators.install(repo)
        key = key_for(name, set(indicators.BY_KEY) | {'home', 'rent', 'stock', 'home_lower', 'home_upper', 'rate15', 'rate30', 'cpi', 'fhfa'})
        frequency = providers.frequency_of([r['month'] + '-01' for r in rows])
        with repo.engine.begin() as c:
            c.execute(insert(custom_series).values(series_key=key, name=name, address=url, date_column=adapter.date_column, value_column=adapter.value_column,
                                                   area=area, unit=unit, zero_ok=zero_ok, frequency=frequency, added_at=datetime.now(timezone.utc).replace(tzinfo=None)))
        indicators.install(repo)
        with repo.engine.begin() as c:
            seed.seed(c)
        repo.event('settings', f'Data series added: {name} ({key}), {len(rows):,} months from {rows[0]["month"]} to {rows[-1]["month"]}, {frequency}')
        return RedirectResponse('/admin/sources#add-series', 303)

    @router.post('/admin/sources/remove')
    async def remove_series(request: Request):
        _, data = await ctx.protected(request)
        repo = request.app.state.repo
        from marketmirror.database.design import custom_series
        key = str(data.get('key', ''))
        with repo.engine.begin() as c:
            gone = c.execute(delete(custom_series).where(custom_series.c.series_key == key)).rowcount
        if not gone:
            raise HTTPException(404, 'That series is not on the list.')
        indicators.install(repo)
        repo.event('settings', f'Data series removed: {key}; its stored values are kept')
        return RedirectResponse('/admin/sources#add-series', 303)
