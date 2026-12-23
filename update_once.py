# /update_once.py
"""One-time update for the December 2026 release. Not part of Start All.

Run once on the server from /opt/market after pulling the new code, then restart Market Mirror:
    .venv/bin/python update_once.py            shows what will be kept and what will be emptied, then asks you to type RESET
    .venv/bin/python update_once.py --preview  shows the same list and changes nothing

What stays:
    administrator accounts, authenticator setups, recovery codes and sign-in sessions;
    every saved setting (training, tests, calculations, loan terms, layout, schedule);
    downloaded market data, its revision history and any revisions still waiting for review;
    the published data set;
    the model in use and the previous model (the one Restore would bring back), each with its files,
    its forecasts and its whole forecast test history (test results, saved forecasts and forecast evaluations);
    every backup file.

What is emptied:
    the event log, alerts, problem reports, survey answers, scheduled maintenance notices and recorded test runs;
    revision decisions already made (accepted or rejected);
    every other model (candidates never put in use, rejected models and older earlier versions), with its forecasts and files,
    plus model folders with no model record;
    the Best settings scan results and the administrator job and test output files.

Before anything changes it makes a full database backup and checks that the file is complete.
If any step fails it stops, and this file stays so it can be run again.
When it finishes it deletes itself and its test, so it cannot run twice.
"""
import shutil
import sys
from pathlib import Path

from sqlalchemy import delete, func, select

from marketmirror.core import config
from marketmirror.database import schema

EMPTIED = ('events', 'notifications', 'visitor_reports', 'surveys', 'maintenance_notices', 'test_runs')
KEPT = ('admins', 'recovery_codes', 'admin_sessions', 'automation_settings', 'sources', 'observations', 'observation_revisions',
        'market_versions', 'market_coverage', 'estimate_methods', 'market_estimates', 'market_forecast_series', 'market_forecasts')
OUTPUT_FILES = ('admin-jobs.log', 'pipeline.log', 'test-history.log', 'admin-run.txt', 'startup-summary.txt')
CONFIRM_WORD = 'RESET'


def verified_backup(make_backup=None):
    from marketmirror.operations.backup_tools import backup
    dump = Path((make_backup or backup)())
    text = dump.read_bytes()
    if not text.strip() or b'CREATE TABLE' not in text or b'Dump completed' not in text[-400:]:
        raise RuntimeError(f'The backup {dump.name} looks incomplete; nothing was changed.')
    return dump


def count(connection, name):
    table = schema.metadata.tables[name]
    return connection.execute(select(func.count()).select_from(table)).scalar_one()


def plan(repo):
    """What the update will do, without changing anything."""
    records = repo.models()
    live = [r for r in records if r['state'] == 'approved']
    if len(live) > 1:
        raise RuntimeError('More than one model is marked as in use. Fix that on the Models page first.')
    with repo.engine.connect() as c:
        emptied = {name: count(c, name) for name in EMPTIED}
        kept = {name: count(c, name) for name in KEPT}
        decided = c.execute(select(func.count()).select_from(schema.held_revisions).where(schema.held_revisions.c.status != 'pending')).scalar_one()
        pending = c.execute(select(func.count()).select_from(schema.held_revisions).where(schema.held_revisions.c.status == 'pending')).scalar_one()
    from marketmirror.forecasting import model_files
    orphans = [o['name'] for o in model_files.inventory(repo)['orphans']]
    keep_ids = sorted(model_files.protected(records))
    with repo.engine.connect() as c:
        history = {name: c.execute(select(func.count()).select_from(schema.metadata.tables[name]).where(schema.metadata.tables[name].c.model_id.in_(keep_ids))).scalar_one()
                   for name in ('forecast_runs', 'series_forecasts', 'forecast_evaluations', 'model_series_results')}
    from marketmirror.forecasting import model_files as _mf
    keep = _mf.protected(records)
    previous = _mf.previous_approved(records)
    return {'live': live[0]['id'] if live else None, 'previous': previous['id'] if previous else None, 'keep_models': sorted(keep),
            'remove_models': [r['id'] for r in records if r['id'] not in keep],
            'history': history, 'emptied': emptied, 'kept': kept, 'decided_revisions': decided, 'pending_revisions': pending, 'orphans': orphans}


