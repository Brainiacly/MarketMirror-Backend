# /tests/forecasting/test_scan_winners.py
"""Best settings scan winners: exact checkpoint kept, the same official tests, saved as a candidate only at 5 of 5, one alert, never approved.
Data comes first: a due download runs before training or a scan, held revisions make it wait, and new verified data restarts the scan."""
import json
import math
from dataclasses import asdict
from datetime import datetime, timezone
import pytest
import torch
from sqlalchemy import create_engine, select
from marketmirror.database.repository import Repository
from marketmirror.database.design import alerts as notifications
from marketmirror.forecasting import settings_sweep as sweep, scan_winners, five_series
from marketmirror.forecasting.training_settings import TrainingSettings
from marketmirror.operations import pipeline, automation

CITY = 'San Diego, CA'


def months(first=1995, last=2025):
    return [f'{y:04d}-{m:02d}' for y in range(first, last + 1) for m in range(1, 13)]


def market_repo():
    """Thirty-one years of smooth synthetic market data with one housing downturn, enough for the official tests to run."""
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    stamp = datetime(2026, 12, 1, tzinfo=timezone.utc)
    values = {}
    for i, m in enumerate(months()):
        dip = 0.82 if 150 <= i < 175 else 1.0
        values.setdefault('home', []).append((m, 200000 * (1.003 ** i) * dip + 900 * math.sin(i / 5)))
        values.setdefault('home_lower', []).append((m, 150000 * (1.0031 ** i) * dip + 700 * math.sin(i / 6)))
        values.setdefault('home_upper', []).append((m, 320000 * (1.0029 ** i) * dip + 1200 * math.sin(i / 4)))
        values.setdefault('rent', []).append((m, 1200 * (1.0025 ** i) + 8 * math.sin(i / 7)))
        values.setdefault('stock', []).append((m, 0.006 + 0.01 * math.sin(i / 3)))
        values.setdefault('cpi', []).append((m, 150 * (1.002 ** i)))
        values.setdefault('rate30', []).append((m, 6.0 + math.sin(i / 20)))
    for key, rows in values.items():
        region = CITY if key in ('home', 'home_lower', 'home_upper', 'rent') else 'US'
        repo.replace({'key': key, 'url': f'https://example.test/{key}.csv', 'retrieved_at': stamp, 'sha256': key * 4},
                     [{'source': key, 'region': region, 'month': m, 'value': float(v)} for m, v in rows])
    return repo


def small_plan():
    base = asdict(TrainingSettings(hidden=8, layers=1, lookback=12, min_epochs=12, patience=3))
    return sweep.Plan(['bias'], base, (), 12)


def test_a_kept_checkpoint_is_tested_officially_and_saved_byte_for_byte(tmp_path, monkeypatch):
    monkeypatch.setattr(five_series, 'ROOT', tmp_path)
    monkeypatch.setattr(scan_winners, 'MIN_EPOCHS', 10)
    repo = market_repo()
    _, rows = repo.snapshot()
    keep = {}
    result = sweep.run_trial(rows, small_plan(), 0, 1234, keep=keep)
    assert result['epochs_completed'] == 12 and keep['epochs_completed'] == 12 and keep['seed'] == 1234
    from marketmirror.forecasting import test_settings
    comparison = scan_winners.compare(repo, rows, keep, test_settings.load(repo))
    assert comparison['passed'] and comparison['live'] is None and 'nothing to beat' in comparison['live_note'], comparison['reasons']
    assert set(comparison['trial']['series']) == set(five_series.TARGETS) and comparison['trial']['validation_loss'] > 0
    place = tmp_path / 'runtime' / 'sweep'
    home, details = scan_winners.preserve(place, 'a' * 64, 0, keep, result, comparison, {'started_at': 'now'})
    saved = torch.load(home / 'weights.pt', weights_only=True)
    assert all(torch.equal(saved[k], v) for k, v in keep['net'].state_dict().items())
    assert details['preprocessing']['lookback'] == 12 and details['seed'] == 1234 and (home / 'TrainingEpochs.csv').is_file()
    version = scan_winners.new_id()
    checks = scan_winners.official_test(repo, home, version, lambda _: None)
    assert checks['reproduced'] and set(checks['methods']) == set(five_series.TARGETS) and checks['lstm_qualified'] == five_series.lstm_count(checks['methods'])
    assert (home / 'TestingSummary.txt').is_file()
    scan_winners.promote(repo, home, version, checks, details, 'Scan, trial 1')
    record = next(m for m in repo.models() if m['id'] == version)
    assert record['state'] == 'candidate' and record['metadata_json']['admin_tested'] is True
    copied = five_series.model_path(tmp_path, record['artifact']) if hasattr(five_series, 'model_path') else None
    assert copied is not None and copied.read_bytes() == (home / 'weights.pt').read_bytes()
    meta = record['metadata_json']
    assert meta['artifact_sha256'] == details['artifact_sha256'] and meta['seed'] == 1234 and meta['scan_origin']['trial'] == 1
    assert meta['display_name'] == 'Scan, trial 1' and 'administrator approval required' in meta['reason']
    assert all(m['state'] != 'approved' for m in repo.models())
    tested_again = five_series.test_candidate(repo, record, lambda _: None)
    assert tested_again['artifact_reproduced'] is True
    from marketmirror.admin.pages.models import scan_origin_html
    card = scan_origin_html(meta['scan_origin'], meta)
    assert 'This candidate' in card and 'No model in use' in card and '1234' in card and 'Validation loss (shared scale)' in card


