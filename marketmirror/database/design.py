# /marketmirror/database/design.py
"""The database as the capstone report designs it (Section 3.4, Table 27), in third normal form, with the additions agreed with Brian.

Reference tables hold the fixed lists. D1 holds market data, D2 models and forecasts, D3 administration, operations and settings,
D4 anonymous survey answers. Every fact is stored once, in the table whose key it depends on; nothing is kept as a JSON blob and no
column is a sum or copy of other columns. Additions beyond Table 27 are marked "Added" and must be added to the report."""
from sqlalchemy import (MetaData, Table, Column, String, Double, DateTime, Integer, BigInteger, Boolean, Text, LargeBinary,
                        ForeignKey, ForeignKeyConstraint, CheckConstraint, UniqueConstraint, text)

metadata = MetaData()
MONTH = 7
CODE = 40

# Reference
measures = Table('measures', metadata,
    Column('measure', String(CODE), primary_key=True), Column('label', String(80), nullable=False), Column('unit', String(20), nullable=False),
    Column('error_metric', String(40), nullable=False), Column('baseline_method', String(80), nullable=False))
horizons = Table('horizons', metadata, Column('horizon_months', Integer, primary_key=True, autoincrement=False), CheckConstraint('horizon_months > 0', name='ck_horizon_positive'))
regions = Table('regions', metadata,
    Column('region_id', Integer, primary_key=True), Column('name', String(100), nullable=False), Column('state', String(2)),
    Column('kind', String(20), nullable=False), UniqueConstraint('name', 'state', 'kind', name='uq_region'))
check_types = Table('check_types', metadata,
    Column('check_code', String(CODE), primary_key=True), Column('description', String(255), nullable=False), Column('mandatory', Boolean, nullable=False))

# D1 Market Data
data_sources = Table('data_sources', metadata,
    Column('source_id', String(CODE), primary_key=True), Column('name', String(100), nullable=False), Column('publisher', String(100), nullable=False),
    Column('url', String(1024), nullable=False), Column('frequency', String(20), nullable=False))
market_series = Table('market_series', metadata,
    Column('series_id', Integer, primary_key=True), Column('measure', String(CODE), ForeignKey('measures.measure'), nullable=False),
    Column('region_id', Integer, ForeignKey('regions.region_id'), nullable=False), Column('source_id', String(CODE), ForeignKey('data_sources.source_id'), nullable=False),
    Column('code', String(CODE), nullable=False, unique=True), Column('price_level', String(10)),
    CheckConstraint("price_level IS NULL OR price_level IN ('lower','middle','upper')", name='ck_series_price_level'))
data_updates = Table('data_updates', metadata,
    Column('update_id', Integer, primary_key=True), Column('backup_id', Integer, ForeignKey('backups.backup_id', ondelete='SET NULL')),
    Column('source_id', String(CODE), ForeignKey('data_sources.source_id'), nullable=False), Column('checked_at', DateTime, nullable=False),
    Column('result', String(20), nullable=False), Column('retrieved_at', DateTime), Column('file_path', String(255)), Column('file_sha256', String(64)),
    Column('loaded_at', DateTime), Column('message', Text),
    CheckConstraint("result IN ('loaded','unchanged','failed','held')", name='ck_update_result'))
observations = Table('observations', metadata,
    Column('series_id', Integer, ForeignKey('market_series.series_id'), primary_key=True), Column('month', String(MONTH), primary_key=True),
    Column('update_id', Integer, ForeignKey('data_updates.update_id'), nullable=False), Column('value', Double, nullable=False))
observation_revisions = Table('observation_revisions', metadata,
    Column('revision_id', Integer, primary_key=True), Column('series_id', Integer, nullable=False), Column('month', String(MONTH), nullable=False),
    Column('update_id', Integer, ForeignKey('data_updates.update_id'), nullable=False), Column('old_value', Double, nullable=False),
    Column('new_value', Double, nullable=False), Column('detected_at', DateTime, nullable=False), Column('outcome', String(10), nullable=False),
    Column('decided_at', DateTime), Column('decided_by', Integer, ForeignKey('admins.admin_id', ondelete='SET NULL')),
    ForeignKeyConstraint(['series_id', 'month'], ['observations.series_id', 'observations.month'], ondelete='CASCADE', name='fk_revision_observation'),
    CheckConstraint("outcome IN ('pending','accepted','rejected')", name='ck_revision_outcome'))
