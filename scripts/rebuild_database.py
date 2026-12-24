# /scripts/rebuild_database.py
"""One-time rebuild of the database to the report's design (marketmirror/database/design.py).

Keeps only the administrator accounts, their authenticators and recovery codes, and the approved (live) model with its test results.
Everything else is purged: market data is downloaded again after the rebuild. Run it with the service stopped:

    sudo systemctl stop marketmirror
    .venv/bin/python -m scripts.rebuild_database            (add --check to only report what would be kept)
    sudo systemctl start marketmirror

The old tables are renamed, not deleted, until every kept row is in the new tables and counted. If any step fails, the new tables are
removed and the old ones get their names back, so the database is as it was. On success the old tables are dropped and this file deletes
itself."""
import argparse
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from sqlalchemy import create_engine, inspect, text, select, insert, func, MetaData, Table


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def when(value):
    """A stored date as a naive UTC datetime, whatever form the old table kept it in."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo is None else value.astimezone(timezone.utc).replace(tzinfo=None)
    parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed


class Stop(Exception):
    """A reason to stop before anything is changed."""


# ---------- reading what is kept from the old tables ----------
def old_table(c, name):
    return Table(name, MetaData(), autoload_with=c)


def rows(c, name, *where):
    t = old_table(c, name)
    q = select(t)
    for w in where:
        q = q.where(w(t))
    return [{k: float(v) if isinstance(v, Decimal) else v for k, v in r._mapping.items()} for r in c.execute(q)]


def settings_blob(c):
    if 'automation_settings' not in inspect(c).get_table_names():
        return {}
    t = old_table(c, 'automation_settings')
    return {r.key: r.payload for r in c.execute(select(t.c.key, t.c.payload))}


def read_kept(c):
    """Everything the rebuild keeps, read from the old tables, as plain rows."""
    from marketmirror.security import totp
    from marketmirror.security.enrollment import encryption_key
    import json
    names = set(inspect(c).get_table_names())
    for needed in ('admins', 'recovery_codes', 'models'):
        if needed not in names:
            raise Stop(f'The old table {needed} is missing, so this is not the database this script expects.')
    blob = {k: (json.loads(v) if isinstance(v, str) else v) for k, v in settings_blob(c).items()}
    admins = rows(c, 'admins')
    if not admins:
        raise Stop('There are no administrator accounts to keep.')
    fernet = encryption_key()
    kept_admins = []
    for a in admins:
        name = a['username']
        account = blob.get('account:' + name) or {}
        mfa = blob.get('mfa:' + name) or {}
        secret_encrypted = mfa.get('secret')
        if not secret_encrypted:
            plain = totp.secret_for(name)
            if plain:
                try:
                    totp.secret_bytes(plain)
                except ValueError as exc:
                    raise Stop(f'The authenticator key for {name} in .env is not usable ({exc}). Nothing was changed.') from None
                secret_encrypted = fernet.encrypt(plain.encode()).decode()
        else:
            try:
                fernet.decrypt(secret_encrypted.encode())
            except Exception:
                raise Stop(f'The saved authenticator key for {name} cannot be read with MM_AUTH_KEY. Nothing was changed.') from None
        temporary = bool(account.get('setup'))
        created = when(a.get('created_at')) or now()
        kept_admins.append(dict(
            username=name, password_hash=a['password_hash'], password_set_at=created, password_temporary=temporary,
            password_expires_at=when(account.get('expires')) if temporary else None,
            setup_completed_at=None if temporary or not secret_encrypted else created,
            failed_attempts=int(a.get('failures') or 0), locked_until=when(a.get('locked_until')), created_at=created, removed_at=None,
            secret_encrypted=secret_encrypted, last_time_step=(blob.get('totp:' + name) or {}).get('counter')))
    codes = [dict(code_hash=r['code_hash'], username=r['username'], created_at=when(r['created_at']), used_at=when(r.get('used_at')))
             for r in rows(c, 'recovery_codes')]
    live = rows(c, 'models', lambda t: t.c.state == 'approved')
    live.sort(key=lambda m: str(m.get('tested_at') or m.get('trained_at') or ''), reverse=True)
    model = live[0] if live else None
    features, results, meta = [], [], {}
    if model:
        for need in ('train_through', 'validation_through', 'lookback', 'hidden', 'layers', 'learning_rate', 'training_data_path', 'training_data_sha256'):
            if model.get(need) in (None, ''):
                raise Stop(f'The live model {model["id"]} has no {need}, so it cannot be carried over safely.')
        features = sorted(rows(c, 'model_features', lambda t: t.c.model_id == model['id']), key=lambda f: f['position'])
        if any(f.get('mean') is None or f.get('sd') is None for f in features):
            raise Stop(f'The live model {model["id"]} is missing the scaling of an input.')
        if 'model_series_results' in names:
            results = rows(c, 'model_series_results', lambda t: t.c.model_id == model['id'])
        reports = rows(c, 'model_reports', lambda t: t.c.model_id == model['id']) if 'model_reports' in names else []
        meta = old_record(model, features, results, reports)
    return dict(admins=kept_admins, codes=codes, model=model, features=features, results=results, meta=meta)


# The old models table: record key -> column (the same unless renamed), and the per-series result columns.
OLD_COLUMNS = ('protocol', 'baseline_policy', 'diagnostic_version', 'output_head', 'precision', 'first_month', 'last_month', 'train_through',
               'validation_through', 'started_at', 'trained_at', 'tested_at', 'training_data_path', 'best_epoch', 'epochs', 'total_epochs',
               'continued_from', 'seed', 'learning_rate', 'hidden', 'layers', 'lookback', 'admin_tested', 'eligible', 'artifact_reproduced',
               'compatibility_passed', 'reason', 'range_note', 'artifact_sha256', 'training_data_sha256')
OLD_RENAMED = {'precision': 'model_precision'}
OLD_BOOLEANS = ('admin_tested', 'eligible', 'artifact_reproduced', 'compatibility_passed', 'lstm_eligible', 'baseline_eligible')
OLD_SERIES = ('method', 'reason', 'lstm_error', 'baseline_error', 'error_limit', 'tolerance', 'error_allowance', 'lstm_validation', 'baseline_validation',
              'residual_quantile', 'lstm_residual_quantile', 'baseline_residual_quantile', 'lstm_eligible', 'baseline_eligible', 'test_months',
              'validation_months', 'training_targets', 'verified_months', 'horizon_months', 'test_origins')


def _plain(key, value):
    if isinstance(value, datetime):
        return value.isoformat()
    if key in OLD_BOOLEANS and value is not None:
        return bool(value)
    return value


def old_record(model, features, results, reports):
    """The live model's whole record as the program kept it before the rebuild (the old model store read it back the same way)."""
    import json
    meta = {}
    for key in OLD_COLUMNS:
        value = model.get(OLD_RENAMED.get(key, key))
        if value is not None:
            meta[key] = _plain(key, value)
    if model.get('protocol') == 'five-v1':
        for key in ('continued_from', 'seed'):
            meta.setdefault(key, model.get(key))
    if features:
        meta['features'] = [f['feature'] for f in features]
        meta['mean'] = [float(f['mean']) for f in features]
        meta['sd'] = [float(f['sd']) for f in features]
    if results:
        meta['methods'] = {r['series']: {k: _plain(k, r[k]) for k in OLD_SERIES if r.get(k) is not None} for r in results}
    for r in reports:
        body = r['body']
        meta[r['name']] = json.loads(body) if isinstance(body, (str, bytes)) else body
    return meta


