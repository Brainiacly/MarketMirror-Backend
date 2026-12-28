# /tests/database/test_mysql_live.py
from auth_fixture import fresh_code
"""Mandatory real-MySQL integration suite for startup; never use production credentials."""
import os
import pytest
from marketmirror.core.config import database_url
from marketmirror.database.repository import Repository,now
from marketmirror.database import design as schema,read
from sqlalchemy.exc import IntegrityError, OperationalError

def reset_test_schema(repo):
    """Remove known legacy tables only from the explicitly configured disposable DB."""
    test_url=database_url(True)
    if repo.engine.url != test_url or not test_url.database.endswith("_test"):
        raise RuntimeError("Refusing to reset a non-test database")
    # Drop every table, including ones from older versions that the code no longer knows (they may hold foreign keys).
    from sqlalchemy import inspect
    with repo.engine.begin() as connection:
        connection.exec_driver_sql("SET FOREIGN_KEY_CHECKS=0")
        for name in inspect(connection).get_table_names():
            connection.exec_driver_sql(f"DROP TABLE `{name}`")
        connection.exec_driver_sql("SET FOREIGN_KEY_CHECKS=1")


@pytest.mark.mysql
def test_mysql_transaction_and_crud():
    if os.getenv('MM_RUN_MYSQL_TESTS')!='1':pytest.skip('Offline diagnostics only; startup requires live MySQL')
    repo=Repository.connect(database_url(True)); assert repo.engine.url.database.endswith('_test')
    # Separate schema only, dedicated test DB must be disposable.
    reset_test_schema(repo);repo.initialize()
    try:
        src=dict(key='home',url='https://example.com',retrieved_at=now(),sha256='a'*64); row=dict(source='home',region='San Diego, CA',month='2020-01',value=100.)
        repo.replace(src,[row]);assert repo.rows(read.series(),dict(key='home',region='San Diego, CA'))==[dict(month='2020-01',value=100.)]
        repo.replace(src|dict(sha256='b'*64),[row|dict(value=101.)]);assert repo.snapshot()[1][0]['value']==101
        with pytest.raises(IntegrityError):repo.replace(src,[row,row|dict(month='2020-02',value=None)])
        assert repo.snapshot()[1][0]['value']==101 and len(repo.snapshot()[1])==1
        repo.survey('yes');repo.event('ok','test');assert len(repo.rows(read.recent_events()))==1
        repo.candidate(dict(id='model1',state='candidate',metadata_json={'eligible':True},artifact='runtime/models/model1/x.pt'));repo.transition('model1','approve')
        repo.candidate(dict(id='model2',state='candidate',metadata_json={'eligible':True},artifact='runtime/models/model2/y.pt'));repo.transition('model2','approve');repo.transition('model1','rollback')
        assert {m['id']:m['state'] for m in repo.models()}=={'model1':'approved','model2':'retired'}
        from marketmirror.database import create
        with repo.engine.begin() as c:create.add_series_forecasts(c,[dict(model_id='model1',series='home',month='2020-02',method='lstm',value=100.,low=90.,high=110.,generated_at=now().isoformat(),as_of='2020-01')])
        assert repo.rows(read.series_forecast_rows(schema.forecast_runs.c.made_with=='model1'))[0]['value']==100
        repo.candidate(dict(id='model3',state='candidate',metadata_json={'eligible':False},artifact='runtime/models/model3/z.pt'))
        with pytest.raises(ValueError):repo.transition('model3','approve')
        repo.transition('model3','reject')
        with pytest.raises(ValueError):repo.transition('missing','approve')
    finally:schema.metadata.drop_all(repo.engine);repo.engine.dispose()