# Added: new values held instead of loaded (FR-DATA-02): months a later download fills in where the series had a gap, and values that fail a
# range or jump check. They wait here, like large revisions, until an admin accepts or rejects them; reason says why each was held.
held_backfills = Table('held_backfills', metadata,
    Column('backfill_id', Integer, primary_key=True), Column('series_id', Integer, ForeignKey('market_series.series_id', ondelete='CASCADE'), nullable=False),
    Column('month', String(MONTH), nullable=False), Column('value', Double, nullable=False), Column('update_id', Integer, ForeignKey('data_updates.update_id', ondelete='SET NULL')),
    Column('detected_at', DateTime, nullable=False), Column('outcome', String(10), nullable=False), Column('decided_at', DateTime),
    Column('decided_by', Integer, ForeignKey('admins.admin_id', ondelete='SET NULL')),
    Column('reason', String(250), nullable=False, server_default=''),
    CheckConstraint("outcome IN ('pending','accepted','rejected')", name='ck_backfill_outcome'))
estimation_methods = Table('estimation_methods', metadata,
    Column('method_id', Integer, primary_key=True), Column('name', String(80), nullable=False, unique=True), Column('description', Text, nullable=False),
    Column('requires_validation', Boolean, nullable=False), Column('validated_on', String(MONTH)))
estimation_rules = Table('estimation_rules', metadata,
    Column('series_id', Integer, ForeignKey('market_series.series_id'), primary_key=True), Column('method_id', Integer, ForeignKey('estimation_methods.method_id'), primary_key=True),
    Column('input_series_id', Integer, ForeignKey('market_series.series_id')))
# Added (FR-CALC-05): the home price and costs for each start year, worked out once per download. The total cash is not stored;
# it is the down payment plus the closing costs, added when read.
start_prices = Table('start_prices', metadata,
    Column('series_id', Integer, ForeignKey('market_series.series_id'), primary_key=True), Column('start_year', Integer, primary_key=True),
    Column('update_id', Integer, ForeignKey('data_updates.update_id'), nullable=False), Column('home_price', Double, nullable=False),
    Column('price_kind', String(12), nullable=False), Column('closing_costs', Double, nullable=False),
    CheckConstraint("price_kind IN ('published','estimated','forecast')", name='ck_start_price_kind'),
    CheckConstraint('home_price > 0 AND closing_costs >= 0', name='ck_start_price_amounts'))
minimum_cash = Table('minimum_cash', metadata,
    Column('series_id', Integer, primary_key=True), Column('start_year', Integer, primary_key=True), Column('loan_type', String(12), primary_key=True),
    Column('down_payment', Double, nullable=False),
    ForeignKeyConstraint(['series_id', 'start_year'], ['start_prices.series_id', 'start_prices.start_year'], ondelete='CASCADE', name='fk_minimum_cash_start'),
    CheckConstraint("loan_type IN ('conventional','fha','va')", name='ck_minimum_cash_loan'), CheckConstraint('down_payment >= 0', name='ck_minimum_cash_down'))

# D2 Models and Forecasts
acceptance_policies = Table('acceptance_policies', metadata,
    Column('policy_id', Integer, primary_key=True), Column('effective_from', DateTime, nullable=False), Column('note', Text),
    # Added: the rest of the rule saved with each policy, so every test records exactly which rule it used.
    Column('must_beat_baseline', Boolean, nullable=False), Column('baseline_margin_pct', Double, nullable=False),
    Column('tolerance_pct', Double, nullable=False), Column('downturn_allowance_pct', Double, nullable=False),
    CheckConstraint('baseline_margin_pct >= 0 AND tolerance_pct >= 0 AND downturn_allowance_pct >= 0', name='ck_policy_margins'))
policy_horizons = Table('policy_horizons', metadata,
    Column('policy_id', Integer, ForeignKey('acceptance_policies.policy_id'), primary_key=True), Column('horizon_months', Integer, ForeignKey('horizons.horizon_months'), primary_key=True))