def test_the_gates_need_more_than_1000_epochs_and_a_win_over_the_model_in_use(tmp_path, monkeypatch):
    monkeypatch.setattr(five_series, 'ROOT', tmp_path)
    repo = market_repo()
    _, rows = repo.snapshot()
    keep = {}
    sweep.run_trial(rows, small_plan(), 0, 99, keep=keep)
    from marketmirror.forecasting import test_settings
    comparison = scan_winners.compare(repo, rows, keep, test_settings.load(repo))
    assert not comparison['passed'] and any('more than 1,000 are required' in r for r in comparison['reasons'])
    monkeypatch.setattr(scan_winners, 'MIN_EPOCHS', 10)
    live = {'id': 'b' * 32}
    monkeypatch.setattr(scan_winners, 'live_model', lambda repo: live)
    monkeypatch.setattr(scan_winners, 'frozen_model', lambda record: {'net': keep['net'], 'settings': keep['settings'], 'features': list(keep['features']), 'mean': keep['mean'], 'sd': keep['sd']})
    same = scan_winners.compare(repo, rows, keep, test_settings.load(repo))
    assert not same['passed'] and any('validation loss' in r and 'not lower' in r for r in same['reasons'])
    assert sum('validation error' in r for r in same['reasons']) == 5


def winners_place(tmp_path, snapshot='s' * 64):
    place = tmp_path / 'runtime' / 'sweep'
    home = place / 'checkpoints' / snapshot[:12] / 'trial-0000001'
    home.mkdir(parents=True)
    (home / 'trial.json').write_text(json.dumps({'trial': 1, 'snapshot': snapshot, 'comparison': {'live': {'id': 'c' * 32}}}))
    scan_winners.write(place, [{'id': 'trial-0000001', 'trial': 1, 'snapshot': snapshot, 'folder': str(home), 'status': 'saved', 'notified': False, 'comparison': {}}])
    return place, {'snapshot': snapshot, 'plan': small_plan().as_dict(), 'status': 'running'}


def qualified_checks(count):
    return {'qualified': count == 5, 'lstm_qualified': count, 'reproduced': True, 'inputs': {'passed': True}, 'compatible': True, 'test_settings': {},
            'methods': {k: {'method': 'lstm' if i < count else 'statistical'} for i, k in enumerate(five_series.TARGETS)}}


def test_a_5_of_5_winner_becomes_one_candidate_with_one_alert_and_a_lesser_one_stays_history(tmp_path, monkeypatch):
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    place, current = winners_place(tmp_path)
    monkeypatch.setattr(sweep, 'snapshot_of', lambda repo, plan: current['snapshot'])
    monkeypatch.setattr(pipeline, 'held_message', lambda repo: None)
    promoted = []
    monkeypatch.setattr(scan_winners, 'official_test', lambda repo, home, version, progress, stop=None: qualified_checks(5))
    monkeypatch.setattr(scan_winners, 'promote', lambda repo, home, version, checks, details, label: promoted.append(version))
    sweep.test_winners(repo, place, current, lambda _: None, lambda: False)
    sweep.test_winners(repo, place, current, lambda _: None, lambda: False)
    row = scan_winners.read(place)[0]
    assert row['status'] == 'candidate' and row['notified'] and promoted == [row['version']]
    alerts = repo.rows(select(notifications))
    assert len(alerts) == 1 and alerts[0]['category'] == 'candidate' and 'not live until an administrator approves it' in alerts[0]['message']
    place2, current2 = winners_place(tmp_path / 'two')
    monkeypatch.setattr(sweep, 'snapshot_of', lambda repo, plan: current2['snapshot'])
    monkeypatch.setattr(scan_winners, 'official_test', lambda repo, home, version, progress, stop=None: qualified_checks(4))
    sweep.test_winners(repo, place2, current2, lambda _: None, lambda: False)
    row = scan_winners.read(place2)[0]
    assert row['status'] == 'not_qualified' and '4 of 5' in row['note'] and len(promoted) == 1 and len(repo.rows(select(notifications))) == 1


