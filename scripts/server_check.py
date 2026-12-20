# /scripts/server_check.py
# Server check: database structure and data, and why the startup tests failed (prints no passwords); run with .venv/bin/python -m scripts.server_check
import os, re, subprocess, sys, traceback
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; os.chdir(ROOT); sys.path.insert(0, str(ROOT))
def head(t):
    print('\n==== ' + t)
head('Code')
print(subprocess.run(['git', 'log', '--oneline', '-1'], capture_output=True, text=True).stdout.strip())
print('db folder:', sorted(p.name for p in (ROOT / 'db').iterdir()))
head('Startup test summary')
q = ROOT / 'runtime' / 'quality'
for name in ('startup-summary.txt', 'critical-summary.txt'):
    p = q / name
    print(f'-- {name}:', p.read_text(errors='replace')[-1500:] if p.is_file() else 'missing')
log = q / 'critical.txt'
if log.is_file():
    lines = log.read_text(errors='replace').splitlines()
    keep = [l for l in lines if re.search(r'FAILED|ERROR|^E |Error|Exception|^tests/.*:\d+:', l)]
    print('-- failures in critical.txt:'); print('\n'.join(keep[-60:]))
from sqlalchemy import inspect, text
from marketmirror.core.config import database_url
from marketmirror.database import schema, upgrade
from marketmirror.database.repository import Repository
for label, test in (('PRODUCTION', False), ('TEST', True)):
    head(f'{label} database')
    try:
        url = database_url(test); print('url:', url.render_as_string(hide_password=True))
        repo = Repository.connect(url)
        with repo.engine.connect() as c:
            print('MySQL', c.execute(text('SELECT VERSION()')).scalar(), '| user', c.execute(text('SELECT CURRENT_USER()')).scalar())
            ins = inspect(c); tables = set(ins.get_table_names()); views = set(ins.get_view_names()); want = set(schema.metadata.tables)
            print('missing tables:', sorted(want - tables) or 'none'); print('extra tables:', sorted(tables - want) or 'none'); print('views:', sorted(views) or 'none')
            for t in schema.metadata.sorted_tables:
                if t.name not in tables: continue
                have = {col['name'] for col in ins.get_columns(t.name)}; need = set(t.columns.keys())
                fks = len(ins.get_foreign_keys(t.name)); n = c.execute(text(f'SELECT COUNT(*) FROM `{t.name}`')).scalar()
                problems = []
                if need - have: problems.append(f'missing columns {sorted(need - have)}')
                if have - need: problems.append(f'extra columns {sorted(have - need)}')
                if fks != len(t.foreign_key_constraints): problems.append(f'{fks} foreign keys, expected {len(t.foreign_key_constraints)}')
                print(f'  {t.name}: {n} rows' + ('  <-- ' + '; '.join(problems) if problems else ''))
            for t in sorted(tables - want):
                print(f'  {t} (not in the app): {c.execute(text(f"SELECT COUNT(*) FROM `{t}`")).scalar()} rows, referenced by', [fk['referred_table'] for fk in ins.get_foreign_keys(t)])
            grants = [r[0] for r in c.execute(text('SHOW GRANTS'))]; print('grants:'); [print('  ', g) for g in grants]
            if not test:
                ptr = c.execute(text("SELECT payload FROM automation_settings WHERE `key`='prepared_market_active'")).scalar()
                print('active published version pointer:', ptr)
                print('market_ copies left in settings:', c.execute(text("SELECT COUNT(*) FROM automation_settings WHERE `key` LIKE 'market!_%' ESCAPE '!'")).scalar())
                print('models by state:', c.execute(text('SELECT state, COUNT(*) FROM models GROUP BY state')).all())
        try: print('upgrade plan:', upgrade.plan(repo.engine) or 'nothing to change (structure is current)')
        except Exception as exc: print('upgrade plan FAILED:', type(exc).__name__, exc)
        try: repo.verify_integrity(); print('integrity check: OK')
        except Exception as exc: print('integrity check FAILED:', type(exc).__name__, exc)
        if not test:
            try:
                from marketmirror.data.prepared_market import published
                p = published(repo)
                if not p: print('published data: nothing published yet'); raise SystemExit
                print('published version', p['version'], '| model', p['model_id'], '| forecast months', sum(len(v) for v in p['forecasts'].values()))
            except SystemExit: pass
            except Exception as exc: print('published data FAILED:', type(exc).__name__, exc)
        repo.engine.dispose()
    except Exception:
        print('COULD NOT CHECK:', ''.join(traceback.format_exception_only(*sys.exc_info()[:2])).strip()[:600])
head('Live database tests run alone (test database only)')
env = dict(os.environ, MM_RUN_MYSQL_TESTS='1', MM_STRICT_TESTS='1')
r = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-x', 'tests/database/test_mysql_live.py', 'tests/database/test_upgrade.py'], capture_output=True, text=True, env=env)
print('\n'.join((r.stdout + r.stderr).splitlines()[-60:]))
