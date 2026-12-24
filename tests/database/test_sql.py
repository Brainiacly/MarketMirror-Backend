# /tests/database/test_sql.py
from sqlalchemy.schema import CreateTable
from sqlalchemy.dialects.mysql import dialect
from marketmirror.database import design as schema,create,read,update,delete
from marketmirror.core.config import database_url
import pytest

@pytest.mark.parametrize('module,functions',[(create,['add_survey','add_event']),(read,['source_rows','all_observations','series','recent_events','survey_count','integrity_checks']),(delete,['delete_model_forecasts','purge_events'])])
def test_sql_compiles(module,functions):
    for name in functions: assert str(getattr(module,name)().compile(dialect=dialect()))
def test_mysql_ddl():
    for table in schema.metadata.sorted_tables:assert 'CREATE TABLE' in str(CreateTable(table).compile(dialect=dialect()))
def test_config(monkeypatch):
    for prefix in ['MM_DB_','MM_TEST_DB_']:
        monkeypatch.setenv(prefix+'USER',prefix+'user');monkeypatch.setenv(prefix+'PASSWORD','secret')
    monkeypatch.setenv('MM_TEST_DB_NAME','safe_test'); assert database_url(True).database=='safe_test'; assert database_url().drivername=='mysql+pymysql'
    monkeypatch.setenv('MM_TEST_DB_NAME','production');
    with pytest.raises(ValueError):database_url(True)


def test_rebuild_sql_matches_the_code():
    """db/01, 02 and 03 are exactly what scripts/generate_sql.py writes from design.py and seed.py, and the db folder holds only the three rebuild scripts and its README."""
    import re
    from pathlib import Path
    from scripts import generate_sql
    root=Path(__file__).resolve().parents[2]/'db'
    assert sorted(p.name for p in root.iterdir())==['01_database_and_tables.sql','02_views_procedures.sql','03_seed.sql','README.md']
    def normalized(s):
        s=' '.join(line for line in s.splitlines() if not line.startswith('--'))
        s=' '.join(s.split())
        return re.sub(r'(?<=\))((?:(?:ENGINE=InnoDB|CHARSET=utf8mb4|COLLATE utf8mb4_0900_ai_ci) ?){3})',lambda m:' '.join(sorted(re.findall(r'ENGINE=InnoDB|CHARSET=utf8mb4|COLLATE utf8mb4_0900_ai_ci',m[1]))),s)
    build=(root/'01_database_and_tables.sql').read_text()
    expected=generate_sql.HEADER+generate_sql.database('marketmirror',generate_sql.ddl())+generate_sql.database('marketmirror_test',generate_sql.ddl())
    assert normalized(build)==normalized(expected)
    assert normalized((root/'03_seed.sql').read_text())==normalized(generate_sql.seed())
    assert normalized((root/'02_views_procedures.sql').read_text())==normalized(generate_sql.VIEWS)
    assert build.count('CREATE USER IF NOT EXISTS')==2 and build.count('IDENTIFIED BY RANDOM PASSWORD')==2
    assert 'GRANT ALL PRIVILEGES ON marketmirror_test.*' in build and 'GRANT ALL PRIVILEGES ON marketmirror.*' not in build
    assert build.count('CREATE TABLE')==2*len(schema.metadata.tables)
    views=(root/'02_views_procedures.sql').read_text()
    assert 'DROP TABLE' not in views and 'DELETE' not in views.upper().replace('ON DELETE','') and 'INSERT' not in views.upper()
    assert all(t.dialect_options['mysql']['engine']=='InnoDB' for t in schema.metadata.sorted_tables)


@pytest.mark.parametrize('key,value', [('MM_DB_USER',''),('MM_DB_USER','root'),('MM_DB_PASSWORD',''),('MM_DB_PORT','0'),('MM_DB_PORT','65536'),('MM_DB_PORT','invalid')])
def test_invalid_connection_settings(monkeypatch,key,value):
    monkeypatch.setenv('MM_DB_USER','app');monkeypatch.setenv('MM_DB_PASSWORD','literal${secret}:@/#');monkeypatch.setenv('MM_DB_PORT','3306')
    monkeypatch.setenv(key,value)
    with pytest.raises(ValueError):database_url()


def test_literal_password_and_test_isolation(monkeypatch):
    for key,value in {'MM_DB_USER':'app','MM_DB_PASSWORD':'literal${secret}:@/#','MM_DB_NAME':'production','MM_DB_PORT':'3306','MM_TEST_DB_USER':'test','MM_TEST_DB_PASSWORD':'other','MM_TEST_DB_NAME':'production_test','MM_TEST_DB_PORT':'3307'}.items():
        monkeypatch.setenv(key,value)
    assert database_url().password=='literal${secret}:@/#'
    assert database_url(True).port==3307
    monkeypatch.setenv('MM_TEST_DB_USER','APP')
    with pytest.raises(ValueError,match='separate'):database_url(True)
    monkeypatch.setenv('MM_TEST_DB_USER','test');monkeypatch.setenv('MM_DB_NAME','PRODUCTION_TEST')
    with pytest.raises(ValueError,match='separate'):database_url(True)