def check_model_inputs(kept, series):
    unknown = sorted({f['feature'] for f in kept['features']} - set(series))
    if unknown:
        raise Stop('The live model reads inputs with no matching series: ' + ', '.join(unknown) + '. Nothing was changed.')
    missing = sorted({r['series'] for r in kept['results']} - set(series))
    if missing:
        raise Stop('The live model has results for unknown series: ' + ', '.join(missing) + '. Nothing was changed.')


# ---------- writing it into the new tables ----------
def write_kept(c, kept):
    from marketmirror.database import design as d, seed
    from marketmirror.forecasting.test_settings import group_of
    ids = {}
    for a in kept['admins']:
        row = {k: v for k, v in a.items() if k not in ('secret_encrypted', 'last_time_step')}
        ids[a['username']] = c.execute(insert(d.admins).values(**row)).inserted_primary_key[0]
        if a['secret_encrypted']:
            c.execute(insert(d.authenticators).values(admin_id=ids[a['username']], secret_encrypted=a['secret_encrypted'],
                                                      last_time_step=a['last_time_step'], enrolled_at=a['created_at']))
    if kept['codes']:
        c.execute(insert(d.recovery_codes), [dict(code_hash=r['code_hash'], admin_id=ids[r['username']], created_at=r['created_at'] or now(),
                                                  used_at=r['used_at']) for r in kept['codes']])
    m = kept['model']
    if not m:
        return ids
    from marketmirror.database import model_store
    from marketmirror.database.update import set_model_state
    model_store.add(c, m['id'], 'candidate', m['artifact'], kept['meta'])
    evaluation = c.execute(select(func.max(d.evaluations.c.evaluation_id)).where(d.evaluations.c.candidate_version_id == m['id'])).scalar_one_or_none()
    set_model_state(c, m['id'], 'approved', note='Carried over as the live model when the database was rebuilt.', evaluation=evaluation)
    return ids


