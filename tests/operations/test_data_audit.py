# /tests/operations/test_data_audit.py
# The server data audit: finds text where numbers belong, wrong units, jumps, gaps, downloads that do not match, and frozen training data that is not verified.
import json
from scripts import data_audit as audit


def rows(key, pairs, region='San Diego, CA'):
    return [{'source': key, 'region': region, 'month': m, 'value': v} for m, v in pairs]


def run(fn, *args):
    audit.counts.clear()
    out = []
    old = audit.say
    audit.say = lambda level, text: (audit.counts.__setitem__(level, audit.counts[level] + 1), out.append((level, text)))
    try:
        result = fn(*args)
    finally:
        audit.say = old
    return result, out


def test_clean_series_passes():
    stored, out = run(audit.check_values, 'home', rows('home', [('2020-01', 700000.), ('2020-02', 702000.), ('2020-03', 705000.)]))
    assert [l for l, _ in out] == ['OK'] and stored[('San Diego, CA', '2020-02')] == 702000.


def test_text_bad_months_duplicates_and_wrong_units_fail():
    _, out = run(audit.check_values, 'rent', rows('rent', [('2020-01', '2,500'), ('2020-13', 2500.), ('2020-02', 2500.), ('2020-02', 2501.), ('2020-03', 250000.)]))
    text = ' '.join(t for _, t in out)
    assert 'not numbers' in text and 'YYYY-MM' in text and 'stored twice' in text and 'outside 200 to 20000' in text
    assert all(l in ('FAIL', 'WARN') for l, _ in out)


def test_stock_returns_in_percent_are_caught():
    _, out = run(audit.check_values, 'stock', rows('stock', [('2020-01', .8), ('2020-02', 1.2)], 'US'))
    assert any('percent instead of a fraction' in t for _, t in out) or any('outside' in t for _, t in out)


def test_jumps_and_gaps_are_warned():
    _, out = run(audit.check_values, 'home', rows('home', [('2020-01', 700000.), ('2020-02', 900000.), ('2020-06', 905000.)]))
    text = ' '.join(t for l, t in out if l == 'WARN')
    assert '1 gaps, 3 missing months' in text and 'changes over 8%' in text


def test_saved_download_is_reread_and_compared(tmp_path):
    raw = tmp_path / 'runtime' / 'raw'
    raw.mkdir(parents=True)
    (raw / 'abc.bin').write_bytes(b'x')

    class Adapter:
        def parse(self, data):
            return rows('rent', [('2020-01', 2500.), ('2020-02', 2600.), ('2020-03', 2700.)])
    _, out = run(audit.check_download, 'rent', Adapter(), 'abc', {('San Diego, CA', '2020-01'): 2500., ('San Diego, CA', '2020-02'): 2650.}, tmp_path)
    text = ' '.join(t for _, t in out)
    assert 'differ from the saved download' in text and 'file 2,600, stored 2,650' in text and 'not stored; first 2020-03' in text
    _, out = run(audit.check_download, 'rent', Adapter(), 'missing', {}, tmp_path)
    assert out[0][0] == 'WARN' and 'not on disk' in out[0][1]


def test_frozen_training_data_must_be_verified_and_in_time_order(tmp_path):
    months = [f'2020-{m:02}' for m in range(1, 7)]
    frozen = {'months': months, 'series': {'home': {m: 700000. + i for i, m in enumerate(months)}, 'rent': {'2020-01': 'oops'}},
              'features': ['home', 'rent'], 'split': [3, 5]}
    (tmp_path / 'f.json').write_text(json.dumps(frozen))
    verified = {'home': {('San Diego, CA', m): 700000. + i for i, m in enumerate(months)}, 'rent': {}}
    model = {'id': 'a' * 32, 'state': 'candidate', 'metadata_json': {'training_data_path': 'f.json', 'evaluation_policy': {'test_months': months[5:]}}}
    _, out = run(audit.check_model, model, verified, tmp_path)
    text = ' '.join(t for _, t in out)
    assert 'not finite numbers' in text and 'have no verified value' in text and 'tested on 2020-06 to 2020-06' in text
    verified['home'][('San Diego, CA', '2020-02')] = 1.
    _, out = run(audit.check_model, model, verified, tmp_path)
    assert any('differ from today' in t for _, t in out)


