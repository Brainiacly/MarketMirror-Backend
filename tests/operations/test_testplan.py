# /tests/operations/test_testplan.py
from types import SimpleNamespace as S
from unittest.mock import Mock
import pytest
from scripts.testplan import flag, plan, advance, selected, append_history, audit_requirements, verify_selected_js
from scripts.pytest_policy import EXPECTED_DESELECTED, pytest_collection_modifyitems, pytest_sessionfinish

@pytest.mark.parametrize('value,expected', [('true',True),('false',False),('1',True),('0',False),('invalid',None)])
def test_flag(monkeypatch,value,expected):
    monkeypatch.setenv('MM_TEST_FLAG',value)
    if expected is None:
        with pytest.raises(ValueError):flag('MM_TEST_FLAG')
    else:assert flag('MM_TEST_FLAG') is expected
    assert flag('MM_TEST_FLAG_UNSET',False) is False


def test_rotation(tmp_path,monkeypatch):
    monkeypatch.setenv('MM_TEST_MODE','full');assert plan(tmp_path)==0
    advance(tmp_path,0);assert not (tmp_path/'next-test-set.txt').exists()
    monkeypatch.setenv('MM_TEST_MODE','rotating')
    groups=[]
    for _ in range(10):
        group=plan(tmp_path);groups.append(group);advance(tmp_path,group)
    assert sorted(groups)==list(range(1,11))
    assert 1<=plan(tmp_path)<=10
    (tmp_path/'test-rotation.json').write_text('[11]')
    with pytest.raises(ValueError):plan(tmp_path)
    monkeypatch.setenv('MM_TEST_MODE','invalid')
    with pytest.raises(ValueError):plan(tmp_path)


def test_critical_selection(monkeypatch):
    monkeypatch.delenv("MM_NONCRITICAL_ONLY",raising=False)
    critical='tests/database/test_mysql_live.py::test_mysql_transaction_and_crud'
    regular='tests/test_model.py::test_model'
    assert all(selected(critical,i,set()) for i in range(1,11))
    assert all(selected('tests/operations/test_worker.py::test_tick_updates_then_trains_only_on_changed_data',i,set()) for i in range(1,11))
    assert selected(regular,0,set())
    assert sum(selected(regular,i,set()) for i in range(1,11))==1
    assert not selected(critical,0,{critical})


def test_collection_selection(monkeypatch):
    critical='tests/database/test_mysql_live.py::test_mysql_transaction_and_crud'
    other='tests/test_model.py::test_model'
    def item(name):
        return S(nodeid=name,get_closest_marker=lambda _:None)
    monkeypatch.setenv('MM_ACTIVE_TEST_SET','0');monkeypatch.setenv('MM_DISABLED_TESTS',other)
    config=Mock();config.stash=pytest.Stash();items=[item(critical),item(other)];pytest_collection_modifyitems(items,config)
    assert [i.nodeid for i in items]==[critical];config.hook.pytest_deselected.assert_called_once()
    terminal=Mock();terminal.stats={'deselected':[1]};session=Mock();session.testscollected=1
    session.config=config;session.config.pluginmanager.get_plugin.return_value=terminal;session.exitstatus=pytest.ExitCode.OK
    monkeypatch.setenv('MM_STRICT_TESTS','1');pytest_sessionfinish(session,0);assert session.exitstatus==pytest.ExitCode.OK
    monkeypatch.setenv('MM_DISABLED_TESTS','unknown')
    with pytest.raises(pytest.UsageError):pytest_collection_modifyitems(items,config)


def test_history(tmp_path):
    path=tmp_path/'history.log';append_history(path,'first');append_history(path,'second')
    assert 'first' in path.read_text() and 'second' in path.read_text()
    matrix=tmp_path/'matrix.md';matrix.write_text('no requirements')
    with pytest.raises(RuntimeError):audit_requirements(matrix,path)
    matrix.write_text('| FR-01 | requirement | Verified | evidence |\n| NFR-01 | requirement | Open | more evidence |')
    audit_requirements(matrix,path);text=path.read_text();assert 'Total: 2 | Verified: 1' in text and 'more evidence' in text


@pytest.mark.parametrize('disabled,output,ok',[
 ('one','ok 1 - one # SKIP disabled by MM_DISABLED_JS_TESTS\n# pass 1\n# skipped 1\n# fail 0\n# todo 0\n# cancelled 0',True),
 ('',' # none\n# pass 1\n# skipped 0\n# fail 0\n# todo 0\n# cancelled 0',True),
 ('unknown','# pass 1\n# skipped 0\n# fail 0\n# todo 0\n# cancelled 0',False),
 ('one','ok 1 - one # SKIP disabled by MM_DISABLED_JS_TESTS\n# pass 1\n# skipped 2\n# fail 0\n# todo 0\n# cancelled 0',False),
 ('','# pass 1\n# skipped 0\n# fail 1\n# todo 0\n# cancelled 0',False),
 ('','# pass 0\n# skipped 0\n# fail 0\n# todo 0\n# cancelled 0',False),
])
def test_js_selection(disabled,output,ok):
    if ok:verify_selected_js(output,disabled)
    else:
        with pytest.raises(RuntimeError):verify_selected_js(output,disabled)


