# /marketmirror/database/schema.py
from sqlalchemy import MetaData, Table, Column, String, Double, DateTime, Integer, Text, ForeignKey, ForeignKeyConstraint, JSON, CheckConstraint, UniqueConstraint

metadata = MetaData()
sources = Table('sources',metadata,Column('key',String(40),primary_key=True),Column('url',String(1024),nullable=False),Column('retrieved_at',DateTime,nullable=False),Column('sha256',String(64),nullable=False))
observations = Table('observations',metadata,Column('source',String(40),ForeignKey('sources.key'),primary_key=True),Column('region',String(100),primary_key=True),Column('month',String(7),primary_key=True),Column('value',Double,nullable=False))
models = Table('models',metadata,Column('id',String(64),primary_key=True),Column('state',String(20),nullable=False),Column('metadata_json',JSON,nullable=False),Column('artifact',String(255),nullable=False))
forecasts = Table('forecasts',metadata,Column('model_id',String(64),ForeignKey('models.id'),primary_key=True),Column('region',String(100),primary_key=True),Column('month',String(7),primary_key=True),Column('home',Double,nullable=False),Column('rent',Double,nullable=False),Column('stock',Double,nullable=False))
surveys = Table('surveys',metadata,Column('id',Integer,primary_key=True,autoincrement=True),Column('answer',String(10),nullable=False),Column('created_at',DateTime,nullable=False),CheckConstraint("answer IN ('yes','no','partly')",name='valid_answer'))
events = Table('events',metadata,Column('id',Integer,primary_key=True,autoincrement=True),Column('created_at',DateTime,nullable=False),Column('status',String(20),nullable=False),Column('message',Text,nullable=False))

# Explicit transactional engine and consistent encoding for both installed schemas.
for table in metadata.tables.values():
    table.dialect_options['mysql']['engine'] = 'InnoDB'
    table.dialect_options['mysql']['charset'] = 'utf8mb4'
    table.dialect_options['mysql']['collate'] = 'utf8mb4_0900_ai_ci'

# Non-destructive additions for administrator authentication and sessions.
admins = Table('admins', metadata, Column('username', String(64), primary_key=True), Column('password_hash', String(255), nullable=False), Column('failures', Integer, nullable=False, default=0), Column('locked_until', DateTime), Column('created_at', DateTime, nullable=False))
admin_sessions = Table('admin_sessions', metadata, Column('token_hash', String(64), primary_key=True), Column('username', String(64), ForeignKey('admins.username', ondelete='CASCADE'), nullable=False), Column('expires_at', DateTime, nullable=False), Column('csrf', String(64), nullable=False))
for table in (admins, admin_sessions):
    table.dialect_options['mysql']['engine']='InnoDB'
    table.dialect_options['mysql']['charset']='utf8mb4'
    table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

# Durable administrator-controlled scheduler settings and last run state.
automation_settings = Table('automation_settings', metadata, Column('key', String(40), primary_key=True), Column('payload', JSON, nullable=False))
automation_settings.dialect_options['mysql']['engine']='InnoDB'
automation_settings.dialect_options['mysql']['charset']='utf8mb4'
automation_settings.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

# Operational records for the prototype update. Existing table contracts remain intact.
# Reports from the public "Report a problem" form, kept with their handling status (Admin > Messages): table below.
notifications = Table('notifications', metadata, Column('id',Integer,primary_key=True), Column('created_at',DateTime,nullable=False), Column('category',String(40),nullable=False), Column('message',Text,nullable=False), Column('email_status',String(20),nullable=False), Column('acknowledged',DateTime))
visitor_reports = Table('visitor_reports', metadata, Column('id', Integer, primary_key=True), Column('created_at', DateTime, nullable=False),
                        Column('category', String(20), nullable=False), Column('message', Text, nullable=False),
                        Column('status', String(20), nullable=False, default='new'), Column('note', Text), Column('updated_at', DateTime),
                        Column('updated_by', String(64)), Column('notification_id', Integer, ForeignKey('notifications.id', ondelete='SET NULL'), unique=True))
observation_revisions = Table('observation_revisions',metadata,Column('id',Integer,primary_key=True),Column('source',String(40),nullable=False),Column('region',String(100),nullable=False),Column('month',String(7),nullable=False),Column('old_value',Double,nullable=False),Column('new_value',Double,nullable=False),Column('recorded_at',DateTime,nullable=False))
for table in metadata.tables.values():
    table.dialect_options['mysql']['engine']='InnoDB'
    table.dialect_options['mysql']['charset']='utf8mb4'
    table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