@pytest.mark.mysql
def test_mysql_real_backup_restore_and_constraints(tmp_path):
    """Actual MySQL client dump/restore and FK/unique/check constraint exercise; test schema only."""
    import subprocess
    from concurrent.futures import ThreadPoolExecutor
    if os.getenv('MM_RUN_MYSQL_TESTS')!='1':pytest.skip('Offline diagnostics only; startup requires live MySQL')
    url=database_url(True)
    repo=Repository.connect(url);assert repo.engine.url.database.endswith('_test')
    reset_test_schema(repo);repo.initialize()
    try:
        repo.verify_integrity()
        source=dict(key='home',url='https://example.com',retrieved_at=now(),sha256='a'*64)
        rows=[dict(source='home',region='San Diego, CA',month='2020-01',value=100.)]
        repo.replace(source,rows)
        # PyMySQL can classify MySQL CHECK violations as OperationalError. Accept only the specific server error for this named constraint.
        with pytest.raises((IntegrityError, OperationalError)) as violation:
            repo.survey('invalid')
        assert violation.value.orig.args[0] == 3819
        assert 'ck_survey_answer' in str(violation.value.orig)
        from marketmirror.database import create
        with pytest.raises(IntegrityError):
            with repo.engine.begin() as c:create.add_series_forecasts(c,[dict(model_id='missing',series='home',month='2020-01',method='lstm',value=100.,low=90.,high=110.,generated_at=now().isoformat(),as_of='2019-12')])
        with pytest.raises(IntegrityError):
            with repo.engine.begin() as c:c.execute(schema.observations.insert().values(series_id=999999,month='2020-01',update_id=1,value=1.))
        repo.survey('yes');assert list(repo.rows(read.survey_count())[0].values())==[1]
        with ThreadPoolExecutor(max_workers=2) as pool:
            writer=pool.submit(repo.replace,source|dict(sha256='b'*64),[rows[0]|dict(value=120.)]);reader=pool.submit(repo.snapshot)
            writer.result();sources,observations=reader.result();assert len(sources)==len(observations)==1
            assert (sources[0]['sha256'],observations[0]['value']) in [('a'*64,100.),('b'*64,120.)]
        dump=tmp_path/'test-schema.sql'
        args=['-h',url.host,'-P',str(url.port),'-u',url.username]
        env=dict(os.environ,MYSQL_PWD=url.password)
        with dump.open('wb') as f:subprocess.run(['mysqldump','--single-transaction','--no-tablespaces','--set-gtid-purged=OFF',*args,url.database],stdout=f,env=env,check=True)
        assert dump.stat().st_size>0
        schema.metadata.drop_all(repo.engine)
        with dump.open('rb') as f:subprocess.run(['mysql',*args,url.database],stdin=f,env=env,check=True)
        repo.verify_integrity();assert repo.snapshot()[1][0]['value']==120.
        assert list(repo.rows(read.survey_count())[0].values())==[1]
    finally:schema.metadata.drop_all(repo.engine);repo.engine.dispose()

@pytest.mark.mysql
def test_mysql_api_end_to_end():
    from fastapi.testclient import TestClient
    from marketmirror.web.api import create_app
    if os.getenv('MM_RUN_MYSQL_TESTS')!='1':pytest.skip('Offline diagnostics only; startup requires live MySQL')
    repo=Repository.connect(database_url(True));assert repo.engine.url.database.endswith('_test')
    reset_test_schema(repo);repo.initialize()
    try:
        # Artificial values exist only in the disposable integration schema.
        values={'home':300000.,'rent':1800.,'rate30':5.,'rate15':4.,'cpi':100.,'stock':.003}
        for key,value in values.items():
            region='San Diego, CA' if key in ('home','rent') else 'US'
            rows=[dict(source=key,region=region,month=f'{2020+i//12}-{i%12+1:02}',value=value) for i in range(25)]
            repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='f'*64),rows)
        before=repo.snapshot()
        # Exercise the real MySQL-backed administrator, not a SQLite substitute.
        from marketmirror.security import auth
        from sqlalchemy import select
        auth.bootstrap(repo,'IntegrationOnly123!')
        auth.bootstrap(repo,'DoNotReplace123!')
        stored=repo.rows(select(schema.admins))[0]
        assert stored['username']=='admin' and stored['password_hash']!='IntegrationOnly123!'
        assert auth.password_matches('IntegrationOnly123!',stored['password_hash'])
        assert not auth.password_matches('DoNotReplace123!',stored['password_hash'])
        with TestClient(create_app(repo)) as client:
            assert client.get('/admin',follow_redirects=False).status_code==303
            login=client.post('/admin/login',data={'username':'admin','password':'IntegrationOnly123!','code':fresh_code()},follow_redirects=False)
            assert login.status_code==303 and 'mm_admin' in client.cookies
            assert len(repo.rows(select(schema.admin_sessions)))==1
            # The dashboard links to the training step; Models and training runs the job and holds review and approval.
            admin_page=client.get('/admin')
            assert admin_page.status_code==200
            assert '<h1>Dashboard</h1>' in admin_page.text or '>Dashboard</h1>' in admin_page.text
            assert all(f'href="{h}"' in admin_page.text for h in ('/admin/data', '/admin/held', '/admin/model-library', '/admin/tests', '/admin/alerts', '/admin/settings', '/admin/accounts', '/admin/backups'))
            models_page=client.get('/admin/models')
            assert 'action="/admin/models/start"' in models_page.text and 'Train new model' in models_page.text
            assert client.get('/admin/models').status_code==200
            s=dict(city='San Diego, CA',year=2020,years=2,cash=80000)
            assert client.get('/api/health').json()=={'status':'ok'}
            assert client.post('/api/defaults',json=s).json()['home']==300000
            response=client.post('/api/compare',json=s);assert response.status_code==200,response.text
            assert len(response.json()['yearly'])==2 and len(response.json()['sources'])==6
            assert client.post('/api/compare',json=s|dict(cash=-1)).status_code==422
            assert client.post('/api/feedback',json={'answer':'partly'}).status_code==201
        assert repo.snapshot()==before
        assert list(repo.rows(read.survey_count())[0].values())==[1]
    finally:schema.metadata.drop_all(repo.engine);repo.engine.dispose()