def describe(p, show=print):
    show('Market Mirror one-time update')
    show('Kept:')
    show(f"  model in use: {p['live'][:8] if p['live'] else 'none (the public site shows no forecasts until a model is approved)'}")
    show(f"  previous model, kept for Restore: {p['previous'][:8] if p['previous'] else 'none'}")
    show('  each kept model keeps its files, forecasts and forecast test history')
    for name, n in p['kept'].items():
        show(f'  {name}: {n:,} rows')
    show(f"  revisions waiting for review: {p['pending_revisions']:,}")
    show('  every backup file')
    show('Emptied:')
    for name, n in p['emptied'].items():
        show(f'  {name}: {n:,} rows')
    show(f"  revision decisions already made: {p['decided_revisions']:,}")
    show(f"  other models (never used, rejected or older versions), with their forecasts and files: {len(p['remove_models']):,}")
    show(f"  model folders with no model record: {len(p['orphans']):,}")
    show('  Best settings scan results, job output and test output files')


def apply(repo, p, show=print):
    from marketmirror.forecasting import five_series, model_files
    admins_before = p['kept']['admins']
    with repo.engine.begin() as c:
        for name in EMPTIED:
            c.execute(delete(schema.metadata.tables[name]))
        c.execute(delete(schema.held_revisions).where(schema.held_revisions.c.status != 'pending'))
    show('Logs, alerts, messages, surveys, notices, test runs and decided revisions: emptied.')
    for version in p['remove_models']:
        five_series.delete_model(repo, version)
    show(f"Other models: {len(p['remove_models']):,} deleted with their forecasts and files.")
    removed = model_files.remove_orphan_folders(repo, p['orphans'])
    show(f'Model folders with no record: {len(removed):,} removed.')
    runtime = config.ROOT / 'runtime'
    scan = runtime / 'sweep'
    if scan.is_dir():
        shutil.rmtree(scan)
    for name in OUTPUT_FILES:
        (runtime / 'quality' / name).unlink(missing_ok=True)
    show('Best settings scan results, job output and test output files: removed.')
    with repo.engine.connect() as c:
        admins_after = count(c, 'admins')
        left = {name: count(c, name) for name in EMPTIED}
    records = repo.models()
    if admins_after != admins_before or admins_after == 0:
        raise RuntimeError('Administrator accounts changed during the update. Restore the backup before signing in.')
    if any(left.values()):
        raise RuntimeError('Some tables were not emptied: ' + ', '.join(k for k, v in left.items() if v))
    if sorted(r['id'] for r in records) != p['keep_models']:
        raise RuntimeError('The models left are not the model in use and the previous model. Check the Models page.')
    with repo.engine.connect() as c:
        history = {name: c.execute(select(func.count()).select_from(schema.metadata.tables[name]).where(schema.metadata.tables[name].c.model_id.in_(p['keep_models']))).scalar_one()
                   for name in ('forecast_runs', 'series_forecasts', 'forecast_evaluations', 'model_series_results')}
    if any(history[name] != p['history'][name] for name in history):
        raise RuntimeError('The kept models lost forecast test history. Restore the backup before going on.')
    show(f'Checked: {admins_after} administrator account(s) kept, ' + (f"model {p['live'][:8]} still in use" if p['live'] else 'no model in use')
         + (f", previous model {p['previous'][:8]} kept" if p['previous'] else '') + ', forecast test history of the kept models unchanged.')


def remove_self(this_file, show=print):
    this_file = Path(this_file)
    test = this_file.parent / 'tests' / 'operations' / 'test_update_once.py'
    for path in (this_file, test):
        path.unlink(missing_ok=True)
    show('This one-time script and its test have deleted themselves.')


def main(argv=None, repo=None, make_backup=None, show=print, ask=input, this_file=Path(__file__)):
    argv = sys.argv[1:] if argv is None else argv
    own = repo is None
    if own:
        from marketmirror.core.config import database_url
        from marketmirror.database.repository import Repository
        repo = Repository.connect(database_url())
    try:
        repo.initialize()
        p = plan(repo)
        describe(p, show)
        if '--preview' in argv:
            show('Preview only: nothing was changed.')
            return 0
        if '--yes' not in argv and ask(f'Type {CONFIRM_WORD} to empty the data listed above: ').strip() != CONFIRM_WORD:
            show('Stopped: nothing was changed.')
            return 1
        dump = verified_backup(make_backup)
        show(f'Backup: {dump.name} checked. To undo, restore it on Admin > Backup and restore.')
        apply(repo, p, show)
    except Exception as exc:
        show(f'Update stopped: {exc}')
        return 1
    finally:
        if own:
            repo.engine.dispose()
    remove_self(this_file, show)
    show('Update finished. Restart Market Mirror: sudo systemctl restart marketmirror')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