def next_month(month):
    y, mo = int(month[:4]), int(month[5:7])
    y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return f'{y:04d}-{mo:02d}'


def verify(c, kept):
    """Every kept row is in the new tables. Returns the counts."""
    from marketmirror.database import design as d
    def count(table, *where):
        q = select(func.count()).select_from(table)
        for w in where:
            q = q.where(w)
        return c.execute(q).scalar()
    want = dict(admins=len(kept['admins']), authenticators=sum(1 for a in kept['admins'] if a['secret_encrypted']), recovery_codes=len(kept['codes']),
                live_model=1 if kept['model'] else 0, model_features=len(kept['features']))
    have = dict(admins=count(d.admins), authenticators=count(d.authenticators), recovery_codes=count(d.recovery_codes),
                live_model=count(d.version_decisions, d.version_decisions.c.decision == 'approved'), model_features=count(d.model_features))
    if want != have:
        raise RuntimeError(f'Counts do not match after copying: expected {want}, found {have}.')
    names = {r[0] for r in c.execute(select(d.admins.c.username))}
    if names != {a['username'] for a in kept['admins']}:
        raise RuntimeError('The administrator names do not match after copying.')
    return have


# ---------- the rebuild ----------
def rename(c, pairs):
    if not pairs:
        return
    if c.dialect.name == 'mysql':
        c.execute(text('RENAME TABLE ' + ', '.join(f'`{a}` TO `{b}`' for a, b in pairs)))
    else:
        for a, b in pairs:
            c.execute(text(f'ALTER TABLE "{a}" RENAME TO "{b}"'))


def drop(c, tables):
    q = '`' if c.dialect.name == 'mysql' else '"'
    if c.dialect.name == 'mysql':
        c.execute(text('SET FOREIGN_KEY_CHECKS=0'))
    else:
        c.execute(text('PRAGMA foreign_keys=OFF'))
    try:
        for t in tables:
            c.execute(text(f'DROP TABLE IF EXISTS {q}{t}{q}'))
    finally:
        c.execute(text('SET FOREIGN_KEY_CHECKS=1' if c.dialect.name == 'mysql' else 'PRAGMA foreign_keys=ON'))