@pytest.mark.mysql
def test_mysql_installed_schema_and_repeated_bootstrap_ddl():
    """Execute the distributed table DDL on actual disposable MySQL, not SQLite."""
    from pathlib import Path
    from sqlalchemy import inspect
    if os.getenv('MM_RUN_MYSQL_TESTS')!='1':pytest.skip('Offline diagnostics only; startup requires live MySQL')
    repo=Repository.connect(database_url(True))
    assert repo.engine.url.database.endswith('_test')
    reset_test_schema(repo)
    try:
        # The test database's part of rebuild script 01 (its tables), then the seed rows of script 03.
        db=Path(__file__).resolve().parents[2]/'db'
        build=(db/'01_database_and_tables.sql').read_text().split('USE `marketmirror_test`;',1)[1]
        seed=(db/'03_seed.sql').read_text().split('USE `marketmirror`;',1)[1]
        with repo.engine.begin() as connection:
            for sql in (build,seed):
                sql='\n'.join(line for line in sql.splitlines() if not line.startswith('--'))
                for statement in sql.split(';'):
                    if statement.strip():connection.exec_driver_sql(statement.replace('%','%%'))
            from scripts.generate_sql import fixed_rows
            for table,expected in fixed_rows():
                assert connection.exec_driver_sql(f'SELECT COUNT(*) FROM `{table.name}`').scalar()==len(expected)
        inspector=inspect(repo.engine)
        assert set(inspector.get_table_names())==set(schema.metadata.tables)
        for table in schema.metadata.sorted_tables:
            assert {c['name'] for c in inspector.get_columns(table.name)}==set(table.columns.keys())
            assert inspector.get_pk_constraint(table.name)['constrained_columns']==[c.name for c in table.primary_key.columns]
            assert len(inspector.get_foreign_keys(table.name))==len(table.foreign_key_constraints)
        repo.verify_integrity()
        repo.survey('yes')
        # PyMySQL can classify MySQL CHECK violations as OperationalError. Accept only the specific server error for this named constraint.
        with pytest.raises((IntegrityError, OperationalError)) as violation:
            repo.survey('invalid')
        assert violation.value.orig.args[0] == 3819
        assert 'ck_survey_answer' in str(violation.value.orig)
    finally:schema.metadata.drop_all(repo.engine);repo.engine.dispose()




@pytest.mark.mysql
def test_mysql_upgrade_drops_retired_columns_adds_new_ones_and_widens_old_rules():
    if os.getenv('MM_RUN_MYSQL_TESTS')!='1':pytest.skip('Offline diagnostics only; startup requires live MySQL')
    from marketmirror.database import upgrade
    repo=Repository.connect(database_url(True))
    reset_test_schema(repo);repo.initialize()
    try:
        with repo.engine.begin() as c:
            # A database from before: a retired column with its rule, a missing new column and an old, narrower rule.
            c.exec_driver_sql("ALTER TABLE `job_settings` ADD COLUMN `tuning_cpu_share` INT NOT NULL DEFAULT 50, ADD CONSTRAINT `ck_cpu_share` CHECK (tuning_cpu_share BETWEEN 10 AND 90)")
            c.exec_driver_sql("ALTER TABLE `training_settings` ADD COLUMN `train_to_target` BOOLEAN NOT NULL DEFAULT 0")
            c.exec_driver_sql("ALTER TABLE `training_settings` DROP COLUMN `bias_each`")
            c.exec_driver_sql("ALTER TABLE `site_images` DROP CHECK `ck_image_type`")
            c.exec_driver_sql("ALTER TABLE `site_images` ADD CONSTRAINT `ck_image_type` CHECK (mime_type IN ('image/png','image/jpeg'))")
            c.exec_driver_sql("ALTER TABLE `version_decisions` DROP CHECK `ck_decision`")
        lines=upgrade.plan(repo.engine)
        assert 'Add bias_each to training_settings' in lines and 'Widen the ck_image_type rule on site_images' in lines and 'Widen the ck_decision rule on version_decisions' in lines
        assert any('tuning_cpu_share' in l for l in lines) and any('train_to_target' in l for l in lines)
        upgrade.upgrade(repo)
        assert upgrade.plan(repo.engine)==[]
        from sqlalchemy import inspect
        with repo.engine.connect() as c:
            assert 'tuning_cpu_share' not in {col['name'] for col in inspect(c).get_columns('job_settings')}
            assert 'image/gif' in {k['name']:str(k['sqltext']) for k in inspect(c).get_check_constraints('site_images')}['ck_image_type']
    finally:
        reset_test_schema(repo);repo.engine.dispose()
