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


def rebuild(engine, progress=print, check_only=False):
    from marketmirror.database import design as d, seed
    with engine.connect() as c:
        old = sorted(set(inspect(c).get_table_names()))
        if 'model_versions' in old or 'old_admins' in old:
            raise Stop('This database already has the new design (or a rebuild was interrupted). Nothing was changed.')
        kept = read_kept(c)
    check_model_inputs(kept, seed.codes())
    progress(f"Keeping {len(kept['admins'])} administrator account(s), "
             f"{sum(1 for a in kept['admins'] if a['secret_encrypted'])} authenticator(s), {len(kept['codes'])} recovery code(s), "
             + (f"and the live model {kept['model']['id']} with {len(kept['features'])} inputs and {len(kept['results'])} tested forecasts."
                if kept['model'] else 'and no live model (none is approved).'))
    if check_only:
        progress('Check only: nothing was changed.')
        return None
    pairs = [(t, 'old_' + t) for t in old]
    with engine.begin() as c:
        rename(c, pairs)
    progress(f'Renamed the {len(old)} old tables (kept until the copy is checked).')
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