def named_constraints(c):
    """Every named check and foreign key on the current tables (MySQL keeps these names unique across the whole database)."""
    if c.dialect.name != 'mysql':
        return []
    schema = c.execute(text('SELECT DATABASE()')).scalar()
    found = []
    for table, name in c.execute(text(
            "SELECT TABLE_NAME, CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS WHERE CONSTRAINT_SCHEMA = :s AND CONSTRAINT_TYPE = 'CHECK' "
            'ORDER BY TABLE_NAME, CONSTRAINT_NAME'), {'s': schema}):
        found.append(dict(kind='check', table=table, name=name, clause=check_clause(c, table, name)))
    keys = {}
    for table, name, column, ref_table, ref_column, update_rule, delete_rule in c.execute(text(
            'SELECT k.TABLE_NAME, k.CONSTRAINT_NAME, k.COLUMN_NAME, k.REFERENCED_TABLE_NAME, k.REFERENCED_COLUMN_NAME, r.UPDATE_RULE, r.DELETE_RULE '
            'FROM information_schema.KEY_COLUMN_USAGE k JOIN information_schema.REFERENTIAL_CONSTRAINTS r '
            'ON r.CONSTRAINT_SCHEMA = k.CONSTRAINT_SCHEMA AND r.CONSTRAINT_NAME = k.CONSTRAINT_NAME AND r.TABLE_NAME = k.TABLE_NAME '
            'WHERE k.CONSTRAINT_SCHEMA = :s AND k.REFERENCED_TABLE_NAME IS NOT NULL ORDER BY k.TABLE_NAME, k.CONSTRAINT_NAME, k.ORDINAL_POSITION'),
            {'s': schema}):
        key = keys.setdefault((table, name), dict(kind='foreign', table=table, name=name, columns=[], ref_table=ref_table, ref_columns=[],
                                                  on_update=update_rule, on_delete=delete_rule))
        key['columns'].append(column)
        key['ref_columns'].append(ref_column)
    return found + list(keys.values())


def check_clause(c, table, name):
    """A check's rule exactly as the table's own definition writes it."""
    created = c.exec_driver_sql(f'SHOW CREATE TABLE `{table}`').fetchone()[1]
    start = f'CONSTRAINT `{name}` CHECK ('
    for line in created.splitlines():
        line = line.strip().rstrip(',')
        if line.startswith(start) and line.endswith(')'):
            return line[len(start):-1]
    raise Stop(f'The check {name} on {table} could not be read. Nothing was changed.')


def automatic(item):
    """A name MySQL made up itself (table_chk_N, table_ibfk_N): it follows its table when the table is renamed."""
    import re
    return re.fullmatch(re.escape(item['table']) + r'_(chk|ibfk)_\d+', item['name']) is not None


def held_name(name):
    return ('old_' + name)[:64]


def _add(item, table, name, ref_table):
    if item['kind'] == 'check':
        return f"ADD CONSTRAINT `{name}` CHECK ({item['clause']})"
    cols = ', '.join(f'`{x}`' for x in item['columns'])
    refs = ', '.join(f'`{x}`' for x in item['ref_columns'])
    return (f"ADD CONSTRAINT `{name}` FOREIGN KEY ({cols}) REFERENCES `{ref_table}` ({refs}) "
            f"ON DELETE {item['on_delete']} ON UPDATE {item['on_update']}")


def _swap(c, item, table, from_name, to_name, ref_table):
    dropping = f'DROP CHECK `{from_name}`' if item['kind'] == 'check' else f'DROP FOREIGN KEY `{from_name}`'
    c.execute(text('SET FOREIGN_KEY_CHECKS=0'))
    try:
        c.exec_driver_sql(f'ALTER TABLE `{table}` {dropping}, ' + _add(item, table, to_name, ref_table))
    finally:
        c.execute(text('SET FOREIGN_KEY_CHECKS=1'))


def hold_names(c, constraints):
    """Give each named constraint on the renamed old tables a temporary old_ name, so the new tables can use the report's names."""
    done = []
    try:
        for item in constraints:
            if item['name'].startswith('old_') or automatic(item):
                continue
            _swap(c, item, 'old_' + item['table'], item['name'], held_name(item['name']), 'old_' + item.get('ref_table', ''))
            done.append(item)
    except Exception:
        release_names(c, done, renamed=True)
        raise
    return done


def release_names(c, held, renamed=False):
    """Give the old constraints their own names back (after the old tables have their names back, unless renamed is set)."""
    for item in reversed(held):
        prefix = 'old_' if renamed else ''
        _swap(c, item, prefix + item['table'], held_name(item['name']), item['name'], prefix + item.get('ref_table', ''))