# Changed from Table 27: Table 10 sets a different allowed error at each horizon (home 5/8/10/15/25%), so the limit's key includes the
# horizon, which must be one of the policy's horizons. min_verified_months is empty when the policy sets no minimum.
policy_limits = Table('policy_limits', metadata,
    Column('policy_id', Integer, primary_key=True), Column('measure', String(CODE), ForeignKey('measures.measure'), primary_key=True),
    Column('horizon_months', Integer, primary_key=True), Column('max_error', Double, nullable=False), Column('min_verified_months', Integer),
    ForeignKeyConstraint(['policy_id', 'horizon_months'], ['policy_horizons.policy_id', 'policy_horizons.horizon_months'], name='fk_limit_horizon'),
    CheckConstraint('max_error > 0', name='ck_limit_positive'))
training_datasets = Table('training_datasets', metadata,
    Column('dataset_id', Integer, primary_key=True), Column('created_at', DateTime, nullable=False), Column('through_month', String(MONTH), nullable=False),
    Column('sha256', String(64), nullable=False, unique=True), Column('stored_path', String(255), nullable=False))
model_versions = Table('model_versions', metadata,
    Column('version_id', String(64), primary_key=True), Column('label', String(100), nullable=False), Column('kind', String(10), nullable=False),
    Column('created_at', DateTime, nullable=False), CheckConstraint("kind IN ('lstm','baseline')", name='ck_version_kind'))
lstm_versions = Table('lstm_versions', metadata,
    Column('version_id', String(64), ForeignKey('model_versions.version_id'), primary_key=True), Column('dataset_id', Integer, ForeignKey('training_datasets.dataset_id'), nullable=False),
    Column('train_through', String(MONTH), nullable=False), Column('validation_through', String(MONTH), nullable=False), Column('lookback', Integer, nullable=False),
    Column('hidden', Integer, nullable=False), Column('layers', Integer, nullable=False), Column('learning_rate', Double, nullable=False), Column('seed', BigInteger, nullable=False),
    Column('epochs_run', Integer, nullable=False), Column('best_epoch', Integer), Column('artifact_path', String(255)), Column('artifact_sha256', String(64)),
    Column('artifact_removed_at', DateTime))
baseline_versions = Table('baseline_versions', metadata,
    Column('version_id', String(64), ForeignKey('model_versions.version_id'), primary_key=True), Column('measure', String(CODE), ForeignKey('measures.measure'), nullable=False),
    Column('implementation_rev', String(40), nullable=False))
model_features = Table('model_features', metadata,
    Column('version_id', String(64), ForeignKey('lstm_versions.version_id', ondelete='CASCADE'), primary_key=True), Column('position', Integer, primary_key=True),
    Column('series_id', Integer, ForeignKey('market_series.series_id'), nullable=False), Column('mean', Double, nullable=False), Column('sd', Double, nullable=False),
    UniqueConstraint('version_id', 'series_id', name='uq_model_feature'))
evaluations = Table('evaluations', metadata,
    Column('evaluation_id', Integer, primary_key=True), Column('candidate_version_id', String(64), ForeignKey('lstm_versions.version_id'), nullable=False),
    Column('policy_id', Integer, ForeignKey('acceptance_policies.policy_id'), nullable=False), Column('started_at', DateTime, nullable=False), Column('finished_at', DateTime))
test_periods = Table('test_periods', metadata,
    Column('evaluation_id', Integer, ForeignKey('evaluations.evaluation_id', ondelete='CASCADE'), primary_key=True), Column('period_no', Integer, primary_key=True),
    Column('role', String(12), nullable=False), Column('first_month', String(MONTH), nullable=False), Column('last_month', String(MONTH), nullable=False),
    Column('is_downturn', Boolean, nullable=False), CheckConstraint("role IN ('validation','test')", name='ck_period_role'))
evaluation_errors = Table('evaluation_errors', metadata,
    Column('evaluation_id', Integer, primary_key=True), Column('series_id', Integer, ForeignKey('market_series.series_id'), primary_key=True),
    Column('horizon_months', Integer, ForeignKey('horizons.horizon_months'), primary_key=True), Column('period_no', Integer, primary_key=True),
    Column('method_version_id', String(64), ForeignKey('model_versions.version_id'), primary_key=True),
    Column('error', Double, nullable=False), Column('origins', Integer, nullable=False), Column('residual_q90', Double),
    ForeignKeyConstraint(['evaluation_id', 'period_no'], ['test_periods.evaluation_id', 'test_periods.period_no'], ondelete='CASCADE', name='fk_error_period'))
