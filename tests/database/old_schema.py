# /tests/database/old_schema.py
"""The database as it was before the rebuild to the report's design (kept only so the rebuild can be tested against it)."""
from sqlalchemy import MetaData, Table, Column, String, Double, DateTime, Integer, BigInteger, Boolean, Text, ForeignKey, ForeignKeyConstraint, JSON, CheckConstraint, UniqueConstraint

metadata = MetaData()
sources = Table('sources',metadata,Column('key',String(40),primary_key=True),Column('url',String(1024),nullable=False),Column('retrieved_at',DateTime,nullable=False),Column('sha256',String(64),nullable=False))
observations = Table('observations',metadata,Column('source',String(40),ForeignKey('sources.key'),primary_key=True),Column('region',String(100),primary_key=True),Column('month',String(7),primary_key=True),Column('value',Double,nullable=False))
# Third normal form: each model's facts are columns here; per-input and per-series facts are in model_features and model_series_results; the long training and testing reports (also saved as files) are in model_reports, one row each.
models = Table('models',metadata,Column('id',String(64),primary_key=True),Column('state',String(20),nullable=False),Column('artifact',String(255),nullable=False),
               Column('protocol',String(20)),Column('baseline_policy',String(40)),Column('diagnostic_version',Integer),Column('output_head',String(20)),Column('model_precision',String(20)),
               Column('first_month',String(7)),Column('last_month',String(7)),Column('train_through',String(7)),Column('validation_through',String(7)),
               Column('started_at',String(40)),Column('trained_at',String(40)),Column('tested_at',String(40)),Column('training_data_path',String(255)),
               Column('best_epoch',Integer),Column('epochs',Integer),Column('total_epochs',Integer),Column('continued_from',String(64),ForeignKey('models.id',ondelete='SET NULL')),
               Column('seed',BigInteger),Column('learning_rate',Double),Column('hidden',Integer),Column('layers',Integer),Column('lookback',Integer),
               Column('admin_tested',Boolean),Column('eligible',Boolean),Column('artifact_reproduced',Boolean),Column('compatibility_passed',Boolean),
               Column('reason',Text),Column('range_note',Text),Column('artifact_sha256',String(64)),Column('training_data_sha256',String(64)))
# The model's inputs in order, with the scaling learned from the fitting months.
model_features = Table('model_features',metadata,Column('model_id',String(64),ForeignKey('models.id',ondelete='CASCADE'),primary_key=True),Column('position',Integer,primary_key=True),
                       Column('feature',String(40),nullable=False),Column('mean',Double),Column('sd',Double),UniqueConstraint('model_id','feature',name='uq_model_feature'))
# Test result and chosen method for each forecast series of a model.
model_series_results = Table('model_series_results',metadata,Column('model_id',String(64),ForeignKey('models.id',ondelete='CASCADE'),primary_key=True),Column('series',String(40),primary_key=True),
                             Column('method',String(20)),Column('reason',Text),Column('lstm_error',Double),Column('baseline_error',Double),Column('error_limit',Double),Column('tolerance',Double),
                             Column('error_allowance',Double),Column('lstm_validation',Double),Column('baseline_validation',Double),Column('residual_quantile',Double),
                             Column('lstm_residual_quantile',Double),Column('baseline_residual_quantile',Double),Column('lstm_eligible',Boolean),Column('baseline_eligible',Boolean),
                             Column('test_months',Integer),Column('validation_months',Integer),Column('training_targets',Integer),Column('verified_months',Integer),
                             Column('horizon_months',Integer),Column('test_origins',Integer))
