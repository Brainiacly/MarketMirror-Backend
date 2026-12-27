# /scripts/server_check.py
# Server check: database structure and data, and why the startup tests failed (prints no passwords); run with .venv/bin/python -m scripts.server_check
import os
import re
import subprocess
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def startup(root, run, out):
    """The code version, the db folder and the last startup test results with their failures."""
    out('\n==== Code')
    out(run(['git', 'log', '--oneline', '-1'], capture_output=True, text=True, cwd=root).stdout.strip())
    out('db folder: ' + (str(sorted(p.name for p in (root / 'db').iterdir())) if (root / 'db').is_dir() else 'missing'))
    out('\n==== Startup test summary')
    q = root / 'runtime' / 'quality'
    for name in ('startup-summary.txt', 'critical-summary.txt'):
        p = q / name
        out(f'-- {name}: ' + (p.read_text(errors='replace')[-1500:] if p.is_file() else 'missing'))
    log = q / 'critical.txt'
    if log.is_file():
        keep = [line for line in log.read_text(errors='replace').splitlines() if re.search(r'FAILED|ERROR|^E |Error|Exception|^tests/.*:\d+:', line)]
        out('-- failures in critical.txt:')
        out('\n'.join(keep[-60:]))


def mysql_only(c, out, label, sql, show):
    """A MySQL detail (version, user, grants); another database simply says it is not available."""
    from sqlalchemy import text
    try:
        out(f'{label}: {show(c.execute(text(sql)))}')
    except Exception as exc:
        out(f'{label}: not available ({type(exc).__name__})')


def database(repo, test, out):
    """Tables, columns, foreign keys and row counts against the app's design; the upgrade plan, the integrity check and what is published."""
    from sqlalchemy import func, inspect, select, table
    from marketmirror.database import design as schema, upgrade
    with repo.engine.connect() as c:
        mysql_only(c, out, 'MySQL version', 'SELECT VERSION()', lambda r: r.scalar())
        mysql_only(c, out, 'user', 'SELECT CURRENT_USER()', lambda r: r.scalar())
        ins = inspect(c)
        tables, views, want = set(ins.get_table_names()), set(ins.get_view_names()), set(schema.metadata.tables)
        out(f'missing tables: {sorted(want - tables) or "none"}')
        out(f'extra tables: {sorted(tables - want) or "none"}')
        out(f'views: {sorted(views) or "none"}')
        for t in schema.metadata.sorted_tables:
            if t.name not in tables:
                continue
            have, need = {col['name'] for col in ins.get_columns(t.name)}, set(t.columns.keys())
            fks, n = len(ins.get_foreign_keys(t.name)), c.execute(select(func.count()).select_from(table(t.name))).scalar()
            problems = ([f'missing columns {sorted(need - have)}'] if need - have else []) + ([f'extra columns {sorted(have - need)}'] if have - need else [])
            if fks != len(t.foreign_key_constraints):
                problems.append(f'{fks} foreign keys, expected {len(t.foreign_key_constraints)}')
            out(f'  {t.name}: {n} rows' + ('  <-- ' + '; '.join(problems) if problems else ''))
        for t in sorted(tables - want):
            out(f'  {t} (not in the app), refers to {[fk["referred_table"] for fk in ins.get_foreign_keys(t)]}')
        mysql_only(c, out, 'grants', 'SHOW GRANTS', lambda r: [row[0] for row in r])
    try:
        out(f'upgrade plan: {upgrade.plan(repo.engine) or "nothing to change (structure is current)"}')
    except Exception as exc:
        out(f'upgrade plan FAILED: {type(exc).__name__} {exc}')
    try:
        repo.verify_integrity()
        out('integrity check: OK')
    except Exception as exc:
        out(f'integrity check FAILED: {type(exc).__name__} {exc}')
    if not test:
        try:
            from marketmirror.data.prepared_market import published
            p = published(repo)
            out('published data: nothing published yet' if not p else
                f'published version {p["version"]} | model {p["model_id"]} | forecast months {sum(len(v) for v in p["forecasts"].values())}')
        except Exception as exc:
            out(f'published data FAILED: {type(exc).__name__} {exc}')


def main(root=ROOT, run=subprocess.run, connect=None, url_for=None, out=print):
    from marketmirror.core.config import database_url
    from marketmirror.database.repository import Repository
    connect, url_for = connect or Repository.connect, url_for or database_url
    startup(root, run, out)
    for label, test in (('PRODUCTION', False), ('TEST', True)):
        out(f'\n==== {label} database')
        try:
            url = url_for(test)
            out('url: ' + url.render_as_string(hide_password=True))
            repo = connect(url)
            try:
                database(repo, test, out)
            finally:
                repo.engine.dispose()
        except Exception:
            out('COULD NOT CHECK: ' + ''.join(traceback.format_exception_only(*sys.exc_info()[:2])).strip()[:600])
    out('\n==== Live database tests run alone (test database only)')
    r = run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-x', 'tests/database/test_mysql_live.py'], capture_output=True, text=True,
            cwd=root, env=dict(os.environ, MM_RUN_MYSQL_TESTS='1', MM_STRICT_TESTS='1'))
    out('\n'.join((r.stdout + r.stderr).splitlines()[-60:]))


if __name__ == '__main__':
    main()