acceptance_checks = Table('acceptance_checks', metadata,
    Column('evaluation_id', Integer, ForeignKey('evaluations.evaluation_id', ondelete='CASCADE'), primary_key=True),
    Column('check_code', String(CODE), ForeignKey('check_types.check_code'), primary_key=True),
    Column('passed', Boolean, nullable=False), Column('detail', Text), Column('checked_at', DateTime, nullable=False))
version_decisions = Table('version_decisions', metadata,
    Column('decision_id', Integer, primary_key=True), Column('version_id', String(64), ForeignKey('lstm_versions.version_id'), nullable=False),
    Column('evaluation_id', Integer, ForeignKey('evaluations.evaluation_id')), Column('decided_by', Integer, ForeignKey('admins.admin_id', ondelete='SET NULL')),
    Column('decision', String(12), nullable=False), Column('decided_at', DateTime, nullable=False), Column('note', Text),
    CheckConstraint("decision IN ('approved','rejected','retired','restored','deleted')", name='ck_decision'))
forecast_runs = Table('forecast_runs', metadata,
    Column('run_id', Integer, primary_key=True), Column('series_id', Integer, ForeignKey('market_series.series_id'), nullable=False),
    Column('version_id', String(64), ForeignKey('model_versions.version_id'), nullable=False), Column('data_date', String(MONTH), nullable=False),
    Column('generated_at', DateTime, nullable=False),
    # Added: the LSTM model these forecasts were made for. A baseline's forecasts made alongside a model, to compare with it, belong to
    # that model; the baseline itself is version_id.
    Column('made_with', String(64), ForeignKey('lstm_versions.version_id', ondelete='CASCADE'), nullable=False),
    UniqueConstraint('series_id', 'version_id', 'made_with', 'data_date', name='uq_forecast_run'))
forecasts = Table('forecasts', metadata,
    Column('run_id', Integer, ForeignKey('forecast_runs.run_id', ondelete='CASCADE'), primary_key=True), Column('target_month', String(MONTH), primary_key=True),
    Column('value', Double, nullable=False), Column('low', Double, nullable=False), Column('high', Double, nullable=False),
    CheckConstraint('low <= value AND value <= high', name='ck_forecast_range'))
forecast_checks = Table('forecast_checks', metadata,
    Column('run_id', Integer, primary_key=True), Column('target_month', String(MONTH), primary_key=True), Column('observed_at', DateTime, primary_key=True),
    Column('actual', Double, nullable=False),
    ForeignKeyConstraint(['run_id', 'target_month'], ['forecasts.run_id', 'forecasts.target_month'], ondelete='CASCADE', name='fk_check_forecast'))

# D3 Administration and Operations
admins = Table('admins', metadata,
    Column('admin_id', Integer, primary_key=True), Column('username', String(64), nullable=False, unique=True), Column('password_hash', String(255), nullable=False),
    Column('password_set_at', DateTime, nullable=False), Column('password_temporary', Boolean, nullable=False), Column('password_expires_at', DateTime),
    Column('setup_completed_at', DateTime), Column('failed_attempts', Integer, nullable=False), Column('locked_until', DateTime),
    Column('created_at', DateTime, nullable=False), Column('removed_at', DateTime))
authenticators = Table('authenticators', metadata,
    Column('admin_id', Integer, ForeignKey('admins.admin_id', ondelete='CASCADE'), primary_key=True), Column('secret_encrypted', Text, nullable=False),
    Column('last_time_step', BigInteger), Column('enrolled_at', DateTime, nullable=False))
recovery_codes = Table('recovery_codes', metadata,
    Column('code_hash', String(64), primary_key=True), Column('admin_id', Integer, ForeignKey('admins.admin_id', ondelete='CASCADE'), nullable=False),
    Column('created_at', DateTime, nullable=False), Column('used_at', DateTime))
admin_sessions = Table('admin_sessions', metadata,
    Column('token_hash', String(64), primary_key=True), Column('admin_id', Integer, ForeignKey('admins.admin_id', ondelete='CASCADE'), nullable=False),
    Column('created_at', DateTime, nullable=False), Column('expires_at', DateTime, nullable=False),
    # Changed from Table 27 (csrf_hash): every admin form carries this token, so it is kept as issued, per session, not hashed.
    Column('csrf_token', String(64), nullable=False))