def test_real_history_is_not_flagged():
    calm = [(f'1931-{m:02}', .005) for m in range(1, 13)] + [(f'1932-{m:02}', .005) for m in range(1, 8)]
    _, out = run(audit.check_values, 'stock', rows('stock', calm + [('1932-08', .513085)], 'US'))
    assert [l for l, _ in out] == ['OK'], 'August 1932 really rose about 51%'
    _, out = run(audit.check_values, 'fhfa', rows('fhfa', [('2020-01', 300.), ('2020-04', 305.), ('2020-07', 310.)]))
    assert [l for l, _ in out] == ['OK'], 'FHFA San Diego is quarterly'
    _, out = run(audit.check_values, 'cpi', rows('cpi', [('2025-09', 324.), ('2025-11', 325.)], 'US'))
    assert [l for l, _ in out] == ['OK'], 'no October 2025 figures were published'
    _, out = run(audit.check_values, 'cpi', rows('cpi', [('2024-09', 314.), ('2024-11', 315.)], 'US'))
    assert any('gaps' in t for _, t in out), 'other missing months are still reported'


def test_world_war_one_inflation_is_not_flagged_but_later_jumps_are():
    _, out = run(audit.check_values, 'cpi', rows('cpi', [('1917-03', 12.), ('1917-04', 12.6)], 'US'))
    assert [l for l, _ in out] == ['OK']
    _, out = run(audit.check_values, 'cpi', rows('cpi', [('1990-03', 100.), ('1990-04', 110.)], 'US'))
    assert any('changes over 5%' in t for _, t in out)


def test_the_end_of_wartime_price_controls_is_not_flagged():
    _, out = run(audit.check_values, 'cpi', rows('cpi', [('1946-06', 18.7), ('1946-07', 19.8)], 'US'))
    assert [l for l, _ in out] == ['OK']


def test_say_counts_and_prints(capsys):
    audit.counts.clear()
    audit.say('OK', 'fine')
    assert audit.counts['OK'] == 1 and capsys.readouterr().out == 'OK   fine\n'


def test_regions_are_checked_apart_and_a_clean_download_matches(tmp_path):
    stored, out = run(audit.check_values, 'rent', rows('rent', [('2020-01', 2500.)]) + rows('rent', [('2020-02', 2510.)], 'US'))
    assert [l for l, _ in out] == ['OK'] and len(stored) == 2
    raw = tmp_path / 'runtime' / 'raw'; raw.mkdir(parents=True); (raw / 'ok.bin').write_bytes(b'x'); (raw / 'bad.bin').write_bytes(b'x')

    class Clean:
        def parse(self, data):
            return rows('rent', [('2020-01', 2500.)]) + rows('home', [('2020-01', 1.)])

    class Broken:
        def parse(self, data):
            raise ValueError('columns changed')
    _, out = run(audit.check_download, 'rent', Clean(), 'ok', {('San Diego, CA', '2020-01'): 2500.}, tmp_path)
    assert out == [('OK', 'rent: all 1 values in the saved download match the database')]
    _, out = run(audit.check_download, 'rent', Broken(), 'bad', {}, tmp_path)
    assert out[0][0] == 'FAIL' and 'no longer parses: ValueError: columns changed' in out[0][1]


def model(tmp_path, frozen, meta=None, name=None):
    path = tmp_path / 'runtime' / 'models' / 'm' / 'training-data.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    if frozen is not None:
        path.write_text(json.dumps(frozen))
    meta = dict(meta or {}, training_data_path='runtime/models/m/training-data.json')
    if name:
        meta['display_name'] = name
    return {'id': 'a' * 32, 'state': 'candidate', 'metadata_json': meta}


MONTHS = ['2020-01', '2020-02', '2020-03', '2020-04']
VERIFIED = {'home': {('San Diego, CA', m): 1.0 for m in MONTHS}, 'stock': {('US', m): .01 for m in MONTHS}}