def strays(c, tables):
    """Tables of the new design that a start on the old structure created beside the old tables: same columns as the design, no rows.
    Old tables that share a name with a new one have different columns, so they are never counted here."""
    from marketmirror.database import design as d
    found, filled = [], []
    for name in sorted(set(tables) & set(d.metadata.tables)):
        columns = {col['name'] for col in inspect(c).get_columns(name)}
        if columns != {col.name for col in d.metadata.tables[name].columns}:
            continue
        rows_in = c.execute(select(func.count()).select_from(d.metadata.tables[name])).scalar()
        (filled if rows_in else found).append(name)
    return found, filled


def rebuild(engine, progress=print, check_only=False):
    from marketmirror.database import design as d, seed, upgrade
    with engine.connect() as c:
        tables = set(inspect(c).get_table_names())
        if 'old_admins' in tables:
            raise Stop('A rebuild was interrupted: the old tables still have old_ names. Nothing was changed.')
        if not tables & set(upgrade.OLD_MARKERS):
            raise Stop('This database already has the new design. Nothing was changed.')
        empty, filled = strays(c, tables)
        if filled:
            raise Stop('These new-design tables already hold rows next to the old tables: ' + ', '.join(filled)
                       + '. Nothing was changed; send this message to the team.')
        old = sorted(tables - set(empty))
        kept = read_kept(c)
        constraints = [item for item in named_constraints(c) if item['table'] not in empty]
        taken = {item['name'] for item in constraints}
        if any(held_name(item['name']) in taken for item in constraints if not item['name'].startswith('old_') and not automatic(item)):
            raise Stop('A constraint already uses a temporary old_ name, so this database is not the one this script expects. Nothing was changed.')
    check_model_inputs(kept, seed.codes())
    progress(f"Keeping {len(kept['admins'])} administrator account(s), "
             f"{sum(1 for a in kept['admins'] if a['secret_encrypted'])} authenticator(s), {len(kept['codes'])} recovery code(s), "
             + (f"and the live model {kept['model']['id']} with {len(kept['features'])} inputs and {len(kept['results'])} tested forecasts."
                if kept['model'] else 'and no live model (none is approved).'))
    if empty:
        progress(f"{'Would remove' if check_only else 'Removing'} {len(empty)} empty new-design table(s) that a blocked start created "
                 f"beside the old tables (they hold no rows): {', '.join(empty)}.")
    if check_only:
        progress('Check only: nothing was changed.')
        return None
    if empty:
        with engine.begin() as c:
            drop(c, empty)
    pairs = [(t, 'old_' + t) for t in old]
    with engine.begin() as c:
        rename(c, pairs)
    held = []
    try:
        with engine.begin() as c:
            held = hold_names(c, constraints)
    except Exception:
        with engine.begin() as c:
            rename(c, [(b, a) for a, b in pairs])
        progress('The old constraint names could not be set aside. The old tables have their names back; nothing was changed.')
        raise
    progress(f'Renamed the {len(old)} old tables and set aside {len(held)} of their constraint names (kept until the copy is checked).')
    try:
        d.metadata.create_all(engine)
        with engine.begin() as c:
            seed.seed(c)
            write_kept(c, kept)
            counts = verify(c, kept)
        progress('Copied and checked: ' + ', '.join(f'{k} {v}' for k, v in counts.items()) + '.')
    except Exception:
        with engine.begin() as c:
            drop(c, [t.name for t in reversed(d.metadata.sorted_tables)])
            rename(c, [(b, a) for a, b in pairs])
            release_names(c, held)
        progress('The rebuild failed. The new tables were removed and the old tables have their names back; nothing was lost.')
        raise
    with engine.begin() as c:
        drop(c, [b for _, b in pairs])
    progress(f'Purged the {len(old)} old tables. Market data will be downloaded again by the next update.')
    return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true', help='only report what would be kept')
    args = parser.parse_args(argv)
    from marketmirror.core.config import database_url
    engine = create_engine(database_url())
    try:
        rebuild(engine, check_only=args.check)
    except Stop as reason:
        print(reason)
        return 1
    finally:
        engine.dispose()
    if not args.check:
        here = Path(__file__)
        here.unlink(missing_ok=True)
        print('Done. This script deleted itself.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