# Settings: one row each, real columns, split by what they control. Added columns and tables beyond Table 27 are marked.
system_settings = Table('system_settings', metadata,
    Column('settings_id', Integer, primary_key=True, autoincrement=False), Column('refresh_day', Integer, nullable=False), Column('weekly_test_day', Integer, nullable=False),
    Column('weekly_test_time', String(5), nullable=False), Column('gap_limit_months', Integer, nullable=False), Column('email_enabled', Boolean, nullable=False),
    # Added: local time zone for every schedule, the refresh time, and the automatic download and training switches.
    Column('time_zone', String(64), nullable=False), Column('refresh_time', String(5), nullable=False),
    Column('auto_download', Boolean, nullable=False), Column('train_after_new_data', Boolean, nullable=False),
    # Added: how gaps are filled, the held-revision limits, the chosen calculation preset, and the scheduler's last runs.
    Column('gap_method', String(10), nullable=False), Column('revision_share', Double, nullable=False), Column('revision_stock_points', Double, nullable=False),
    Column('calculation_preset', String(20), nullable=False), Column('active_market', String(64)),
    Column('last_checked_at', DateTime), Column('last_trained_at', DateTime), Column('weekly_slot', DateTime), Column('weekly_completed_at', DateTime),
    Column('weekly_exit_code', Integer), Column('weekly_observations', Integer),
    CheckConstraint("gap_method IN ('linear','growth','carry')", name='ck_gap_method'),
    CheckConstraint('settings_id = 1', name='ck_system_settings_one_row'), CheckConstraint('refresh_day BETWEEN 1 AND 28', name='ck_refresh_day'),
    CheckConstraint('weekly_test_day BETWEEN 0 AND 6', name='ck_test_day'), CheckConstraint('gap_limit_months BETWEEN 0 AND 24', name='ck_gap_limit'))
# Added: server protection for background jobs (Settings > Jobs).
job_settings = Table('job_settings', metadata,
    Column('settings_id', Integer, primary_key=True, autoincrement=False), Column('parallel_limit', Integer, nullable=False), Column('memory_ceiling_pct', Integer, nullable=False),
    Column('auto_test', Boolean, nullable=False), Column('next_training_seed', BigInteger, nullable=True), Column('next_seed_from', String(32), nullable=True),
    Column('cleanup_enabled', Boolean, nullable=False), Column('cleanup_keep', Integer, nullable=False),
    Column('cleanup_older_than_days', Integer, nullable=False), Column('cleanup_every_days', Integer, nullable=False), Column('cleanup_last_run', DateTime),
    CheckConstraint('settings_id = 1', name='ck_job_settings_one_row'), CheckConstraint('parallel_limit BETWEEN 1 AND 32', name='ck_parallel_limit'),
    CheckConstraint('memory_ceiling_pct BETWEEN 50 AND 95', name='ck_memory_ceiling'))
# Added: how many years past the last verified data the forecasts run (Settings > Schedules and limits). The report's default is 10.
forecast_settings = Table('forecast_settings', metadata,
    Column('settings_id', Integer, primary_key=True, autoincrement=False), Column('years_past_data', Integer, nullable=False),
    CheckConstraint('settings_id = 1', name='ck_forecast_settings_one_row'), CheckConstraint('years_past_data BETWEEN 1 AND 100', name='ck_years_past_data'))
# Added: what the public site shows (the three colour choices and which version of the site is live).
site_settings = Table('site_settings', metadata,
    Column('settings_id', Integer, primary_key=True, autoincrement=False), Column('public_view', String(12), nullable=False), Column('default_theme', String(12), nullable=False),
    Column('beta_layout', Boolean, nullable=False), Column('title_align', String(6), nullable=False),
    Column('admin_sidebar', String(8), nullable=False, server_default='both'),
    CheckConstraint('settings_id = 1', name='ck_site_settings_one_row'), CheckConstraint("title_align IN ('left','center','right')", name='ck_title_align'),
    CheckConstraint("default_theme IN ('day','night','comfort')", name='ck_default_theme'),
    CheckConstraint("admin_sidebar IN ('both','words','icons')", name='ck_admin_sidebar'))
# Added: each calculation value (closing costs, insurance, mortgage insurance and so on) with its unit, allowed range and default.
calculation_values = Table('calculation_values', metadata,
    Column('name', String(CODE), primary_key=True), Column('category', String(20), nullable=False), Column('label', String(100), nullable=False),
    Column('unit', String(20), nullable=False), Column('value', Double, nullable=False), Column('default_value', Double, nullable=False),
    Column('min_value', Double, nullable=False), Column('max_value', Double, nullable=False),
    CheckConstraint("category IN ('mortgage','va_loan','closing','selling','ownership','renting','investing','checks')", name='ck_calc_category'),
    CheckConstraint('min_value <= value AND value <= max_value AND min_value <= default_value AND default_value <= max_value', name='ck_calc_range'))