# Append-only series-specific candidate forecasts; never store user comparisons.
# Third normal form: when a forecast was generated and the last real month it starts from belong to the model and
# series (one forecast run), not to each month, so they are kept once in forecast_runs.
forecast_runs=Table('forecast_runs',metadata,Column('model_id',String(64),ForeignKey('models.id'),primary_key=True),Column('series',String(40),primary_key=True),Column('generated_at',DateTime,nullable=False),Column('as_of',String(7),nullable=False))
series_forecasts=Table('series_forecasts',metadata,Column('model_id',String(64),ForeignKey('models.id'),primary_key=True),Column('series',String(40),primary_key=True),Column('region',String(100),primary_key=True),Column('month',String(7),primary_key=True),Column('method',String(20),primary_key=True),Column('value',Double,nullable=False),Column('low',Double,nullable=False),Column('high',Double,nullable=False),ForeignKeyConstraint(['model_id','series'],['forecast_runs.model_id','forecast_runs.series'],name='fk_series_forecasts_run'))
for table in (forecast_runs,series_forecasts):
    table.dialect_options['mysql']['engine']='InnoDB';table.dialect_options['mysql']['charset']='utf8mb4';table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

# Third normal form: the forecast value is read from series_forecasts and the error is worked out from the forecast
# and the actual value (read.evaluation_rows), so neither is stored again here.
forecast_evaluations=Table('forecast_evaluations',metadata,Column('id',Integer,primary_key=True),Column('model_id',String(64),ForeignKey('models.id'),nullable=False),Column('series',String(40),nullable=False),Column('month',String(7),nullable=False),Column('method',String(20),nullable=False),Column('actual',Double,nullable=False),Column('observed_at',DateTime,nullable=False),UniqueConstraint('model_id','series','month','method','actual',name='uq_forecast_actual'))
forecast_evaluations.dialect_options['mysql']['engine']='InnoDB';forecast_evaluations.dialect_options['mysql']['charset']='utf8mb4';forecast_evaluations.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'



# Report-alignment additions (Table 18, FR-DATA-02, FR-ADM-06, NFR-SEC-05, Table 11).
# New tables only; existing tables are unchanged, so installed databases upgrade with CREATE TABLE IF NOT EXISTS.
held_revisions=Table('held_revisions',metadata,Column('id',Integer,primary_key=True),Column('source',String(40),ForeignKey('sources.key'),nullable=False),Column('region',String(100),nullable=False),Column('month',String(7),nullable=False),Column('old_value',Double,nullable=False),Column('new_value',Double,nullable=False),Column('detected_at',DateTime,nullable=False),Column('status',String(10),nullable=False),Column('decided_at',DateTime),Column('decided_by',String(64),ForeignKey('admins.username',ondelete='SET NULL')),CheckConstraint("status IN ('pending','accepted','rejected')",name='valid_held_status'))
maintenance_notices=Table('maintenance_notices',metadata,Column('id',Integer,primary_key=True),Column('starts_at',DateTime,nullable=False),Column('ends_at',DateTime,nullable=False),Column('message',String(500),nullable=False),Column('created_at',DateTime,nullable=False),Column('created_by',String(64),ForeignKey('admins.username',ondelete='SET NULL')),Column('cancelled_at',DateTime),CheckConstraint('ends_at > starts_at',name='valid_notice_window'))
recovery_codes=Table('recovery_codes',metadata,Column('code_hash',String(64),primary_key=True),Column('username',String(64),ForeignKey('admins.username',ondelete='CASCADE'),nullable=False),Column('created_at',DateTime,nullable=False),Column('used_at',DateTime))
test_runs=Table('test_runs',metadata,Column('id',Integer,primary_key=True),Column('kind',String(10),nullable=False),Column('started_at',DateTime,nullable=False),Column('finished_at',DateTime),Column('passed',Integer),Column('summary',Text),CheckConstraint("kind IN ('startup','weekly','manual')",name='valid_test_kind'))
for table in (held_revisions,maintenance_notices,recovery_codes,test_runs):
    table.dialect_options['mysql']['engine']='InnoDB';table.dialect_options['mysql']['charset']='utf8mb4';table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'