def test_selection_evidence_isolated_between_configurations(monkeypatch):
    outer=Mock();outer.stash=pytest.Stash();outer.stash[EXPECTED_DESELECTED]=190
    inner=Mock();inner.stash=pytest.Stash()
    critical='tests/database/test_mysql_live.py::test_mysql_transaction_and_crud'
    other='tests/test_model.py::test_model'
    monkeypatch.setenv('MM_ACTIVE_TEST_SET','0')
    monkeypatch.setenv('MM_DISABLED_TESTS',other)
    items=[S(nodeid=name,get_closest_marker=lambda _:None) for name in (critical,other)]
    pytest_collection_modifyitems(items,inner)
    assert inner.stash[EXPECTED_DESELECTED]==1
    assert outer.stash[EXPECTED_DESELECTED]==190
    monkeypatch.setenv('MM_STRICT_TESTS','1')
    terminal=Mock();terminal.stats={'deselected':[None]*190}
    session=Mock();session.config=outer;session.testscollected=41
    outer.pluginmanager.get_plugin.return_value=terminal
    session.exitstatus=pytest.ExitCode.OK
    pytest_sessionfinish(session,0)
    assert session.exitstatus==pytest.ExitCode.OK
    terminal.stats['deselected'].pop()
    pytest_sessionfinish(session,0)
    assert session.exitstatus==pytest.ExitCode.TESTS_FAILED
    assert 'expected deselected=190; actual=189' in terminal.write_line.call_args.args[0]




def test_one_chosen_group_critical_mode_and_rotation_edges(tmp_path, monkeypatch):
    monkeypatch.setenv('MM_TEST_MODE', 'critical'); assert plan(tmp_path) == -1
    monkeypatch.setenv('MM_TEST_MODE', 'group'); monkeypatch.setenv('MM_TEST_GROUP', '4'); assert plan(tmp_path) == 4
    monkeypatch.setenv('MM_TEST_GROUP', '11')
    with pytest.raises(ValueError, match='1–10'):
        plan(tmp_path)
    monkeypatch.setenv('MM_TEST_MODE', 'rotating')
    (tmp_path / 'test-rotation.json').write_text('[]')
    assert 1 <= plan(tmp_path) <= 10  # a finished round starts again
    advance(tmp_path, 3)
    assert 3 not in __import__('json').loads((tmp_path / 'test-rotation.json').read_text())
    with pytest.raises(ValueError, match='already completed'):
        advance(tmp_path, 3)


def test_page_tests_are_critical_except_browser_runs_and_noncritical_only_skips_critical(monkeypatch):
    from scripts.testplan import critical_test
    assert critical_test('tests/web/test_public_deployment.py::test_x') and not critical_test('tests/test_page_x.py::test_browser_y[chromium]')
    critical = 'tests/database/test_mysql_live.py::test_mysql_transaction_and_crud'
    assert selected(critical, -1, set()) and not selected('tests/test_model.py::test_model', -1, set())
    monkeypatch.setenv('MM_NONCRITICAL_ONLY', '1')
    assert not selected(critical, 3, set())


def test_critical_runs_ignore_disabled_tests_and_frontend_cases_need_a_checkout(monkeypatch, tmp_path):
    def item(name, fixtures=()):
        return S(nodeid=name, get_closest_marker=lambda _: None, fixturenames=fixtures)
    config = Mock(); config.stash = pytest.Stash()
    monkeypatch.setenv('MM_ACTIVE_TEST_SET', '-1'); monkeypatch.setenv('MM_DISABLED_TESTS', 'tests/database/test_mysql_live.py::test_mysql_transaction_and_crud')
    monkeypatch.delenv('MM_FRONTEND_ROOT', raising=False)
    items = [item('tests/database/test_mysql_live.py::test_mysql_transaction_and_crud'), item('tests/web/test_public_deployment.py::test_page', ('exported',))]
    pytest_collection_modifyitems(items, config)
    assert [i.nodeid for i in items] == ['tests/database/test_mysql_live.py::test_mysql_transaction_and_crud']
    monkeypatch.setenv('MM_FRONTEND_ROOT', str(tmp_path))
    with pytest.raises(pytest.UsageError, match='not a public frontend checkout'):
        pytest_collection_modifyitems([item('tests/a.py::t')], config)
    (tmp_path / 'index.html').write_text('')
    monkeypatch.setenv('MM_ACTIVE_TEST_SET', '0'); monkeypatch.setenv('MM_DISABLED_TESTS', '')
    kept = [item('tests/web/test_public_deployment.py::test_page', ('exported',))]
    pytest_collection_modifyitems(kept, config)
    assert len(kept) == 1


def test_the_sql_files_are_written_from_the_code(tmp_path, monkeypatch, capsys):
    import runpy
    from pathlib import Path
    from scripts import generate_sql
    (tmp_path / 'db').mkdir()
    monkeypatch.setattr(generate_sql, 'ROOT', tmp_path)
    generate_sql.main()
    assert sorted(p.name for p in (tmp_path / 'db').iterdir()) == ['01_database_and_tables.sql', '02_views_procedures.sql', '03_seed.sql']
    assert (tmp_path / 'db' / '03_seed.sql').read_text().startswith('-- /db/03_seed.sql') and 'regenerated' in capsys.readouterr().out
    written = {}
    monkeypatch.setattr(Path, 'write_text', lambda self, text, **k: written.__setitem__(self.name, text))
    runpy.run_path(str(Path(generate_sql.__file__)), run_name='__main__')
    assert set(written) == {'01_database_and_tables.sql', '02_views_procedures.sql', '03_seed.sql'}