def test_a_winner_waits_for_held_revisions_and_is_never_tested_on_changed_data(tmp_path, monkeypatch):
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    place, current = winners_place(tmp_path)
    tested = []
    monkeypatch.setattr(scan_winners, 'official_test', lambda *a, **k: tested.append(1) or qualified_checks(5))
    monkeypatch.setattr(pipeline, 'held_message', lambda repo: '1 data revision is held for review.')
    sweep.test_winners(repo, place, current, lambda _: None, lambda: False)
    assert scan_winners.read(place)[0]['status'] == 'waiting' and tested == []
    monkeypatch.setattr(pipeline, 'held_message', lambda repo: None)
    monkeypatch.setattr(sweep, 'snapshot_of', lambda repo, plan: 'n' * 64)
    sweep.test_winners(repo, place, current, lambda _: None, lambda: False)
    assert tested == []
    state = {'total': 4, 'snapshot': current['snapshot'], 'restarts': 0}
    (place / sweep.RESULTS).write_text('{"index": 0}\n')
    sweep.new_data(place, state, 'n' * 64)
    history = next((place / 'history').iterdir())
    assert scan_winners.read(history)[0]['status'] == 'stale' and not (place / scan_winners.WINNERS).exists()
    assert state['order'] == 'random' and state['random_until'] == sweep.RANDOM_AFTER_NEW_DATA and state['snapshot'] == 'n' * 64 and state['restarts'] == 1


def test_new_verified_data_restarts_the_scan_random_first_then_plan_order_without_repeats(tmp_path, monkeypatch):
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    monkeypatch.setattr(sweep, 'data_gate', lambda repo, progress, stop_requested=None: None)
    monkeypatch.setattr(sweep, 'check_finalists', lambda *a, **k: [])
    monkeypatch.setattr(sweep, 'RANDOM_AFTER_NEW_DATA', 3)
    data = {'snap': 'old' * 20}
    monkeypatch.setattr(sweep, 'snapshot_of', lambda repo, plan: data['snap'])
    seen = []

    def trial(rows, plan, index, seed, stop_requested=None):
        seen.append(index)
        if len(seen) == 2:
            data['snap'] = 'new' * 20
        return {'index': index, 'changes': {}, 'inputs': [], 'settings': {}, 'score': 1.0 + len(seen) / 100, 'seconds': 1.0, 'epochs': plan.epochs}
    monkeypatch.setattr(sweep, 'run_trial', trial)
    plan = sweep.start(repo, ['hidden', 'layers'], 20, root=tmp_path, launch=False)
    sweep.run(root=tmp_path, repo=repo, progress=lambda _: None)
    final = sweep.state(tmp_path)
    finished = [r['index'] for r in sweep.results(tmp_path)]
    assert final['status'] == 'finished' and final['restarts'] == 1 and final['snapshot'] == 'new' * 20 and final['order'] == 'plan'
    assert sorted(finished) == list(range(plan.total)) and all(r['snapshot'] == 'new' * 20 for r in sweep.results(tmp_path))
    history = next((tmp_path / 'runtime' / 'sweep' / 'history').iterdir())
    assert [json.loads(line)['index'] for line in (history / sweep.RESULTS).read_text().splitlines()] == [0]
    assert final.get('switched_to_plan_at') and len(seen) == plan.total + 2


