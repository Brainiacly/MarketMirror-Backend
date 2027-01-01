-- /db/01_database_and_tables.sql
-- Rebuild 1 of 3, DESTRUCTIVE (drops and recreates both databases): run 01, 02 and 03 in order as a MySQL administrator.
-- An existing database is moved with scripts/rebuild_database.py instead, which keeps the accounts and the live model.
CREATE USER IF NOT EXISTS 'marketmirror_app'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;  -- only when missing; a new account shows its password once: copy it into .env
CREATE USER IF NOT EXISTS 'marketmirror_test'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
-- The app account creates missing tables at startup and restores the admin site's backups (views and procedures included).
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, DROP, REFERENCES, INDEX, LOCK TABLES, CREATE VIEW, SHOW VIEW, CREATE ROUTINE, ALTER ROUTINE, EXECUTE, TRIGGER ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
-- The test account is for the automated tests only and must never have rights on the production database.
GRANT ALL PRIVILEGES ON marketmirror_test.* TO 'marketmirror_test'@'127.0.0.1';

-- marketmirror
DROP DATABASE IF EXISTS `marketmirror`;
CREATE DATABASE `marketmirror` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE `marketmirror`;

CREATE TABLE acceptance_policies (
	policy_id INTEGER NOT NULL AUTO_INCREMENT, 
	effective_from DATETIME NOT NULL, 
	note TEXT, 
	must_beat_baseline BOOL NOT NULL, 
	baseline_margin_pct DOUBLE NOT NULL, 
	tolerance_pct DOUBLE NOT NULL, 
	downturn_allowance_pct DOUBLE NOT NULL, 
	PRIMARY KEY (policy_id), 
	CONSTRAINT ck_policy_margins CHECK (baseline_margin_pct >= 0 AND tolerance_pct >= 0 AND downturn_allowance_pct >= 0)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE admins (
	admin_id INTEGER NOT NULL AUTO_INCREMENT, 
	username VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	password_set_at DATETIME NOT NULL, 
	password_temporary BOOL NOT NULL, 
	password_expires_at DATETIME, 
	setup_completed_at DATETIME, 
	failed_attempts INTEGER NOT NULL, 
	locked_until DATETIME, 
	created_at DATETIME NOT NULL, 
	removed_at DATETIME, 
	PRIMARY KEY (admin_id), 
	UNIQUE (username)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE backups (
	backup_id INTEGER NOT NULL AUTO_INCREMENT, 
	started_at DATETIME NOT NULL, 
	finished_at DATETIME, 
	path VARCHAR(255) NOT NULL, 
	sha256 VARCHAR(64), 
	verified_at DATETIME, 
	offsite_copied_at DATETIME, 
	PRIMARY KEY (backup_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE calculation_values (
	name VARCHAR(40) NOT NULL, 
	category VARCHAR(20) NOT NULL, 
	label VARCHAR(100) NOT NULL, 
	unit VARCHAR(20) NOT NULL, 
	value DOUBLE NOT NULL, 
	default_value DOUBLE NOT NULL, 
	min_value DOUBLE NOT NULL, 
	max_value DOUBLE NOT NULL, 
	PRIMARY KEY (name), 
	CONSTRAINT ck_calc_category CHECK (category IN ('mortgage','va_loan','closing','selling','ownership','renting','investing','checks')), 
	CONSTRAINT ck_calc_range CHECK (min_value <= value AND value <= max_value AND min_value <= default_value AND default_value <= max_value)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE chart_colors (
	`role` VARCHAR(10) NOT NULL, 
	color VARCHAR(7) NOT NULL, 
	PRIMARY KEY (`role`), 
	CONSTRAINT ck_chart_role CHECK (role IN ('buy','rent')), 
	CONSTRAINT ck_chart_color CHECK (color LIKE '#______')
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE check_types (
	check_code VARCHAR(40) NOT NULL, 
	description VARCHAR(255) NOT NULL, 
	mandatory BOOL NOT NULL, 
	PRIMARY KEY (check_code)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE custom_series (
	series_key VARCHAR(40) NOT NULL, 
	name VARCHAR(100) NOT NULL, 
	address VARCHAR(1024) NOT NULL, 
	date_column VARCHAR(80) NOT NULL, 
	value_column VARCHAR(80) NOT NULL, 
	area VARCHAR(80) NOT NULL, 
	unit VARCHAR(20) NOT NULL, 
	zero_ok BOOL NOT NULL, 
	frequency VARCHAR(20) NOT NULL, 
	added_at DATETIME NOT NULL, 
	PRIMARY KEY (series_key), 
	CONSTRAINT ck_custom_frequency CHECK (frequency IN ('monthly','quarterly','annual','weekly','daily','irregular'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE data_sources (
	source_id VARCHAR(40) NOT NULL, 
	name VARCHAR(100) NOT NULL, 
	publisher VARCHAR(100) NOT NULL, 
	url VARCHAR(1024) NOT NULL, 
	frequency VARCHAR(20) NOT NULL, 
	PRIMARY KEY (source_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE estimation_methods (
	method_id INTEGER NOT NULL AUTO_INCREMENT, 
	name VARCHAR(80) NOT NULL, 
	description TEXT NOT NULL, 
	requires_validation BOOL NOT NULL, 
	validated_on VARCHAR(7), 
	PRIMARY KEY (method_id), 
	UNIQUE (name)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE events (
	event_id INTEGER NOT NULL AUTO_INCREMENT, 
	occurred_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	description TEXT NOT NULL, 
	PRIMARY KEY (event_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecast_settings (
	settings_id INTEGER NOT NULL, 
	years_past_data INTEGER NOT NULL, 
	PRIMARY KEY (settings_id), 
	CONSTRAINT ck_forecast_settings_one_row CHECK (settings_id = 1), 
	CONSTRAINT ck_years_past_data CHECK (years_past_data BETWEEN 1 AND 100)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE horizons (
	horizon_months INTEGER NOT NULL, 
	PRIMARY KEY (horizon_months), 
	CONSTRAINT ck_horizon_positive CHECK (horizon_months > 0)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE job_settings (
	settings_id INTEGER NOT NULL, 
	parallel_limit INTEGER NOT NULL, 
	memory_ceiling_pct INTEGER NOT NULL, 
	auto_test BOOL NOT NULL, 
	next_training_seed BIGINT, 
	next_seed_from VARCHAR(32), 
	cleanup_enabled BOOL NOT NULL, 
	cleanup_keep INTEGER NOT NULL, 
	cleanup_older_than_days INTEGER NOT NULL, 
	cleanup_every_days INTEGER NOT NULL, 
	cleanup_last_run DATETIME, 
	PRIMARY KEY (settings_id), 
	CONSTRAINT ck_job_settings_one_row CHECK (settings_id = 1), 
	CONSTRAINT ck_parallel_limit CHECK (parallel_limit BETWEEN 1 AND 32), 
	CONSTRAINT ck_memory_ceiling CHECK (memory_ceiling_pct BETWEEN 50 AND 95)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE loan_terms (
	term_years INTEGER NOT NULL, 
	PRIMARY KEY (term_years), 
	CONSTRAINT ck_loan_term CHECK (term_years BETWEEN 5 AND 50 AND MOD(term_years, 5) = 0)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE measures (
	measure VARCHAR(40) NOT NULL, 
	label VARCHAR(80) NOT NULL, 
	unit VARCHAR(20) NOT NULL, 
	error_metric VARCHAR(40) NOT NULL, 
	baseline_method VARCHAR(80) NOT NULL, 
	PRIMARY KEY (measure)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE model_versions (
	version_id VARCHAR(64) NOT NULL, 
	label VARCHAR(100) NOT NULL, 
	kind VARCHAR(10) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (version_id), 
	CONSTRAINT ck_version_kind CHECK (kind IN ('lstm','baseline'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE notification_rules (
	kind VARCHAR(40) NOT NULL, 
	make_alert BOOL NOT NULL, 
	send_email BOOL NOT NULL, 
	PRIMARY KEY (kind)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE regions (
	region_id INTEGER NOT NULL AUTO_INCREMENT, 
	name VARCHAR(100) NOT NULL, 
	state VARCHAR(2), 
	kind VARCHAR(20) NOT NULL, 
	PRIMARY KEY (region_id), 
	CONSTRAINT uq_region UNIQUE (name, state, kind)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE report_categories (
	category VARCHAR(40) NOT NULL, 
	label VARCHAR(80) NOT NULL, 
	PRIMARY KEY (category)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE report_statuses (
	status VARCHAR(20) NOT NULL, 
	label VARCHAR(40) NOT NULL, 
	PRIMARY KEY (status)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE site_fonts (
	font_group VARCHAR(12) NOT NULL, 
	family VARCHAR(12) NOT NULL, 
	size INTEGER NOT NULL, 
	weight INTEGER NOT NULL, 
	PRIMARY KEY (font_group), 
	CONSTRAINT ck_font_size CHECK (size BETWEEN 10 AND 48 AND weight BETWEEN 100 AND 900)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE site_settings (
	settings_id INTEGER NOT NULL, 
	public_view VARCHAR(12) NOT NULL, 
	default_theme VARCHAR(12) NOT NULL, 
	beta_layout BOOL NOT NULL, 
	title_align VARCHAR(6) NOT NULL, 
	admin_sidebar VARCHAR(8) NOT NULL DEFAULT 'both', 
	PRIMARY KEY (settings_id), 
	CONSTRAINT ck_site_settings_one_row CHECK (settings_id = 1), 
	CONSTRAINT ck_title_align CHECK (title_align IN ('left','center','right')), 
	CONSTRAINT ck_default_theme CHECK (default_theme IN ('day','night','comfort')), 
	CONSTRAINT ck_admin_sidebar CHECK (admin_sidebar IN ('both','words','icons'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE survey_responses (
	response_id INTEGER NOT NULL AUTO_INCREMENT, 
	answered_at DATETIME NOT NULL, 
	answer VARCHAR(10) NOT NULL, 
	PRIMARY KEY (response_id), 
	CONSTRAINT ck_survey_answer CHECK (answer IN ('yes','no','partly'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE system_settings (
	settings_id INTEGER NOT NULL, 
	refresh_day INTEGER NOT NULL, 
	weekly_test_day INTEGER NOT NULL, 
	weekly_test_time VARCHAR(5) NOT NULL, 
	gap_limit_months INTEGER NOT NULL, 
	email_enabled BOOL NOT NULL, 
	time_zone VARCHAR(64) NOT NULL, 
	refresh_time VARCHAR(5) NOT NULL, 
	auto_download BOOL NOT NULL, 
	train_after_new_data BOOL NOT NULL, 
	gap_method VARCHAR(10) NOT NULL, 
	revision_share DOUBLE NOT NULL, 
	revision_stock_points DOUBLE NOT NULL, 
	calculation_preset VARCHAR(20) NOT NULL, 
	active_market VARCHAR(64), 
	last_checked_at DATETIME, 
	last_trained_at DATETIME, 
	weekly_slot DATETIME, 
	weekly_completed_at DATETIME, 
	weekly_exit_code INTEGER, 
	weekly_observations INTEGER, 
	PRIMARY KEY (settings_id), 
	CONSTRAINT ck_gap_method CHECK (gap_method IN ('linear','growth','carry')), 
	CONSTRAINT ck_system_settings_one_row CHECK (settings_id = 1), 
	CONSTRAINT ck_refresh_day CHECK (refresh_day BETWEEN 1 AND 28), 
	CONSTRAINT ck_test_day CHECK (weekly_test_day BETWEEN 0 AND 6), 
	CONSTRAINT ck_gap_limit CHECK (gap_limit_months BETWEEN 0 AND 24)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE training_datasets (
	dataset_id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	through_month VARCHAR(7) NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	stored_path VARCHAR(255) NOT NULL, 
	PRIMARY KEY (dataset_id), 
	UNIQUE (sha256)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE training_settings (
	settings_id INTEGER NOT NULL, 
	epochs INTEGER NOT NULL, 
	learning_rate DOUBLE NOT NULL, 
	hidden INTEGER NOT NULL, 
	layers INTEGER NOT NULL, 
	lookback INTEGER NOT NULL, 
	bias BOOL NOT NULL, 
	bias_init DOUBLE NOT NULL, 
	patience INTEGER NOT NULL, 
	max_epochs INTEGER NOT NULL, 
	min_epochs INTEGER NOT NULL, 
	checkpoint_recent INTEGER NOT NULL, 
	checkpoint_best INTEGER NOT NULL, 
	recovery_attempts INTEGER NOT NULL, 
	recovery_factor DOUBLE NOT NULL, 
	automatic BOOL NOT NULL, 
	output_head VARCHAR(12) NOT NULL, 
	weight_min DOUBLE NOT NULL, 
	weight_max DOUBLE NOT NULL, 
	bias_min DOUBLE NOT NULL, 
	bias_max DOUBLE NOT NULL, 
	optimizer VARCHAR(12) NOT NULL, 
	start_from VARCHAR(12) NOT NULL DEFAULT 'zero', 
	train_for VARCHAR(8) NOT NULL DEFAULT 'month', 
	weight_mode VARCHAR(6) NOT NULL DEFAULT 'random', 
	weight_scope VARCHAR(4) NOT NULL DEFAULT 'all', 
	weight_value DOUBLE NOT NULL DEFAULT '0', 
	weight_nodes TEXT, 
	weight_each TEXT(16000000), 
	bias_mode VARCHAR(6) NOT NULL DEFAULT 'random', 
	bias_scope VARCHAR(4) NOT NULL DEFAULT 'all', 
	bias_value DOUBLE NOT NULL DEFAULT '0', 
	bias_nodes TEXT, 
	bias_each TEXT(16000000), 
	adam_beta1 DOUBLE NOT NULL, 
	adam_beta2 DOUBLE NOT NULL, 
	adam_epsilon DOUBLE NOT NULL, 
	weight_decay DOUBLE NOT NULL, 
	PRIMARY KEY (settings_id), 
	CONSTRAINT ck_training_settings_one_row CHECK (settings_id = 1)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE admin_sessions (
	token_hash VARCHAR(64) NOT NULL, 
	admin_id INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	expires_at DATETIME NOT NULL, 
	csrf_token VARCHAR(64) NOT NULL, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(admin_id) REFERENCES admins (admin_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE authenticators (
	admin_id INTEGER NOT NULL, 
	secret_encrypted TEXT NOT NULL, 
	last_time_step BIGINT, 
	enrolled_at DATETIME NOT NULL, 
	PRIMARY KEY (admin_id), 
	FOREIGN KEY(admin_id) REFERENCES admins (admin_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE baseline_versions (
	version_id VARCHAR(64) NOT NULL, 
	measure VARCHAR(40) NOT NULL, 
	implementation_rev VARCHAR(40) NOT NULL, 
	PRIMARY KEY (version_id), 
	FOREIGN KEY(version_id) REFERENCES model_versions (version_id), 
	FOREIGN KEY(measure) REFERENCES measures (measure)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE calculation_sources (
	name VARCHAR(40) NOT NULL, 
	source VARCHAR(8) NOT NULL, 
	PRIMARY KEY (name), 
	CONSTRAINT ck_calc_source CHECK (source = 'latest' OR source BETWEEN '1990' AND '2100'), 
	FOREIGN KEY(name) REFERENCES calculation_values (name) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE dashboard_dismissals (
	admin_id INTEGER NOT NULL, 
	item VARCHAR(80) NOT NULL, 
	dismissed_at DATETIME NOT NULL, 
	PRIMARY KEY (admin_id, item), 
	FOREIGN KEY(admin_id) REFERENCES admins (admin_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE data_updates (
	update_id INTEGER NOT NULL AUTO_INCREMENT, 
	backup_id INTEGER, 
	source_id VARCHAR(40) NOT NULL, 
	checked_at DATETIME NOT NULL, 
	result VARCHAR(20) NOT NULL, 
	retrieved_at DATETIME, 
	file_path VARCHAR(255), 
	file_sha256 VARCHAR(64), 
	loaded_at DATETIME, 
	message TEXT, 
	PRIMARY KEY (update_id), 
	CONSTRAINT ck_update_result CHECK (result IN ('loaded','unchanged','failed','held')), 
	FOREIGN KEY(backup_id) REFERENCES backups (backup_id) ON DELETE SET NULL, 
	FOREIGN KEY(source_id) REFERENCES data_sources (source_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE lstm_versions (
	version_id VARCHAR(64) NOT NULL, 
	dataset_id INTEGER NOT NULL, 
	train_through VARCHAR(7) NOT NULL, 
	validation_through VARCHAR(7) NOT NULL, 
	lookback INTEGER NOT NULL, 
	hidden INTEGER NOT NULL, 
	layers INTEGER NOT NULL, 
	learning_rate DOUBLE NOT NULL, 
	seed BIGINT NOT NULL, 
	epochs_run INTEGER NOT NULL, 
	best_epoch INTEGER, 
	artifact_path VARCHAR(255), 
	artifact_sha256 VARCHAR(64), 
	artifact_removed_at DATETIME, 
	PRIMARY KEY (version_id), 
	FOREIGN KEY(version_id) REFERENCES model_versions (version_id), 
	FOREIGN KEY(dataset_id) REFERENCES training_datasets (dataset_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE maintenance_notices (
	notice_id INTEGER NOT NULL AUTO_INCREMENT, 
	created_by INTEGER, 
	starts_at DATETIME NOT NULL, 
	ends_at DATETIME NOT NULL, 
	message VARCHAR(500) NOT NULL, 
	created_at DATETIME NOT NULL, 
	cancelled_at DATETIME, 
	PRIMARY KEY (notice_id), 
	CONSTRAINT ck_notice_window CHECK (ends_at > starts_at), 
	FOREIGN KEY(created_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_series (
	series_id INTEGER NOT NULL AUTO_INCREMENT, 
	measure VARCHAR(40) NOT NULL, 
	region_id INTEGER NOT NULL, 
	source_id VARCHAR(40) NOT NULL, 
	code VARCHAR(40) NOT NULL, 
	price_level VARCHAR(10), 
	PRIMARY KEY (series_id), 
	CONSTRAINT ck_series_price_level CHECK (price_level IS NULL OR price_level IN ('lower','middle','upper')), 
	FOREIGN KEY(measure) REFERENCES measures (measure), 
	FOREIGN KEY(region_id) REFERENCES regions (region_id), 
	FOREIGN KEY(source_id) REFERENCES data_sources (source_id), 
	UNIQUE (code)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE national_values (
	name VARCHAR(40) NOT NULL, 
	year INTEGER NOT NULL, 
	value DOUBLE NOT NULL, 
	fetched_at DATETIME NOT NULL, 
	PRIMARY KEY (name, year), 
	CONSTRAINT ck_national_year CHECK (year BETWEEN 1990 AND 2100), 
	FOREIGN KEY(name) REFERENCES calculation_values (name) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE policy_horizons (
	policy_id INTEGER NOT NULL, 
	horizon_months INTEGER NOT NULL, 
	PRIMARY KEY (policy_id, horizon_months), 
	FOREIGN KEY(policy_id) REFERENCES acceptance_policies (policy_id), 
	FOREIGN KEY(horizon_months) REFERENCES horizons (horizon_months)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE problem_reports (
	report_id INTEGER NOT NULL AUTO_INCREMENT, 
	submitted_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	message TEXT NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	team_note TEXT, 
	updated_at DATETIME, 
	updated_by INTEGER, 
	PRIMARY KEY (report_id), 
	FOREIGN KEY(category) REFERENCES report_categories (category), 
	FOREIGN KEY(status) REFERENCES report_statuses (status), 
	FOREIGN KEY(updated_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE recovery_codes (
	code_hash VARCHAR(64) NOT NULL, 
	admin_id INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	used_at DATETIME, 
	PRIMARY KEY (code_hash), 
	FOREIGN KEY(admin_id) REFERENCES admins (admin_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE restores (
	restore_id INTEGER NOT NULL AUTO_INCREMENT, 
	backup_id INTEGER NOT NULL, 
	restored_by INTEGER, 
	restored_at DATETIME NOT NULL, 
	verified_at DATETIME, 
	PRIMARY KEY (restore_id), 
	FOREIGN KEY(backup_id) REFERENCES backups (backup_id), 
	FOREIGN KEY(restored_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE site_images (
	image_id INTEGER NOT NULL AUTO_INCREMENT, 
	name VARCHAR(100) NOT NULL, 
	mime_type VARCHAR(40) NOT NULL, 
	width INTEGER NOT NULL, 
	height INTEGER NOT NULL, 
	data BLOB(16777216) NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	uploaded_at DATETIME NOT NULL, 
	uploaded_by INTEGER, 
	alt_text VARCHAR(250) NOT NULL DEFAULT '', 
	archived BOOL NOT NULL DEFAULT 0, 
	PRIMARY KEY (image_id), 
	CONSTRAINT ck_image_type CHECK (mime_type IN ('image/png','image/jpeg','image/webp','image/gif')), 
	CONSTRAINT ck_image_size CHECK (width > 0 AND height > 0), 
	UNIQUE (sha256), 
	FOREIGN KEY(uploaded_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE test_runs (
	test_run_id INTEGER NOT NULL AUTO_INCREMENT, 
	started_by INTEGER, 
	kind VARCHAR(10) NOT NULL, 
	started_at DATETIME NOT NULL, 
	finished_at DATETIME, 
	PRIMARY KEY (test_run_id), 
	CONSTRAINT ck_test_kind CHECK (kind IN ('startup','weekly','manual')), 
	FOREIGN KEY(started_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE alerts (
	alert_id INTEGER NOT NULL AUTO_INCREMENT, 
	event_id INTEGER, 
	created_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	message TEXT NOT NULL, 
	email_status VARCHAR(12) NOT NULL, 
	cleared_at DATETIME, 
	report_id INTEGER, 
	PRIMARY KEY (alert_id), 
	CONSTRAINT ck_alert_email CHECK (email_status IN ('not_set_up','queued','sent','failed','off')), 
	FOREIGN KEY(event_id) REFERENCES events (event_id) ON DELETE SET NULL, 
	FOREIGN KEY(report_id) REFERENCES problem_reports (report_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE estimation_rules (
	series_id INTEGER NOT NULL, 
	method_id INTEGER NOT NULL, 
	input_series_id INTEGER, 
	PRIMARY KEY (series_id, method_id), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	FOREIGN KEY(method_id) REFERENCES estimation_methods (method_id), 
	FOREIGN KEY(input_series_id) REFERENCES market_series (series_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE evaluations (
	evaluation_id INTEGER NOT NULL AUTO_INCREMENT, 
	candidate_version_id VARCHAR(64) NOT NULL, 
	policy_id INTEGER NOT NULL, 
	started_at DATETIME NOT NULL, 
	finished_at DATETIME, 
	PRIMARY KEY (evaluation_id), 
	FOREIGN KEY(candidate_version_id) REFERENCES lstm_versions (version_id), 
	FOREIGN KEY(policy_id) REFERENCES acceptance_policies (policy_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecast_runs (
	run_id INTEGER NOT NULL AUTO_INCREMENT, 
	series_id INTEGER NOT NULL, 
	version_id VARCHAR(64) NOT NULL, 
	data_date VARCHAR(7) NOT NULL, 
	generated_at DATETIME NOT NULL, 
	made_with VARCHAR(64) NOT NULL, 
	PRIMARY KEY (run_id), 
	CONSTRAINT uq_forecast_run UNIQUE (series_id, version_id, made_with, data_date), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	FOREIGN KEY(version_id) REFERENCES model_versions (version_id), 
	FOREIGN KEY(made_with) REFERENCES lstm_versions (version_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE held_backfills (
	backfill_id INTEGER NOT NULL AUTO_INCREMENT, 
	series_id INTEGER NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	update_id INTEGER, 
	detected_at DATETIME NOT NULL, 
	outcome VARCHAR(10) NOT NULL, 
	decided_at DATETIME, 
	decided_by INTEGER, 
	reason VARCHAR(250) NOT NULL DEFAULT '', 
	PRIMARY KEY (backfill_id), 
	CONSTRAINT ck_backfill_outcome CHECK (outcome IN ('pending','accepted','rejected')), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id) ON DELETE CASCADE, 
	FOREIGN KEY(update_id) REFERENCES data_updates (update_id) ON DELETE SET NULL, 
	FOREIGN KEY(decided_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE layout_items (
	page VARCHAR(20) NOT NULL, 
	item VARCHAR(40) NOT NULL, 
	shown BOOL NOT NULL, 
	position INTEGER NOT NULL, 
	image_id INTEGER, 
	PRIMARY KEY (page, item), 
	CONSTRAINT uq_layout_position UNIQUE (page, position), 
	FOREIGN KEY(image_id) REFERENCES site_images (image_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE model_features (
	version_id VARCHAR(64) NOT NULL, 
	position INTEGER NOT NULL, 
	series_id INTEGER NOT NULL, 
	mean DOUBLE NOT NULL, 
	sd DOUBLE NOT NULL, 
	PRIMARY KEY (version_id, position), 
	CONSTRAINT uq_model_feature UNIQUE (version_id, series_id), 
	FOREIGN KEY(version_id) REFERENCES lstm_versions (version_id) ON DELETE CASCADE, 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE observations (
	series_id INTEGER NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	update_id INTEGER NOT NULL, 
	value DOUBLE NOT NULL, 
	PRIMARY KEY (series_id, month), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	FOREIGN KEY(update_id) REFERENCES data_updates (update_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE policy_limits (
	policy_id INTEGER NOT NULL, 
	measure VARCHAR(40) NOT NULL, 
	horizon_months INTEGER NOT NULL, 
	max_error DOUBLE NOT NULL, 
	min_verified_months INTEGER, 
	PRIMARY KEY (policy_id, measure, horizon_months), 
	CONSTRAINT fk_limit_horizon FOREIGN KEY(policy_id, horizon_months) REFERENCES policy_horizons (policy_id, horizon_months), 
	CONSTRAINT ck_limit_positive CHECK (max_error > 0), 
	FOREIGN KEY(measure) REFERENCES measures (measure)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE start_prices (
	series_id INTEGER NOT NULL, 
	start_year INTEGER NOT NULL, 
	update_id INTEGER NOT NULL, 
	home_price DOUBLE NOT NULL, 
	price_kind VARCHAR(12) NOT NULL, 
	closing_costs DOUBLE NOT NULL, 
	PRIMARY KEY (series_id, start_year), 
	CONSTRAINT ck_start_price_kind CHECK (price_kind IN ('published','estimated','forecast')), 
	CONSTRAINT ck_start_price_amounts CHECK (home_price > 0 AND closing_costs >= 0), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	FOREIGN KEY(update_id) REFERENCES data_updates (update_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE test_results (
	test_run_id INTEGER NOT NULL, 
	test_name VARCHAR(255) NOT NULL, 
	passed BOOL NOT NULL, 
	message TEXT, 
	PRIMARY KEY (test_run_id, test_name), 
	FOREIGN KEY(test_run_id) REFERENCES test_runs (test_run_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE training_inputs (
	series_id INTEGER NOT NULL, 
	position INTEGER NOT NULL, 
	PRIMARY KEY (series_id), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	UNIQUE (position)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE acceptance_checks (
	evaluation_id INTEGER NOT NULL, 
	check_code VARCHAR(40) NOT NULL, 
	passed BOOL NOT NULL, 
	detail TEXT, 
	checked_at DATETIME NOT NULL, 
	PRIMARY KEY (evaluation_id, check_code), 
	FOREIGN KEY(evaluation_id) REFERENCES evaluations (evaluation_id) ON DELETE CASCADE, 
	FOREIGN KEY(check_code) REFERENCES check_types (check_code)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecasts (
	run_id INTEGER NOT NULL, 
	target_month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	low DOUBLE NOT NULL, 
	high DOUBLE NOT NULL, 
	PRIMARY KEY (run_id, target_month), 
	CONSTRAINT ck_forecast_range CHECK (low <= value AND value <= high), 
	FOREIGN KEY(run_id) REFERENCES forecast_runs (run_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE minimum_cash (
	series_id INTEGER NOT NULL, 
	start_year INTEGER NOT NULL, 
	loan_type VARCHAR(12) NOT NULL, 
	down_payment DOUBLE NOT NULL, 
	PRIMARY KEY (series_id, start_year, loan_type), 
	CONSTRAINT fk_minimum_cash_start FOREIGN KEY(series_id, start_year) REFERENCES start_prices (series_id, start_year) ON DELETE CASCADE, 
	CONSTRAINT ck_minimum_cash_loan CHECK (loan_type IN ('conventional','fha','va')), 
	CONSTRAINT ck_minimum_cash_down CHECK (down_payment >= 0)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE observation_revisions (
	revision_id INTEGER NOT NULL AUTO_INCREMENT, 
	series_id INTEGER NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	update_id INTEGER NOT NULL, 
	old_value DOUBLE NOT NULL, 
	new_value DOUBLE NOT NULL, 
	detected_at DATETIME NOT NULL, 
	outcome VARCHAR(10) NOT NULL, 
	decided_at DATETIME, 
	decided_by INTEGER, 
	PRIMARY KEY (revision_id), 
	CONSTRAINT fk_revision_observation FOREIGN KEY(series_id, month) REFERENCES observations (series_id, month) ON DELETE CASCADE, 
	CONSTRAINT ck_revision_outcome CHECK (outcome IN ('pending','accepted','rejected')), 
	FOREIGN KEY(update_id) REFERENCES data_updates (update_id), 
	FOREIGN KEY(decided_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE test_periods (
	evaluation_id INTEGER NOT NULL, 
	period_no INTEGER NOT NULL, 
	`role` VARCHAR(12) NOT NULL, 
	first_month VARCHAR(7) NOT NULL, 
	last_month VARCHAR(7) NOT NULL, 
	is_downturn BOOL NOT NULL, 
	PRIMARY KEY (evaluation_id, period_no), 
	CONSTRAINT ck_period_role CHECK (role IN ('validation','test')), 
	FOREIGN KEY(evaluation_id) REFERENCES evaluations (evaluation_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE version_decisions (
	decision_id INTEGER NOT NULL AUTO_INCREMENT, 
	version_id VARCHAR(64) NOT NULL, 
	evaluation_id INTEGER, 
	decided_by INTEGER, 
	decision VARCHAR(12) NOT NULL, 
	decided_at DATETIME NOT NULL, 
	note TEXT, 
	PRIMARY KEY (decision_id), 
	CONSTRAINT ck_decision CHECK (decision IN ('approved','rejected','retired','restored','deleted')), 
	FOREIGN KEY(version_id) REFERENCES lstm_versions (version_id), 
	FOREIGN KEY(evaluation_id) REFERENCES evaluations (evaluation_id), 
	FOREIGN KEY(decided_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE evaluation_errors (
	evaluation_id INTEGER NOT NULL, 
	series_id INTEGER NOT NULL, 
	horizon_months INTEGER NOT NULL, 
	period_no INTEGER NOT NULL, 
	method_version_id VARCHAR(64) NOT NULL, 
	error DOUBLE NOT NULL, 
	origins INTEGER NOT NULL, 
	residual_q90 DOUBLE, 
	PRIMARY KEY (evaluation_id, series_id, horizon_months, period_no, method_version_id), 
	CONSTRAINT fk_error_period FOREIGN KEY(evaluation_id, period_no) REFERENCES test_periods (evaluation_id, period_no) ON DELETE CASCADE, 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	FOREIGN KEY(horizon_months) REFERENCES horizons (horizon_months), 
	FOREIGN KEY(method_version_id) REFERENCES model_versions (version_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecast_checks (
	run_id INTEGER NOT NULL, 
	target_month VARCHAR(7) NOT NULL, 
	observed_at DATETIME NOT NULL, 
	actual DOUBLE NOT NULL, 
	PRIMARY KEY (run_id, target_month, observed_at), 
	CONSTRAINT fk_check_forecast FOREIGN KEY(run_id, target_month) REFERENCES forecasts (run_id, target_month) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

-- marketmirror_test
DROP DATABASE IF EXISTS `marketmirror_test`;
CREATE DATABASE `marketmirror_test` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE `marketmirror_test`;

CREATE TABLE acceptance_policies (
	policy_id INTEGER NOT NULL AUTO_INCREMENT, 
	effective_from DATETIME NOT NULL, 
	note TEXT, 
	must_beat_baseline BOOL NOT NULL, 
	baseline_margin_pct DOUBLE NOT NULL, 
	tolerance_pct DOUBLE NOT NULL, 
	downturn_allowance_pct DOUBLE NOT NULL, 
	PRIMARY KEY (policy_id), 
	CONSTRAINT ck_policy_margins CHECK (baseline_margin_pct >= 0 AND tolerance_pct >= 0 AND downturn_allowance_pct >= 0)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE admins (
	admin_id INTEGER NOT NULL AUTO_INCREMENT, 
	username VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	password_set_at DATETIME NOT NULL, 
	password_temporary BOOL NOT NULL, 
	password_expires_at DATETIME, 
	setup_completed_at DATETIME, 
	failed_attempts INTEGER NOT NULL, 
	locked_until DATETIME, 
	created_at DATETIME NOT NULL, 
	removed_at DATETIME, 
	PRIMARY KEY (admin_id), 
	UNIQUE (username)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE backups (
	backup_id INTEGER NOT NULL AUTO_INCREMENT, 
	started_at DATETIME NOT NULL, 
	finished_at DATETIME, 
	path VARCHAR(255) NOT NULL, 
	sha256 VARCHAR(64), 
	verified_at DATETIME, 
	offsite_copied_at DATETIME, 
	PRIMARY KEY (backup_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE calculation_values (
	name VARCHAR(40) NOT NULL, 
	category VARCHAR(20) NOT NULL, 
	label VARCHAR(100) NOT NULL, 
	unit VARCHAR(20) NOT NULL, 
	value DOUBLE NOT NULL, 
	default_value DOUBLE NOT NULL, 
	min_value DOUBLE NOT NULL, 
	max_value DOUBLE NOT NULL, 
	PRIMARY KEY (name), 
	CONSTRAINT ck_calc_category CHECK (category IN ('mortgage','va_loan','closing','selling','ownership','renting','investing','checks')), 
	CONSTRAINT ck_calc_range CHECK (min_value <= value AND value <= max_value AND min_value <= default_value AND default_value <= max_value)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE chart_colors (
	`role` VARCHAR(10) NOT NULL, 
	color VARCHAR(7) NOT NULL, 
	PRIMARY KEY (`role`), 
	CONSTRAINT ck_chart_role CHECK (role IN ('buy','rent')), 
	CONSTRAINT ck_chart_color CHECK (color LIKE '#______')
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE check_types (
	check_code VARCHAR(40) NOT NULL, 
	description VARCHAR(255) NOT NULL, 
	mandatory BOOL NOT NULL, 
	PRIMARY KEY (check_code)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE custom_series (
	series_key VARCHAR(40) NOT NULL, 
	name VARCHAR(100) NOT NULL, 
	address VARCHAR(1024) NOT NULL, 
	date_column VARCHAR(80) NOT NULL, 
	value_column VARCHAR(80) NOT NULL, 
	area VARCHAR(80) NOT NULL, 
	unit VARCHAR(20) NOT NULL, 
	zero_ok BOOL NOT NULL, 
	frequency VARCHAR(20) NOT NULL, 
	added_at DATETIME NOT NULL, 
	PRIMARY KEY (series_key), 
	CONSTRAINT ck_custom_frequency CHECK (frequency IN ('monthly','quarterly','annual','weekly','daily','irregular'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE data_sources (
	source_id VARCHAR(40) NOT NULL, 
	name VARCHAR(100) NOT NULL, 
	publisher VARCHAR(100) NOT NULL, 
	url VARCHAR(1024) NOT NULL, 
	frequency VARCHAR(20) NOT NULL, 
	PRIMARY KEY (source_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE estimation_methods (
	method_id INTEGER NOT NULL AUTO_INCREMENT, 
	name VARCHAR(80) NOT NULL, 
	description TEXT NOT NULL, 
	requires_validation BOOL NOT NULL, 
	validated_on VARCHAR(7), 
	PRIMARY KEY (method_id), 
	UNIQUE (name)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE events (
	event_id INTEGER NOT NULL AUTO_INCREMENT, 
	occurred_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	description TEXT NOT NULL, 
	PRIMARY KEY (event_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecast_settings (
	settings_id INTEGER NOT NULL, 
	years_past_data INTEGER NOT NULL, 
	PRIMARY KEY (settings_id), 
	CONSTRAINT ck_forecast_settings_one_row CHECK (settings_id = 1), 
	CONSTRAINT ck_years_past_data CHECK (years_past_data BETWEEN 1 AND 100)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE horizons (
	horizon_months INTEGER NOT NULL, 
	PRIMARY KEY (horizon_months), 
	CONSTRAINT ck_horizon_positive CHECK (horizon_months > 0)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE job_settings (
	settings_id INTEGER NOT NULL, 
	parallel_limit INTEGER NOT NULL, 
	memory_ceiling_pct INTEGER NOT NULL, 
	auto_test BOOL NOT NULL, 
	next_training_seed BIGINT, 
	next_seed_from VARCHAR(32), 
	cleanup_enabled BOOL NOT NULL, 
	cleanup_keep INTEGER NOT NULL, 
	cleanup_older_than_days INTEGER NOT NULL, 
	cleanup_every_days INTEGER NOT NULL, 
	cleanup_last_run DATETIME, 
	PRIMARY KEY (settings_id), 
	CONSTRAINT ck_job_settings_one_row CHECK (settings_id = 1), 
	CONSTRAINT ck_parallel_limit CHECK (parallel_limit BETWEEN 1 AND 32), 
	CONSTRAINT ck_memory_ceiling CHECK (memory_ceiling_pct BETWEEN 50 AND 95)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE loan_terms (
	term_years INTEGER NOT NULL, 
	PRIMARY KEY (term_years), 
	CONSTRAINT ck_loan_term CHECK (term_years BETWEEN 5 AND 50 AND MOD(term_years, 5) = 0)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE measures (
	measure VARCHAR(40) NOT NULL, 
	label VARCHAR(80) NOT NULL, 
	unit VARCHAR(20) NOT NULL, 
	error_metric VARCHAR(40) NOT NULL, 
	baseline_method VARCHAR(80) NOT NULL, 
	PRIMARY KEY (measure)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE model_versions (
	version_id VARCHAR(64) NOT NULL, 
	label VARCHAR(100) NOT NULL, 
	kind VARCHAR(10) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (version_id), 
	CONSTRAINT ck_version_kind CHECK (kind IN ('lstm','baseline'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE notification_rules (
	kind VARCHAR(40) NOT NULL, 
	make_alert BOOL NOT NULL, 
	send_email BOOL NOT NULL, 
	PRIMARY KEY (kind)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE regions (
	region_id INTEGER NOT NULL AUTO_INCREMENT, 
	name VARCHAR(100) NOT NULL, 
	state VARCHAR(2), 
	kind VARCHAR(20) NOT NULL, 
	PRIMARY KEY (region_id), 
	CONSTRAINT uq_region UNIQUE (name, state, kind)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE report_categories (
	category VARCHAR(40) NOT NULL, 
	label VARCHAR(80) NOT NULL, 
	PRIMARY KEY (category)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE report_statuses (
	status VARCHAR(20) NOT NULL, 
	label VARCHAR(40) NOT NULL, 
	PRIMARY KEY (status)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE site_fonts (
	font_group VARCHAR(12) NOT NULL, 
	family VARCHAR(12) NOT NULL, 
	size INTEGER NOT NULL, 
	weight INTEGER NOT NULL, 
	PRIMARY KEY (font_group), 
	CONSTRAINT ck_font_size CHECK (size BETWEEN 10 AND 48 AND weight BETWEEN 100 AND 900)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE site_settings (
	settings_id INTEGER NOT NULL, 
	public_view VARCHAR(12) NOT NULL, 
	default_theme VARCHAR(12) NOT NULL, 
	beta_layout BOOL NOT NULL, 
	title_align VARCHAR(6) NOT NULL, 
	admin_sidebar VARCHAR(8) NOT NULL DEFAULT 'both', 
	PRIMARY KEY (settings_id), 
	CONSTRAINT ck_site_settings_one_row CHECK (settings_id = 1), 
	CONSTRAINT ck_title_align CHECK (title_align IN ('left','center','right')), 
	CONSTRAINT ck_default_theme CHECK (default_theme IN ('day','night','comfort')), 
	CONSTRAINT ck_admin_sidebar CHECK (admin_sidebar IN ('both','words','icons'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE survey_responses (
	response_id INTEGER NOT NULL AUTO_INCREMENT, 
	answered_at DATETIME NOT NULL, 
	answer VARCHAR(10) NOT NULL, 
	PRIMARY KEY (response_id), 
	CONSTRAINT ck_survey_answer CHECK (answer IN ('yes','no','partly'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE system_settings (
	settings_id INTEGER NOT NULL, 
	refresh_day INTEGER NOT NULL, 
	weekly_test_day INTEGER NOT NULL, 
	weekly_test_time VARCHAR(5) NOT NULL, 
	gap_limit_months INTEGER NOT NULL, 
	email_enabled BOOL NOT NULL, 
	time_zone VARCHAR(64) NOT NULL, 
	refresh_time VARCHAR(5) NOT NULL, 
	auto_download BOOL NOT NULL, 
	train_after_new_data BOOL NOT NULL, 
	gap_method VARCHAR(10) NOT NULL, 
	revision_share DOUBLE NOT NULL, 
	revision_stock_points DOUBLE NOT NULL, 
	calculation_preset VARCHAR(20) NOT NULL, 
	active_market VARCHAR(64), 
	last_checked_at DATETIME, 
	last_trained_at DATETIME, 
	weekly_slot DATETIME, 
	weekly_completed_at DATETIME, 
	weekly_exit_code INTEGER, 
	weekly_observations INTEGER, 
	PRIMARY KEY (settings_id), 
	CONSTRAINT ck_gap_method CHECK (gap_method IN ('linear','growth','carry')), 
	CONSTRAINT ck_system_settings_one_row CHECK (settings_id = 1), 
	CONSTRAINT ck_refresh_day CHECK (refresh_day BETWEEN 1 AND 28), 
	CONSTRAINT ck_test_day CHECK (weekly_test_day BETWEEN 0 AND 6), 
	CONSTRAINT ck_gap_limit CHECK (gap_limit_months BETWEEN 0 AND 24)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE training_datasets (
	dataset_id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	through_month VARCHAR(7) NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	stored_path VARCHAR(255) NOT NULL, 
	PRIMARY KEY (dataset_id), 
	UNIQUE (sha256)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE training_settings (
	settings_id INTEGER NOT NULL, 
	epochs INTEGER NOT NULL, 
	learning_rate DOUBLE NOT NULL, 
	hidden INTEGER NOT NULL, 
	layers INTEGER NOT NULL, 
	lookback INTEGER NOT NULL, 
	bias BOOL NOT NULL, 
	bias_init DOUBLE NOT NULL, 
	patience INTEGER NOT NULL, 
	max_epochs INTEGER NOT NULL, 
	min_epochs INTEGER NOT NULL, 
	checkpoint_recent INTEGER NOT NULL, 
	checkpoint_best INTEGER NOT NULL, 
	recovery_attempts INTEGER NOT NULL, 
	recovery_factor DOUBLE NOT NULL, 
	automatic BOOL NOT NULL, 
	output_head VARCHAR(12) NOT NULL, 
	weight_min DOUBLE NOT NULL, 
	weight_max DOUBLE NOT NULL, 
	bias_min DOUBLE NOT NULL, 
	bias_max DOUBLE NOT NULL, 
	optimizer VARCHAR(12) NOT NULL, 
	start_from VARCHAR(12) NOT NULL DEFAULT 'zero', 
	train_for VARCHAR(8) NOT NULL DEFAULT 'month', 
	weight_mode VARCHAR(6) NOT NULL DEFAULT 'random', 
	weight_scope VARCHAR(4) NOT NULL DEFAULT 'all', 
	weight_value DOUBLE NOT NULL DEFAULT '0', 
	weight_nodes TEXT, 
	weight_each TEXT(16000000), 
	bias_mode VARCHAR(6) NOT NULL DEFAULT 'random', 
	bias_scope VARCHAR(4) NOT NULL DEFAULT 'all', 
	bias_value DOUBLE NOT NULL DEFAULT '0', 
	bias_nodes TEXT, 
	bias_each TEXT(16000000), 
	adam_beta1 DOUBLE NOT NULL, 
	adam_beta2 DOUBLE NOT NULL, 
	adam_epsilon DOUBLE NOT NULL, 
	weight_decay DOUBLE NOT NULL, 
	PRIMARY KEY (settings_id), 
	CONSTRAINT ck_training_settings_one_row CHECK (settings_id = 1)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE admin_sessions (
	token_hash VARCHAR(64) NOT NULL, 
	admin_id INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	expires_at DATETIME NOT NULL, 
	csrf_token VARCHAR(64) NOT NULL, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(admin_id) REFERENCES admins (admin_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE authenticators (
	admin_id INTEGER NOT NULL, 
	secret_encrypted TEXT NOT NULL, 
	last_time_step BIGINT, 
	enrolled_at DATETIME NOT NULL, 
	PRIMARY KEY (admin_id), 
	FOREIGN KEY(admin_id) REFERENCES admins (admin_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE baseline_versions (
	version_id VARCHAR(64) NOT NULL, 
	measure VARCHAR(40) NOT NULL, 
	implementation_rev VARCHAR(40) NOT NULL, 
	PRIMARY KEY (version_id), 
	FOREIGN KEY(version_id) REFERENCES model_versions (version_id), 
	FOREIGN KEY(measure) REFERENCES measures (measure)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE calculation_sources (
	name VARCHAR(40) NOT NULL, 
	source VARCHAR(8) NOT NULL, 
	PRIMARY KEY (name), 
	CONSTRAINT ck_calc_source CHECK (source = 'latest' OR source BETWEEN '1990' AND '2100'), 
	FOREIGN KEY(name) REFERENCES calculation_values (name) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE dashboard_dismissals (
	admin_id INTEGER NOT NULL, 
	item VARCHAR(80) NOT NULL, 
	dismissed_at DATETIME NOT NULL, 
	PRIMARY KEY (admin_id, item), 
	FOREIGN KEY(admin_id) REFERENCES admins (admin_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE data_updates (
	update_id INTEGER NOT NULL AUTO_INCREMENT, 
	backup_id INTEGER, 
	source_id VARCHAR(40) NOT NULL, 
	checked_at DATETIME NOT NULL, 
	result VARCHAR(20) NOT NULL, 
	retrieved_at DATETIME, 
	file_path VARCHAR(255), 
	file_sha256 VARCHAR(64), 
	loaded_at DATETIME, 
	message TEXT, 
	PRIMARY KEY (update_id), 
	CONSTRAINT ck_update_result CHECK (result IN ('loaded','unchanged','failed','held')), 
	FOREIGN KEY(backup_id) REFERENCES backups (backup_id) ON DELETE SET NULL, 
	FOREIGN KEY(source_id) REFERENCES data_sources (source_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE lstm_versions (
	version_id VARCHAR(64) NOT NULL, 
	dataset_id INTEGER NOT NULL, 
	train_through VARCHAR(7) NOT NULL, 
	validation_through VARCHAR(7) NOT NULL, 
	lookback INTEGER NOT NULL, 
	hidden INTEGER NOT NULL, 
	layers INTEGER NOT NULL, 
	learning_rate DOUBLE NOT NULL, 
	seed BIGINT NOT NULL, 
	epochs_run INTEGER NOT NULL, 
	best_epoch INTEGER, 
	artifact_path VARCHAR(255), 
	artifact_sha256 VARCHAR(64), 
	artifact_removed_at DATETIME, 
	PRIMARY KEY (version_id), 
	FOREIGN KEY(version_id) REFERENCES model_versions (version_id), 
	FOREIGN KEY(dataset_id) REFERENCES training_datasets (dataset_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE maintenance_notices (
	notice_id INTEGER NOT NULL AUTO_INCREMENT, 
	created_by INTEGER, 
	starts_at DATETIME NOT NULL, 
	ends_at DATETIME NOT NULL, 
	message VARCHAR(500) NOT NULL, 
	created_at DATETIME NOT NULL, 
	cancelled_at DATETIME, 
	PRIMARY KEY (notice_id), 
	CONSTRAINT ck_notice_window CHECK (ends_at > starts_at), 
	FOREIGN KEY(created_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_series (
	series_id INTEGER NOT NULL AUTO_INCREMENT, 
	measure VARCHAR(40) NOT NULL, 
	region_id INTEGER NOT NULL, 
	source_id VARCHAR(40) NOT NULL, 
	code VARCHAR(40) NOT NULL, 
	price_level VARCHAR(10), 
	PRIMARY KEY (series_id), 
	CONSTRAINT ck_series_price_level CHECK (price_level IS NULL OR price_level IN ('lower','middle','upper')), 
	FOREIGN KEY(measure) REFERENCES measures (measure), 
	FOREIGN KEY(region_id) REFERENCES regions (region_id), 
	FOREIGN KEY(source_id) REFERENCES data_sources (source_id), 
	UNIQUE (code)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE national_values (
	name VARCHAR(40) NOT NULL, 
	year INTEGER NOT NULL, 
	value DOUBLE NOT NULL, 
	fetched_at DATETIME NOT NULL, 
	PRIMARY KEY (name, year), 
	CONSTRAINT ck_national_year CHECK (year BETWEEN 1990 AND 2100), 
	FOREIGN KEY(name) REFERENCES calculation_values (name) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE policy_horizons (
	policy_id INTEGER NOT NULL, 
	horizon_months INTEGER NOT NULL, 
	PRIMARY KEY (policy_id, horizon_months), 
	FOREIGN KEY(policy_id) REFERENCES acceptance_policies (policy_id), 
	FOREIGN KEY(horizon_months) REFERENCES horizons (horizon_months)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE problem_reports (
	report_id INTEGER NOT NULL AUTO_INCREMENT, 
	submitted_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	message TEXT NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	team_note TEXT, 
	updated_at DATETIME, 
	updated_by INTEGER, 
	PRIMARY KEY (report_id), 
	FOREIGN KEY(category) REFERENCES report_categories (category), 
	FOREIGN KEY(status) REFERENCES report_statuses (status), 
	FOREIGN KEY(updated_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE recovery_codes (
	code_hash VARCHAR(64) NOT NULL, 
	admin_id INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	used_at DATETIME, 
	PRIMARY KEY (code_hash), 
	FOREIGN KEY(admin_id) REFERENCES admins (admin_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE restores (
	restore_id INTEGER NOT NULL AUTO_INCREMENT, 
	backup_id INTEGER NOT NULL, 
	restored_by INTEGER, 
	restored_at DATETIME NOT NULL, 
	verified_at DATETIME, 
	PRIMARY KEY (restore_id), 
	FOREIGN KEY(backup_id) REFERENCES backups (backup_id), 
	FOREIGN KEY(restored_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE site_images (
	image_id INTEGER NOT NULL AUTO_INCREMENT, 
	name VARCHAR(100) NOT NULL, 
	mime_type VARCHAR(40) NOT NULL, 
	width INTEGER NOT NULL, 
	height INTEGER NOT NULL, 
	data BLOB(16777216) NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	uploaded_at DATETIME NOT NULL, 
	uploaded_by INTEGER, 
	alt_text VARCHAR(250) NOT NULL DEFAULT '', 
	archived BOOL NOT NULL DEFAULT 0, 
	PRIMARY KEY (image_id), 
	CONSTRAINT ck_image_type CHECK (mime_type IN ('image/png','image/jpeg','image/webp','image/gif')), 
	CONSTRAINT ck_image_size CHECK (width > 0 AND height > 0), 
	UNIQUE (sha256), 
	FOREIGN KEY(uploaded_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE test_runs (
	test_run_id INTEGER NOT NULL AUTO_INCREMENT, 
	started_by INTEGER, 
	kind VARCHAR(10) NOT NULL, 
	started_at DATETIME NOT NULL, 
	finished_at DATETIME, 
	PRIMARY KEY (test_run_id), 
	CONSTRAINT ck_test_kind CHECK (kind IN ('startup','weekly','manual')), 
	FOREIGN KEY(started_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE alerts (
	alert_id INTEGER NOT NULL AUTO_INCREMENT, 
	event_id INTEGER, 
	created_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	message TEXT NOT NULL, 
	email_status VARCHAR(12) NOT NULL, 
	cleared_at DATETIME, 
	report_id INTEGER, 
	PRIMARY KEY (alert_id), 
	CONSTRAINT ck_alert_email CHECK (email_status IN ('not_set_up','queued','sent','failed','off')), 
	FOREIGN KEY(event_id) REFERENCES events (event_id) ON DELETE SET NULL, 
	FOREIGN KEY(report_id) REFERENCES problem_reports (report_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE estimation_rules (
	series_id INTEGER NOT NULL, 
	method_id INTEGER NOT NULL, 
	input_series_id INTEGER, 
	PRIMARY KEY (series_id, method_id), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	FOREIGN KEY(method_id) REFERENCES estimation_methods (method_id), 
	FOREIGN KEY(input_series_id) REFERENCES market_series (series_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE evaluations (
	evaluation_id INTEGER NOT NULL AUTO_INCREMENT, 
	candidate_version_id VARCHAR(64) NOT NULL, 
	policy_id INTEGER NOT NULL, 
	started_at DATETIME NOT NULL, 
	finished_at DATETIME, 
	PRIMARY KEY (evaluation_id), 
	FOREIGN KEY(candidate_version_id) REFERENCES lstm_versions (version_id), 
	FOREIGN KEY(policy_id) REFERENCES acceptance_policies (policy_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecast_runs (
	run_id INTEGER NOT NULL AUTO_INCREMENT, 
	series_id INTEGER NOT NULL, 
	version_id VARCHAR(64) NOT NULL, 
	data_date VARCHAR(7) NOT NULL, 
	generated_at DATETIME NOT NULL, 
	made_with VARCHAR(64) NOT NULL, 
	PRIMARY KEY (run_id), 
	CONSTRAINT uq_forecast_run UNIQUE (series_id, version_id, made_with, data_date), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	FOREIGN KEY(version_id) REFERENCES model_versions (version_id), 
	FOREIGN KEY(made_with) REFERENCES lstm_versions (version_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE held_backfills (
	backfill_id INTEGER NOT NULL AUTO_INCREMENT, 
	series_id INTEGER NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	update_id INTEGER, 
	detected_at DATETIME NOT NULL, 
	outcome VARCHAR(10) NOT NULL, 
	decided_at DATETIME, 
	decided_by INTEGER, 
	reason VARCHAR(250) NOT NULL DEFAULT '', 
	PRIMARY KEY (backfill_id), 
	CONSTRAINT ck_backfill_outcome CHECK (outcome IN ('pending','accepted','rejected')), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id) ON DELETE CASCADE, 
	FOREIGN KEY(update_id) REFERENCES data_updates (update_id) ON DELETE SET NULL, 
	FOREIGN KEY(decided_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE layout_items (
	page VARCHAR(20) NOT NULL, 
	item VARCHAR(40) NOT NULL, 
	shown BOOL NOT NULL, 
	position INTEGER NOT NULL, 
	image_id INTEGER, 
	PRIMARY KEY (page, item), 
	CONSTRAINT uq_layout_position UNIQUE (page, position), 
	FOREIGN KEY(image_id) REFERENCES site_images (image_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE model_features (
	version_id VARCHAR(64) NOT NULL, 
	position INTEGER NOT NULL, 
	series_id INTEGER NOT NULL, 
	mean DOUBLE NOT NULL, 
	sd DOUBLE NOT NULL, 
	PRIMARY KEY (version_id, position), 
	CONSTRAINT uq_model_feature UNIQUE (version_id, series_id), 
	FOREIGN KEY(version_id) REFERENCES lstm_versions (version_id) ON DELETE CASCADE, 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE observations (
	series_id INTEGER NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	update_id INTEGER NOT NULL, 
	value DOUBLE NOT NULL, 
	PRIMARY KEY (series_id, month), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	FOREIGN KEY(update_id) REFERENCES data_updates (update_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE policy_limits (
	policy_id INTEGER NOT NULL, 
	measure VARCHAR(40) NOT NULL, 
	horizon_months INTEGER NOT NULL, 
	max_error DOUBLE NOT NULL, 
	min_verified_months INTEGER, 
	PRIMARY KEY (policy_id, measure, horizon_months), 
	CONSTRAINT fk_limit_horizon FOREIGN KEY(policy_id, horizon_months) REFERENCES policy_horizons (policy_id, horizon_months), 
	CONSTRAINT ck_limit_positive CHECK (max_error > 0), 
	FOREIGN KEY(measure) REFERENCES measures (measure)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE start_prices (
	series_id INTEGER NOT NULL, 
	start_year INTEGER NOT NULL, 
	update_id INTEGER NOT NULL, 
	home_price DOUBLE NOT NULL, 
	price_kind VARCHAR(12) NOT NULL, 
	closing_costs DOUBLE NOT NULL, 
	PRIMARY KEY (series_id, start_year), 
	CONSTRAINT ck_start_price_kind CHECK (price_kind IN ('published','estimated','forecast')), 
	CONSTRAINT ck_start_price_amounts CHECK (home_price > 0 AND closing_costs >= 0), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	FOREIGN KEY(update_id) REFERENCES data_updates (update_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE test_results (
	test_run_id INTEGER NOT NULL, 
	test_name VARCHAR(255) NOT NULL, 
	passed BOOL NOT NULL, 
	message TEXT, 
	PRIMARY KEY (test_run_id, test_name), 
	FOREIGN KEY(test_run_id) REFERENCES test_runs (test_run_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE training_inputs (
	series_id INTEGER NOT NULL, 
	position INTEGER NOT NULL, 
	PRIMARY KEY (series_id), 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	UNIQUE (position)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE acceptance_checks (
	evaluation_id INTEGER NOT NULL, 
	check_code VARCHAR(40) NOT NULL, 
	passed BOOL NOT NULL, 
	detail TEXT, 
	checked_at DATETIME NOT NULL, 
	PRIMARY KEY (evaluation_id, check_code), 
	FOREIGN KEY(evaluation_id) REFERENCES evaluations (evaluation_id) ON DELETE CASCADE, 
	FOREIGN KEY(check_code) REFERENCES check_types (check_code)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecasts (
	run_id INTEGER NOT NULL, 
	target_month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	low DOUBLE NOT NULL, 
	high DOUBLE NOT NULL, 
	PRIMARY KEY (run_id, target_month), 
	CONSTRAINT ck_forecast_range CHECK (low <= value AND value <= high), 
	FOREIGN KEY(run_id) REFERENCES forecast_runs (run_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE minimum_cash (
	series_id INTEGER NOT NULL, 
	start_year INTEGER NOT NULL, 
	loan_type VARCHAR(12) NOT NULL, 
	down_payment DOUBLE NOT NULL, 
	PRIMARY KEY (series_id, start_year, loan_type), 
	CONSTRAINT fk_minimum_cash_start FOREIGN KEY(series_id, start_year) REFERENCES start_prices (series_id, start_year) ON DELETE CASCADE, 
	CONSTRAINT ck_minimum_cash_loan CHECK (loan_type IN ('conventional','fha','va')), 
	CONSTRAINT ck_minimum_cash_down CHECK (down_payment >= 0)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE observation_revisions (
	revision_id INTEGER NOT NULL AUTO_INCREMENT, 
	series_id INTEGER NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	update_id INTEGER NOT NULL, 
	old_value DOUBLE NOT NULL, 
	new_value DOUBLE NOT NULL, 
	detected_at DATETIME NOT NULL, 
	outcome VARCHAR(10) NOT NULL, 
	decided_at DATETIME, 
	decided_by INTEGER, 
	PRIMARY KEY (revision_id), 
	CONSTRAINT fk_revision_observation FOREIGN KEY(series_id, month) REFERENCES observations (series_id, month) ON DELETE CASCADE, 
	CONSTRAINT ck_revision_outcome CHECK (outcome IN ('pending','accepted','rejected')), 
	FOREIGN KEY(update_id) REFERENCES data_updates (update_id), 
	FOREIGN KEY(decided_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE test_periods (
	evaluation_id INTEGER NOT NULL, 
	period_no INTEGER NOT NULL, 
	`role` VARCHAR(12) NOT NULL, 
	first_month VARCHAR(7) NOT NULL, 
	last_month VARCHAR(7) NOT NULL, 
	is_downturn BOOL NOT NULL, 
	PRIMARY KEY (evaluation_id, period_no), 
	CONSTRAINT ck_period_role CHECK (role IN ('validation','test')), 
	FOREIGN KEY(evaluation_id) REFERENCES evaluations (evaluation_id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE version_decisions (
	decision_id INTEGER NOT NULL AUTO_INCREMENT, 
	version_id VARCHAR(64) NOT NULL, 
	evaluation_id INTEGER, 
	decided_by INTEGER, 
	decision VARCHAR(12) NOT NULL, 
	decided_at DATETIME NOT NULL, 
	note TEXT, 
	PRIMARY KEY (decision_id), 
	CONSTRAINT ck_decision CHECK (decision IN ('approved','rejected','retired','restored','deleted')), 
	FOREIGN KEY(version_id) REFERENCES lstm_versions (version_id), 
	FOREIGN KEY(evaluation_id) REFERENCES evaluations (evaluation_id), 
	FOREIGN KEY(decided_by) REFERENCES admins (admin_id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE evaluation_errors (
	evaluation_id INTEGER NOT NULL, 
	series_id INTEGER NOT NULL, 
	horizon_months INTEGER NOT NULL, 
	period_no INTEGER NOT NULL, 
	method_version_id VARCHAR(64) NOT NULL, 
	error DOUBLE NOT NULL, 
	origins INTEGER NOT NULL, 
	residual_q90 DOUBLE, 
	PRIMARY KEY (evaluation_id, series_id, horizon_months, period_no, method_version_id), 
	CONSTRAINT fk_error_period FOREIGN KEY(evaluation_id, period_no) REFERENCES test_periods (evaluation_id, period_no) ON DELETE CASCADE, 
	FOREIGN KEY(series_id) REFERENCES market_series (series_id), 
	FOREIGN KEY(horizon_months) REFERENCES horizons (horizon_months), 
	FOREIGN KEY(method_version_id) REFERENCES model_versions (version_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecast_checks (
	run_id INTEGER NOT NULL, 
	target_month VARCHAR(7) NOT NULL, 
	observed_at DATETIME NOT NULL, 
	actual DOUBLE NOT NULL, 
	PRIMARY KEY (run_id, target_month, observed_at), 
	CONSTRAINT fk_check_forecast FOREIGN KEY(run_id, target_month) REFERENCES forecasts (run_id, target_month) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;