def test_frozen_training_files_are_checked(tmp_path):
    _, out = run(audit.check_model, {'id': 'b' * 32, 'state': 'approved', 'metadata_json': {}}, VERIFIED, tmp_path)
    assert out == [('WARN', 'model bbbbbbbb (approved): no frozen training file on disk')]
    _, out = run(audit.check_model, model(tmp_path, {'months': [], 'split': None}), VERIFIED, tmp_path)
    assert out[0][0] == 'FAIL' and 'no months or no split' in out[0][1]
    good = {'months': MONTHS, 'split': [2, 3], 'features': ['home', 'stock'], 'series': {'home': {m: 1.0 for m in MONTHS}, 'stock': {m: .01 for m in MONTHS}}}
    _, out = run(audit.check_model, model(tmp_path, good, {'evaluation_policy': {'test_months': ['2020-04']}}, 'Spring'), VERIFIED, tmp_path)
    assert [l for l, _ in out] == ['OK', 'OK'] and 'model Spring (candidate): learns from 2020-01 to 2020-02' in out[0][1]
    _, out = run(audit.check_model, model(tmp_path, good, {'evaluation_policy': {'test_months': ['2020-03']}}), VERIFIED, tmp_path)
    assert 'recorded test months do not match' in out[0][1]
    bad = dict(good, split=[3, 2], series={'home': {'2020-01': 'x', '2020-02': 2.0, '2019-12': 1.0}})
    _, out = run(audit.check_model, model(tmp_path, bad), VERIFIED, tmp_path)
    text = ' '.join(t for _, t in out)
    assert 'not finite numbers' in text and 'no verified value' in text and 'differ from today' in text and 'not in time order' in text
    assert not any(l == 'OK' for l, _ in out)


def test_the_whole_audit_reads_the_database_and_returns_a_failure_code(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from marketmirror.database.repository import Repository
    from marketmirror.core import config
    from marketmirror.data import providers, indicators
    repo = Repository(create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)); repo.initialize()
    values = rows('home', [('2020-01', 700000.), ('2020-02', 702000.)])
    monkeypatch.setattr(Repository, 'connect', staticmethod(lambda url: repo))
    monkeypatch.setattr(config, 'database_url', lambda test=False: 'sqlite://')
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    monkeypatch.setattr(repo, 'rows', lambda q: values if 'observation' in str(q).lower() else [{'key': 'home', 'sha256': None}])
    monkeypatch.setattr(repo, 'models', lambda: [{'id': 'c' * 32, 'state': 'candidate', 'metadata_json': {}}])
    monkeypatch.setattr(repo.engine, 'dispose', lambda: None)

    class Adapter:
        def __init__(self, key): self.key = key
    monkeypatch.setattr(providers, 'adapters', lambda: [Adapter('home'), Adapter('rent')])
    monkeypatch.setattr(indicators, 'adapters', lambda: [])
    audit.counts.clear()
    assert audit.main() == 0
    values.append({'source': 'home', 'region': 'San Diego, CA', 'month': '2020-13', 'value': 1.})
    audit.counts.clear()
    assert audit.main() == 1


def test_running_it_as_a_script(monkeypatch):
    import runpy
    from pathlib import Path
    from marketmirror.database.repository import Repository
    from marketmirror.core import config
    monkeypatch.setattr(config, 'database_url', lambda test=False: 'mysql+pymysql://u@db/mm')
    monkeypatch.setattr(Repository, 'connect', staticmethod(lambda url: (_ for _ in ()).throw(ConnectionRefusedError('no database'))))
    import pytest
    with pytest.raises(ConnectionRefusedError):
        runpy.run_path(str(Path(audit.__file__)), run_name='__main__')


def test_quarterly_months_filled_in_and_stored_as_real_data_fail():
    _, out = run(audit.check_values, 'fhfa', rows('fhfa', [('2020-01', 300.), ('2020-02', 300.), ('2020-03', 300.), ('2020-04', 305.)]))
    assert any(l == 'FAIL' and '2 months between quarters are stored as real data' in t and 'first 2020-02' in t for l, t in out)
    _, out = run(audit.check_values, 'fhfa', rows('fhfa', [('2020-01', 300.), ('2020-04', 305.)]))
    assert not any(l == 'FAIL' for l, _ in out)