def test_held_revisions_make_the_scan_wait(tmp_path, monkeypatch):
    repo = Repository(create_engine('sqlite://'))
    repo.initialize()
    monkeypatch.setattr(sweep, 'WAIT_SECONDS', 0)
    monkeypatch.setattr(sweep, 'check_finalists', lambda *a, **k: [])
    monkeypatch.setattr(sweep, 'snapshot_of', lambda repo, plan: 'x' * 64)
    gates = iter(['2 data revisions are held for review.', '2 data revisions are held for review.'])
    seen_waiting = []
    monkeypatch.setattr(sweep, 'data_gate', lambda repo, progress, stop_requested=None: next(gates, None))
    monkeypatch.setattr(sweep, 'run_trial', lambda rows, plan, index, seed, stop_requested=None: seen_waiting.append(sweep.state(tmp_path).get('waiting')) or
                        {'index': index, 'changes': {}, 'inputs': [], 'settings': {}, 'score': 1.0, 'seconds': 1.0, 'epochs': plan.epochs})
    sweep.start(repo, ['bias'], 20, root=tmp_path, launch=False)
    sweep.run(root=tmp_path, repo=repo, progress=lambda _: None)
    assert sweep.state(tmp_path)['status'] == 'finished' and seen_waiting and all(w is None for w in seen_waiting)


def test_a_due_or_missed_download_runs_first_and_a_good_one_is_reused_until_the_next_is_due(monkeypatch):
    repo = market_repo()
    settings = automation.policy(repo)
    now = datetime(2026, 12, 22, 20, 0, tzinfo=timezone.utc)
    # The schedule is midnight in San Diego on the 20th: 08:00 UTC in winter.
    assert pipeline.last_slot(settings, now) == datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)
    assert pipeline.last_slot(settings, datetime(2026, 1, 5, tzinfo=timezone.utc)) == datetime(2025, 12, 20, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(automation, 'utcnow', lambda: now)
    assert pipeline.download_due(repo)
    automation.save(repo, 'state', {'checked_at': datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc).isoformat()})
    assert not pipeline.download_due(repo)
    automation.save(repo, 'state', {'checked_at': datetime(2026, 11, 21, tzinfo=timezone.utc).isoformat()})
    assert pipeline.download_due(repo)
    from filelock import Timeout
    calls = []

    def busy_then_done(repo, progress, stop_requested=None):
        calls.append(1)
        if len(calls) == 1:
            raise Timeout('lock')
    monkeypatch.setattr(pipeline, 'update_data', busy_then_done)
    messages = []
    assert pipeline.ensure_current(repo, messages.append, wait_seconds=0) is True
    assert len(calls) == 2 and any('already running' in m for m in messages) and not pipeline.download_due(repo)
    assert pipeline.ensure_current(repo, messages.append, wait_seconds=0) is False and len(calls) == 2
    automation.save(repo, 'policy', {'download': False})
    automation.save(repo, 'state', {})
    assert not pipeline.download_due(repo)


def test_minimum_cash_is_saved_for_every_year_level_and_loan_and_too_little_cash_runs_nothing():
    """FR-CALC-05 regression from the live check: 2016, 10 years, $500, conventional 30-year ran anyway before Build 9."""
    from marketmirror.data.prepared_market import prepare
    from marketmirror.finance import comparison as service
    from marketmirror.web.api import Scenario
    repo = market_repo()
    prepare(repo, progress=lambda _: None)
    table = service.minimum_cash_lookup(repo)
    row = table['2016']['lower']
    assert set(table['2016']) == {'lower', 'middle', 'upper'} and row['price_type'] == 'Historical'
    assert row['conventional']['down_payment'] == pytest.approx(row['home_price'] * .03, abs=.01)
    assert row['fha']['down_payment'] == pytest.approx(row['home_price'] * .035, abs=.01) and row['va']['down_payment'] == 0
    assert row['conventional']['total_cash'] == pytest.approx(row['conventional']['down_payment'] + row['closing_costs'], abs=.01)
    for tier in ('lower', 'middle', 'upper'):
        with pytest.raises(ValueError, match=r'at least \$[\d,]+ for this home and loan type.*short, so a reliable comparison cannot be completed'):
            service.compare(repo, Scenario(city=CITY, year=2016, cash=500, years=10, loan='conventional', term=30, price_tier=tier))
    enough = row['conventional']['total_cash'] + 1
    assert service.compare(repo, Scenario(city=CITY, year=2016, cash=enough, years=10, loan='conventional', term=30, price_tier='lower'))['final']
    from marketmirror.finance import calc_settings
    values = dict(calc_settings.load(repo), closing=.05)
    calc_settings.save(repo, values)
    assert service.minimum_cash_lookup(repo)['2016']['lower']['closing_costs'] == pytest.approx(row['home_price'] * .05, abs=.01)