# One row per report (training summary, downturn test, input tests, test settings used, data coverage and similar): each report is one document, read and shown whole, never searched inside.
model_reports = Table('model_reports',metadata,Column('model_id',String(64),ForeignKey('models.id',ondelete='CASCADE'),primary_key=True),Column('name',String(40),primary_key=True),Column('body',JSON,nullable=False))
surveys = Table('surveys',metadata,Column('id',Integer,primary_key=True,autoincrement=True),Column('answer',String(10),nullable=False),Column('created_at',DateTime,nullable=False),CheckConstraint("answer IN ('yes','no','partly')",name='valid_answer'))
# source: the data series an event is about (for example 'home' or 'gas_west'), kept in its own column rather than in the message.
events = Table('events',metadata,Column('id',Integer,primary_key=True,autoincrement=True),Column('created_at',DateTime,nullable=False),Column('status',String(20),nullable=False),Column('message',Text,nullable=False),Column('source',String(40)))

# Explicit transactional engine and consistent encoding for both installed schemas.
for table in metadata.tables.values():
    table.dialect_options['mysql']['engine'] = 'InnoDB'
    table.dialect_options['mysql']['charset'] = 'utf8mb4'
    table.dialect_options['mysql']['collate'] = 'utf8mb4_0900_ai_ci'

# Non-destructive additions for administrator authentication and sessions.
admins = Table('admins', metadata, Column('username', String(64), primary_key=True), Column('password_hash', String(255), nullable=False), Column('failures', Integer, nullable=False, default=0), Column('locked_until', DateTime), Column('created_at', DateTime, nullable=False))
admin_sessions = Table('admin_sessions', metadata, Column('token_hash', String(64), primary_key=True), Column('username', String(64), ForeignKey('admins.username', ondelete='CASCADE'), nullable=False), Column('expires_at', DateTime, nullable=False), Column('csrf', String(64), nullable=False), Column('signed_in_at', DateTime))
for table in (admins, admin_sessions):
    table.dialect_options['mysql']['engine']='InnoDB'
    table.dialect_options['mysql']['charset']='utf8mb4'
    table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

# Durable administrator-controlled scheduler settings and last run state.
automation_settings = Table('automation_settings', metadata, Column('key', String(40), primary_key=True), Column('payload', JSON, nullable=False))
automation_settings.dialect_options['mysql']['engine']='InnoDB'
automation_settings.dialect_options['mysql']['charset']='utf8mb4'
automation_settings.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

# Operational records for the prototype update.
notifications = Table('notifications', metadata, Column('id',Integer,primary_key=True), Column('created_at',DateTime,nullable=False), Column('category',String(40),nullable=False), Column('message',Text,nullable=False), Column('email_status',String(20),nullable=False), Column('acknowledged',DateTime))
# A visitor's problem report and how the team handled it. The alert it raised (notification_id) only says that a report arrived; the report's text is kept here alone.
visitor_reports = Table('visitor_reports', metadata, Column('id', Integer, primary_key=True), Column('created_at', DateTime, nullable=False),
                        Column('category', String(20), nullable=False), Column('message', Text, nullable=False),
                        Column('status', String(20), nullable=False, default='new'), Column('note', Text), Column('updated_at', DateTime),
                        Column('updated_by', String(64)), Column('notification_id', Integer, ForeignKey('notifications.id', ondelete='SET NULL'), unique=True))
observation_revisions = Table('observation_revisions',metadata,Column('id',Integer,primary_key=True),Column('source',String(40),ForeignKey('sources.key',ondelete='CASCADE'),nullable=False),Column('region',String(100),nullable=False),Column('month',String(7),nullable=False),Column('old_value',Double,nullable=False),Column('new_value',Double,nullable=False),Column('recorded_at',DateTime,nullable=False))
for table in metadata.tables.values():
    table.dialect_options['mysql']['engine']='InnoDB'
    table.dialect_options['mysql']['charset']='utf8mb4'
    table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