# Added: national values by year for the calculation settings that have a public source (property tax, renters insurance).
national_values = Table('national_values', metadata,
    Column('name', String(CODE), ForeignKey('calculation_values.name', ondelete='CASCADE'), primary_key=True), Column('year', Integer, primary_key=True, autoincrement=False),
    Column('value', Double, nullable=False), Column('fetched_at', DateTime, nullable=False),
    CheckConstraint('year BETWEEN 1990 AND 2100', name='ck_national_year'))
# Added: which calculation settings follow a national value: the newest year ('latest') or one year. A setting with no row is typed by hand.
calculation_sources = Table('calculation_sources', metadata,
    Column('name', String(CODE), ForeignKey('calculation_values.name', ondelete='CASCADE'), primary_key=True), Column('source', String(8), nullable=False),
    CheckConstraint("source = 'latest' OR source BETWEEN '1990' AND '2100'", name='ck_calc_source'))
# Added: custom pictures uploaded by an admin. The default pictures stay as files on the server and are used when no custom one is placed.
site_images = Table('site_images', metadata,
    Column('image_id', Integer, primary_key=True), Column('name', String(100), nullable=False), Column('mime_type', String(40), nullable=False),
    Column('width', Integer, nullable=False), Column('height', Integer, nullable=False), Column('data', LargeBinary(16 * 1024 * 1024), nullable=False),
    Column('sha256', String(64), nullable=False, unique=True), Column('uploaded_at', DateTime, nullable=False),
    Column('uploaded_by', Integer, ForeignKey('admins.admin_id', ondelete='SET NULL')),
    Column('alt_text', String(250), nullable=False, server_default=''), Column('archived', Boolean, nullable=False, server_default=text('0')),
    CheckConstraint("mime_type IN ('image/png','image/jpeg','image/webp','image/gif')", name='ck_image_type'), CheckConstraint('width > 0 AND height > 0', name='ck_image_size'))
# Added: chart colors an administrator chose for the light themes (FR-ADM-12). No row means the theme's own color.
chart_colors = Table('chart_colors', metadata,
    Column('role', String(10), primary_key=True), Column('color', String(7), nullable=False),
    CheckConstraint("role IN ('buy','rent')", name='ck_chart_role'), CheckConstraint("color LIKE '#______'", name='ck_chart_color'))
# Added: each page's sections, graphs and picture slots, shown or hidden, in the admin's order. A picture slot may name a custom image.
layout_items = Table('layout_items', metadata,
    Column('page', String(20), primary_key=True), Column('item', String(CODE), primary_key=True), Column('shown', Boolean, nullable=False),
    Column('position', Integer, nullable=False), Column('image_id', Integer, ForeignKey('site_images.image_id', ondelete='SET NULL')),
    UniqueConstraint('page', 'position', name='uq_layout_position'))
# Added: the font for each part of the public header and sidebar.
site_fonts = Table('site_fonts', metadata,
    Column('font_group', String(12), primary_key=True), Column('family', String(12), nullable=False), Column('size', Integer, nullable=False),
    Column('weight', Integer, nullable=False), CheckConstraint('size BETWEEN 10 AND 48 AND weight BETWEEN 100 AND 900', name='ck_font_size'))
