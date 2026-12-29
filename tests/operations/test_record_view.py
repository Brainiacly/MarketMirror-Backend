# /tests/operations/test_record_view.py
"""What the database or a backup holds, in plain words: models on record (deleted ones too), their settings and scores, and a note on each table."""
from marketmirror.operations import record_view as rv
from marketmirror.database import design


def rows():
    ident, gone, new = 'a' * 32, 'b' * 32, 'c' * 32
    return {
        'model_versions': [{'version_id': ident, 'label': 'Model aaaaaaaa', 'kind': 'lstm', 'created_at': '2026-12-01 10:00:00'},
                           {'version_id': gone, 'label': 'Model bbbbbbbb', 'kind': 'lstm', 'created_at': '2026-12-02 10:00:00'},
                           {'version_id': new, 'label': 'Model cccccccc', 'kind': 'lstm', 'created_at': '2026-12-03 10:00:00'},
                           {'version_id': 'base-home', 'label': 'Baseline', 'kind': 'baseline', 'created_at': '2026-11-01 10:00:00'}],
        'lstm_versions': [{'version_id': v, 'hidden': '32', 'layers': '1', 'lookback': '24', 'learning_rate': '0.0001', 'seed': '7', 'epochs_run': '2000',
                           'artifact_path': f'runtime/models/{v}/weights.pt'} for v in (ident, gone, new)],
        'version_decisions': [{'decision_id': '1', 'version_id': ident, 'decision': 'approved'}, {'decision_id': '2', 'version_id': gone, 'decision': 'retired'},
                              {'decision_id': '3', 'version_id': gone, 'decision': 'deleted'}],
        'market_series': [{'series_id': str(i), 'code': c} for i, c in enumerate(['home', 'rent', 'stock', 'home_lower', 'home_upper', 'cpi'], 1)],
        'model_features': [{'version_id': ident, 'series_id': str(i), 'position': str(i)} for i in range(1, 7)],
        'evaluations': [{'evaluation_id': '5', 'candidate_version_id': ident, 'finished_at': '2026-12-01 12:00:00'},
                        {'evaluation_id': '4', 'candidate_version_id': ident, 'finished_at': '2026-11-30 12:00:00'}],
        'evaluation_errors': [{'evaluation_id': '5', 'series_id': '1', 'period_no': '2', 'method_version_id': ident, 'error': '3.5'},
                              {'evaluation_id': '5', 'series_id': '1', 'period_no': '2', 'method_version_id': 'base-home', 'error': '4.0'},
                              {'evaluation_id': '5', 'series_id': '1', 'period_no': '1', 'method_version_id': ident, 'error': '9.9'},
                              {'evaluation_id': '4', 'series_id': '1', 'period_no': '2', 'method_version_id': ident, 'error': '8.8'}],
        'acceptance_checks': [{'evaluation_id': '5', 'check_code': 'error_limit', 'detail': '1 of 5 forecasts qualified for the LSTM.'}],
        'observations': [{'month': '2026-10'}, {'month': '2026-11'}],
        '_counts': {'observations': 2, 'forecasts': 1234},
    }


def test_models_on_record_with_settings_inputs_last_test_and_files(tmp_path):
    ident = 'a' * 32
    (tmp_path / 'runtime' / 'models' / ident).mkdir(parents=True)
    (tmp_path / 'runtime' / 'models' / ident / 'weights.pt').write_bytes(b'x')
    models = rv.models_on_record(rows(), files_root=tmp_path)
    assert [m['name'] for m in models] == ['Model cccccccc', 'Model bbbbbbbb', 'Model aaaaaaaa'], 'newest first; baselines are not models'
    a = models[2]
    assert a['state'] == 'approved' and a['inputs'] == ['cpi'] and a['hidden'] == '32' and a['files_on_server'] and a['result'].startswith('1 of 5')
    assert a['errors'] == {'home': {'lstm': 3.5, 'baseline': 4.0}}, 'the latest test, held-out months only'
    assert models[1]['state'] == 'deleted' and not models[1]['files_on_server'] and models[0]['state'] == 'candidate' and models[0]['tested'] == ''


def test_a_plain_summary_and_a_note_for_every_table():
    s = rv.summary(rows())
    assert s == {'models': 2, 'in_use': 1, 'new': 1, 'used_before': 0, 'rejected': 0, 'deleted': 1, 'tested': 1, 'untested': 1, 'data_through': '2026-11',
                 'observations': 2, 'forecasts': 1234}
    assert rv.words(s) == '2 models (1 in use, 1 tested, 1 not tested); 1 deleted kept on record; verified data to 2026-11; 1,234 forecasts'
    assert set(design.metadata.tables) <= set(rv.TABLE_NOTES), 'every table has a plain note'
    assert rv.note('nothing') == 'Part of the application.'


def test_a_backup_file_is_read_and_its_summary_kept_beside_it(tmp_path):
    dump = tmp_path / '20261229T000000000000.sql'
    dump.write_text("CREATE TABLE `model_versions` (\n  `version_id` varchar(64),\n  `label` varchar(100),\n  `kind` varchar(10),\n  `created_at` datetime\n);\n"
                    "INSERT INTO `model_versions` VALUES ('" + 'a' * 32 + "','Model aaaaaaaa','lstm','2026-12-01 10:00:00');\n"
                    "CREATE TABLE `lstm_versions` (\n  `version_id` varchar(64),\n  `hidden` int,\n  `layers` int,\n  `lookback` int,\n  `learning_rate` double,\n"
                    "  `seed` bigint,\n  `epochs_run` int,\n  `artifact_path` varchar(255)\n);\n"
                    "INSERT INTO `lstm_versions` VALUES ('" + 'a' * 32 + "',32,1,24,0.0001,7,2000,'runtime/models/x/weights.pt');\n"
                    "CREATE TABLE `observations` (\n  `series_id` int,\n  `month` varchar(7)\n);\nINSERT INTO `observations` VALUES (1,'2026-09'),(1,'2026-11');\n"
                    "-- Dump completed on 2026-12-29\n", encoding='utf-8')
    s = rv.backup_summary(dump)
    assert s['models'] == 1 and s['new'] == 1 and s['data_through'] == '2026-11' and s['observations'] == 2
    assert (tmp_path / (dump.name + '.holds.json')).exists() and rv.backup_summary(dump) == s, 'worked out once, then read back'