# Append-only series-specific candidate forecasts; never store user comparisons.
forecast_runs=Table('forecast_runs',metadata,Column('model_id',String(64),ForeignKey('models.id'),primary_key=True),Column('series',String(40),primary_key=True),Column('generated_at',DateTime,nullable=False),Column('as_of',String(7),nullable=False))
series_forecasts=Table('series_forecasts',metadata,Column('model_id',String(64),ForeignKey('models.id'),primary_key=True),Column('series',String(40),primary_key=True),Column('region',String(100),primary_key=True),Column('month',String(7),primary_key=True),Column('method',String(20),primary_key=True),Column('value',Double,nullable=False),Column('low',Double,nullable=False),Column('high',Double,nullable=False),ForeignKeyConstraint(['model_id','series'],['forecast_runs.model_id','forecast_runs.series'],name='fk_series_forecasts_run'))
for table in (forecast_runs,series_forecasts):
    table.dialect_options['mysql']['engine']='InnoDB';table.dialect_options['mysql']['charset']='utf8mb4';table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

# Third normal form: the forecast value is read from series_forecasts and the error is worked out from the forecast and the actual value (read.evaluation_rows), so neither is stored again here.
forecast_evaluations=Table('forecast_evaluations',metadata,Column('id',Integer,primary_key=True),Column('model_id',String(64),ForeignKey('models.id'),nullable=False),Column('series',String(40),nullable=False),Column('month',String(7),nullable=False),Column('method',String(20),nullable=False),Column('actual',Double,nullable=False),Column('observed_at',DateTime,nullable=False),UniqueConstraint('model_id','series','month','method','actual',name='uq_forecast_actual'))
forecast_evaluations.dialect_options['mysql']['engine']='InnoDB';forecast_evaluations.dialect_options['mysql']['charset']='utf8mb4';forecast_evaluations.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'



# Report-alignment additions (Table 18, FR-DATA-02, FR-ADM-06, NFR-SEC-05, Table 11).
held_revisions=Table('held_revisions',metadata,Column('id',Integer,primary_key=True),Column('source',String(40),ForeignKey('sources.key'),nullable=False),Column('region',String(100),nullable=False),Column('month',String(7),nullable=False),Column('old_value',Double,nullable=False),Column('new_value',Double,nullable=False),Column('detected_at',DateTime,nullable=False),Column('status',String(10),nullable=False),Column('decided_at',DateTime),Column('decided_by',String(64),ForeignKey('admins.username',ondelete='SET NULL')),CheckConstraint("status IN ('pending','accepted','rejected')",name='valid_held_status'))
maintenance_notices=Table('maintenance_notices',metadata,Column('id',Integer,primary_key=True),Column('starts_at',DateTime,nullable=False),Column('ends_at',DateTime,nullable=False),Column('message',String(500),nullable=False),Column('created_at',DateTime,nullable=False),Column('created_by',String(64),ForeignKey('admins.username',ondelete='SET NULL')),Column('cancelled_at',DateTime),CheckConstraint('ends_at > starts_at',name='valid_notice_window'))
recovery_codes=Table('recovery_codes',metadata,Column('code_hash',String(64),primary_key=True),Column('username',String(64),ForeignKey('admins.username',ondelete='CASCADE'),nullable=False),Column('created_at',DateTime,nullable=False),Column('used_at',DateTime))
test_runs=Table('test_runs',metadata,Column('id',Integer,primary_key=True),Column('kind',String(10),nullable=False),Column('started_at',DateTime,nullable=False),Column('finished_at',DateTime),Column('passed',Integer),Column('summary',Text),CheckConstraint("kind IN ('startup','weekly','manual')",name='valid_test_kind'))
for table in (held_revisions,maintenance_notices,recovery_codes,test_runs):
    table.dialect_options['mysql']['engine']='InnoDB';table.dialect_options['mysql']['charset']='utf8mb4';table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'


# Published data versions (what the public site and comparisons use).
market_versions=Table('market_versions',metadata,Column('id',String(32),primary_key=True),Column('created_at',String(40),nullable=False),Column('data_sha256',String(64),nullable=False),Column('forecasts_generated_at',String(40)),
                      Column('model_id',String(64),ForeignKey('models.id',ondelete='SET NULL')),Column('report',JSON,nullable=False))