# Added: the saved training recipe (Models > Training), one row.
training_settings = Table('training_settings', metadata,
    Column('settings_id', Integer, primary_key=True, autoincrement=False), Column('epochs', Integer, nullable=False), Column('learning_rate', Double, nullable=False),
    Column('hidden', Integer, nullable=False),
    Column('layers', Integer, nullable=False), Column('lookback', Integer, nullable=False), Column('bias', Boolean, nullable=False),
    Column('bias_init', Double, nullable=False), Column('patience', Integer, nullable=False), Column('max_epochs', Integer, nullable=False),
    Column('min_epochs', Integer, nullable=False), Column('checkpoint_recent', Integer, nullable=False), Column('checkpoint_best', Integer, nullable=False),
    Column('recovery_attempts', Integer, nullable=False), Column('recovery_factor', Double, nullable=False), Column('automatic', Boolean, nullable=False),
    Column('output_head', String(12), nullable=False), Column('weight_min', Double, nullable=False), Column('weight_max', Double, nullable=False),
    Column('bias_min', Double, nullable=False), Column('bias_max', Double, nullable=False), Column('optimizer', String(12), nullable=False),
    Column('start_from', String(12), nullable=False, server_default='zero'),
    Column('train_for', String(8), nullable=False, server_default='month'),
    # Starting weights and biases set by hand: random (within the ranges) or set for all, by node or each one; the values themselves as JSON.
    Column('weight_mode', String(6), nullable=False, server_default='random'), Column('weight_scope', String(4), nullable=False, server_default='all'),
    Column('weight_value', Double, nullable=False, server_default='0'), Column('weight_nodes', Text),
    Column('weight_each', Text(16_000_000)),
    Column('bias_mode', String(6), nullable=False, server_default='random'), Column('bias_scope', String(4), nullable=False, server_default='all'),
    Column('bias_value', Double, nullable=False, server_default='0'), Column('bias_nodes', Text),
    Column('bias_each', Text(16_000_000)),
    Column('adam_beta1', Double, nullable=False), Column('adam_beta2', Double, nullable=False), Column('adam_epsilon', Double, nullable=False),
    Column('weight_decay', Double, nullable=False), CheckConstraint('settings_id = 1', name='ck_training_settings_one_row'))
# Added: the extra series chosen as model inputs, in order.
training_inputs = Table('training_inputs', metadata,
    Column('series_id', Integer, ForeignKey('market_series.series_id'), primary_key=True), Column('position', Integer, nullable=False, unique=True))
# Added: the loan terms offered on Compare.
loan_terms = Table('loan_terms', metadata,
    Column('term_years', Integer, primary_key=True, autoincrement=False), CheckConstraint('term_years BETWEEN 5 AND 50 AND MOD(term_years, 5) = 0', name='ck_loan_term'))
# Added: dashboard items an admin has dismissed with their x.
dashboard_dismissals = Table('dashboard_dismissals', metadata,
    Column('admin_id', Integer, ForeignKey('admins.admin_id', ondelete='CASCADE'), primary_key=True), Column('item', String(80), primary_key=True),
    Column('dismissed_at', DateTime, nullable=False))
events = Table('events', metadata,
    Column('event_id', Integer, primary_key=True), Column('occurred_at', DateTime, nullable=False), Column('category', String(CODE), nullable=False),
    Column('description', Text, nullable=False))
# Added: what a visitor sends through Report a problem, with the team's status and private note.
report_categories = Table('report_categories', metadata, Column('category', String(CODE), primary_key=True), Column('label', String(80), nullable=False))
report_statuses = Table('report_statuses', metadata, Column('status', String(20), primary_key=True), Column('label', String(40), nullable=False))
problem_reports = Table('problem_reports', metadata,
    Column('report_id', Integer, primary_key=True), Column('submitted_at', DateTime, nullable=False),
    Column('category', String(CODE), ForeignKey('report_categories.category'), nullable=False), Column('message', Text, nullable=False),
    Column('status', String(20), ForeignKey('report_statuses.status'), nullable=False), Column('team_note', Text),
    Column('updated_at', DateTime), Column('updated_by', Integer, ForeignKey('admins.admin_id', ondelete='SET NULL')))
alerts = Table('alerts', metadata,
    Column('alert_id', Integer, primary_key=True), Column('event_id', Integer, ForeignKey('events.event_id', ondelete='SET NULL')),
    Column('created_at', DateTime, nullable=False), Column('category', String(CODE), nullable=False), Column('message', Text, nullable=False),
    Column('email_status', String(12), nullable=False), Column('cleared_at', DateTime),
    # Added: a problem report's alert points to the report instead of copying its text.
    Column('report_id', Integer, ForeignKey('problem_reports.report_id', ondelete='SET NULL')),
    CheckConstraint("email_status IN ('not_set_up','queued','sent','failed','off')", name='ck_alert_email'))