market_coverage=Table('market_coverage',metadata,Column('version_id',String(32),ForeignKey('market_versions.id',ondelete='CASCADE'),primary_key=True),Column('series',String(40),primary_key=True),
                      Column('last_month',String(7),nullable=False))
# How a filled-in month was estimated, and which series it was estimated from, depends only on the series and the method.
estimate_methods=Table('estimate_methods',metadata,Column('series',String(40),primary_key=True),Column('method',String(80),primary_key=True),Column('source',String(40),nullable=False))
market_estimates=Table('market_estimates',metadata,Column('version_id',String(32),ForeignKey('market_versions.id',ondelete='CASCADE'),primary_key=True),Column('series',String(40),primary_key=True),
                       Column('month',String(7),primary_key=True),Column('value',Double,nullable=False),Column('method',String(80),nullable=False),
                       ForeignKeyConstraint(['series','method'],['estimate_methods.series','estimate_methods.method'],name='fk_market_estimates_method'))
# The forecast of one series in one version: its method, model and the last real month it starts from.
market_forecast_series=Table('market_forecast_series',metadata,Column('version_id',String(32),ForeignKey('market_versions.id',ondelete='CASCADE'),primary_key=True),Column('series',String(40),primary_key=True),
                             Column('method',String(80),nullable=False),Column('model_id',String(64),ForeignKey('models.id',ondelete='SET NULL')),Column('as_of',String(7),nullable=False))
market_forecasts=Table('market_forecasts',metadata,Column('version_id',String(32),primary_key=True),Column('series',String(40),primary_key=True),Column('month',String(7),primary_key=True),
                       Column('value',Double,nullable=False),Column('low',Double),Column('high',Double),
                       ForeignKeyConstraint(['version_id','series'],['market_forecast_series.version_id','market_forecast_series.series'],ondelete='CASCADE',name='fk_market_forecasts_series'))
# FR-CALC-05 minimum cash, worked out in advance for each published market version so Compare can show it as soon as a start year is chosen.
# A start year and price level has one home price and one closing cost; each loan type adds its own down payment and total (third normal form:
# the price and closing costs depend on the version, year and level only, so they are not repeated per loan type).
market_start_prices=Table('market_start_prices',metadata,Column('version_id',String(32),ForeignKey('market_versions.id',ondelete='CASCADE'),primary_key=True),
                          Column('start_year',Integer,primary_key=True),Column('price_tier',String(10),primary_key=True),Column('home_price',Double,nullable=False),
                          Column('price_type',String(12),nullable=False),Column('closing_costs',Double,nullable=False),
                          CheckConstraint("price_tier in ('lower','middle','upper')",name='ck_start_price_tier'),CheckConstraint('home_price>0',name='ck_start_price_positive'),
                          CheckConstraint('closing_costs>=0',name='ck_start_closing'))
market_minimum_cash=Table('market_minimum_cash',metadata,Column('version_id',String(32),primary_key=True),Column('start_year',Integer,primary_key=True),
                          Column('price_tier',String(10),primary_key=True),Column('loan_type',String(12),primary_key=True),Column('down_payment',Double,nullable=False),
                          Column('total_cash',Double,nullable=False),
                          CheckConstraint("loan_type in ('conventional','fha','va')",name='ck_minimum_cash_loan'),CheckConstraint('down_payment>=0 and total_cash>=down_payment',name='ck_minimum_cash_amounts'),
                          ForeignKeyConstraint(['version_id','start_year','price_tier'],['market_start_prices.version_id','market_start_prices.start_year','market_start_prices.price_tier'],
                                               ondelete='CASCADE',name='fk_minimum_cash_start_price'))

for table in metadata.tables.values():
    table.dialect_options['mysql']['engine']='InnoDB';table.dialect_options['mysql']['charset']='utf8mb4';table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'