# Added: Data updates > Sources and rules, a data series an administrator added (FRED series or a CSV file), with the columns picked for its dates and values.
custom_series = Table('custom_series', metadata,
    Column('series_key', String(CODE), primary_key=True), Column('name', String(100), nullable=False), Column('address', String(1024), nullable=False),
    Column('date_column', String(80), nullable=False), Column('value_column', String(80), nullable=False), Column('area', String(80), nullable=False),
    Column('unit', String(20), nullable=False), Column('zero_ok', Boolean, nullable=False), Column('frequency', String(20), nullable=False),
    Column('added_at', DateTime, nullable=False),
    CheckConstraint("frequency IN ('monthly','quarterly','annual','weekly','daily','irregular')", name='ck_custom_frequency'))
# Added: Settings > Notifications, for each kind of event: whether it opens an alert and whether it is emailed. A kind with no row uses its default.
notification_rules = Table('notification_rules', metadata,
    Column('kind', String(CODE), primary_key=True), Column('make_alert', Boolean, nullable=False), Column('send_email', Boolean, nullable=False))
maintenance_notices = Table('maintenance_notices', metadata,
    Column('notice_id', Integer, primary_key=True), Column('created_by', Integer, ForeignKey('admins.admin_id', ondelete='SET NULL')),
    Column('starts_at', DateTime, nullable=False), Column('ends_at', DateTime, nullable=False), Column('message', String(500), nullable=False),
    Column('created_at', DateTime, nullable=False), Column('cancelled_at', DateTime), CheckConstraint('ends_at > starts_at', name='ck_notice_window'))
test_runs = Table('test_runs', metadata,
    Column('test_run_id', Integer, primary_key=True), Column('started_by', Integer, ForeignKey('admins.admin_id', ondelete='SET NULL')),
    Column('kind', String(10), nullable=False), Column('started_at', DateTime, nullable=False), Column('finished_at', DateTime),
    CheckConstraint("kind IN ('startup','weekly','manual')", name='ck_test_kind'))
test_results = Table('test_results', metadata,
    Column('test_run_id', Integer, ForeignKey('test_runs.test_run_id', ondelete='CASCADE'), primary_key=True), Column('test_name', String(255), primary_key=True),
    Column('passed', Boolean, nullable=False), Column('message', Text))
backups = Table('backups', metadata,
    Column('backup_id', Integer, primary_key=True), Column('started_at', DateTime, nullable=False), Column('finished_at', DateTime),
    Column('path', String(255), nullable=False), Column('sha256', String(64)), Column('verified_at', DateTime), Column('offsite_copied_at', DateTime))
restores = Table('restores', metadata,
    Column('restore_id', Integer, primary_key=True), Column('backup_id', Integer, ForeignKey('backups.backup_id'), nullable=False),
    Column('restored_by', Integer, ForeignKey('admins.admin_id', ondelete='SET NULL')), Column('restored_at', DateTime, nullable=False), Column('verified_at', DateTime))

# D4 Anonymous Surveys
survey_responses = Table('survey_responses', metadata,
    Column('response_id', Integer, primary_key=True), Column('answered_at', DateTime, nullable=False), Column('answer', String(10), nullable=False),
    CheckConstraint("answer IN ('yes','no','partly')", name='ck_survey_answer'))

REPORT_TABLES = ('measures', 'horizons', 'regions', 'check_types', 'data_sources', 'market_series', 'data_updates', 'observations',
                 'observation_revisions', 'estimation_methods', 'estimation_rules', 'acceptance_policies', 'policy_limits', 'policy_horizons',
                 'training_datasets', 'model_versions', 'lstm_versions', 'baseline_versions', 'model_features', 'evaluations', 'test_periods',
                 'evaluation_errors', 'acceptance_checks', 'version_decisions', 'forecast_runs', 'forecasts', 'forecast_checks', 'admins',
                 'authenticators', 'recovery_codes', 'admin_sessions', 'system_settings', 'events', 'alerts', 'maintenance_notices', 'test_runs',
                 'test_results', 'backups', 'restores', 'survey_responses')
ADDED_TABLES = ('start_prices', 'minimum_cash', 'job_settings', 'site_settings', 'calculation_values', 'site_images', 'layout_items',
                'dashboard_dismissals', 'report_categories', 'report_statuses', 'problem_reports', 'site_fonts', 'training_settings',
                'training_inputs', 'loan_terms', 'national_values', 'calculation_sources', 'held_backfills', 'forecast_settings', 'chart_colors', 'notification_rules', 'custom_series')

for _table in metadata.tables.values():
    _table.dialect_kwargs.update(mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_0900_ai_ci')
