-- /db/01_database_and_tables.sql
-- Rebuild 1 of 3, DESTRUCTIVE (drops and recreates both databases): run 01, 02 and 03 in order as a MySQL administrator; see db/README.md.
CREATE USER IF NOT EXISTS 'marketmirror_app'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;  -- only when missing; a new account shows its password once: copy it into .env
CREATE USER IF NOT EXISTS 'marketmirror_test'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
-- The app account also upgrades its own tables at startup and restores the admin site's backups (views and procedures included).
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, DROP, REFERENCES, INDEX, LOCK TABLES, CREATE VIEW, SHOW VIEW, CREATE ROUTINE, ALTER ROUTINE, EXECUTE, TRIGGER ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
-- The test account is for the automated tests only and must never have rights on the production database.
GRANT ALL PRIVILEGES ON marketmirror_test.* TO 'marketmirror_test'@'127.0.0.1';

-- marketmirror
DROP DATABASE IF EXISTS `marketmirror`;
CREATE DATABASE `marketmirror` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE `marketmirror`;

CREATE TABLE admins (
	username VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	failures INTEGER NOT NULL, 
	locked_until DATETIME, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (username)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE automation_settings (
	`key` VARCHAR(40) NOT NULL, 
	payload JSON NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE estimate_methods (
	series VARCHAR(40) NOT NULL, 
	method VARCHAR(80) NOT NULL, 
	source VARCHAR(40) NOT NULL, 
	PRIMARY KEY (series, method)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE events (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	message TEXT NOT NULL, 
	source VARCHAR(40), 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE models (
	id VARCHAR(64) NOT NULL, 
	state VARCHAR(20) NOT NULL, 
	artifact VARCHAR(255) NOT NULL, 
	protocol VARCHAR(20), 
	baseline_policy VARCHAR(40), 
	diagnostic_version INTEGER, 
	output_head VARCHAR(20), 
	model_precision VARCHAR(20), 
	first_month VARCHAR(7), 
	last_month VARCHAR(7), 
	train_through VARCHAR(7), 
	validation_through VARCHAR(7), 
	started_at VARCHAR(40), 
	trained_at VARCHAR(40), 
	tested_at VARCHAR(40), 
	training_data_path VARCHAR(255), 
	best_epoch INTEGER, 
	epochs INTEGER, 
	total_epochs INTEGER, 
	continued_from VARCHAR(64), 
	seed BIGINT, 
	learning_rate DOUBLE, 
	hidden INTEGER, 
	layers INTEGER, 
	lookback INTEGER, 
	admin_tested BOOL, 
	eligible BOOL, 
	artifact_reproduced BOOL, 
	compatibility_passed BOOL, 
	reason TEXT, 
	range_note TEXT, 
	artifact_sha256 VARCHAR(64), 
	training_data_sha256 VARCHAR(64), 
	PRIMARY KEY (id), 
	FOREIGN KEY(continued_from) REFERENCES models (id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE notifications (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	message TEXT NOT NULL, 
	email_status VARCHAR(20) NOT NULL, 
	acknowledged DATETIME, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE sources (
	`key` VARCHAR(40) NOT NULL, 
	url VARCHAR(1024) NOT NULL, 
	retrieved_at DATETIME NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE surveys (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	answer VARCHAR(10) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_answer CHECK (answer IN ('yes','no','partly'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE test_runs (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	kind VARCHAR(10) NOT NULL, 
	started_at DATETIME NOT NULL, 
	finished_at DATETIME, 
	passed INTEGER, 
	summary TEXT, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_test_kind CHECK (kind IN ('startup','weekly','manual'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE admin_sessions (
	token_hash VARCHAR(64) NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	expires_at DATETIME NOT NULL, 
	csrf VARCHAR(64) NOT NULL, 
	signed_in_at DATETIME, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(username) REFERENCES admins (username) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecast_evaluations (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	method VARCHAR(20) NOT NULL, 
	actual DOUBLE NOT NULL, 
	observed_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_forecast_actual UNIQUE (model_id, series, month, method, actual), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecast_runs (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	generated_at DATETIME NOT NULL, 
	as_of VARCHAR(7) NOT NULL, 
	PRIMARY KEY (model_id, series), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE held_revisions (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	old_value DOUBLE NOT NULL, 
	new_value DOUBLE NOT NULL, 
	detected_at DATETIME NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	decided_at DATETIME, 
	decided_by VARCHAR(64), 
	PRIMARY KEY (id), 
	CONSTRAINT valid_held_status CHECK (status IN ('pending','accepted','rejected')), 
	FOREIGN KEY(source) REFERENCES sources (`key`), 
	FOREIGN KEY(decided_by) REFERENCES admins (username) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE maintenance_notices (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	starts_at DATETIME NOT NULL, 
	ends_at DATETIME NOT NULL, 
	message VARCHAR(500) NOT NULL, 
	created_at DATETIME NOT NULL, 
	created_by VARCHAR(64), 
	cancelled_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_notice_window CHECK (ends_at > starts_at), 
	FOREIGN KEY(created_by) REFERENCES admins (username) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_versions (
	id VARCHAR(32) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	data_sha256 VARCHAR(64) NOT NULL, 
	forecasts_generated_at VARCHAR(40), 
	model_id VARCHAR(64), 
	report JSON NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(model_id) REFERENCES models (id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE model_features (
	model_id VARCHAR(64) NOT NULL, 
	position INTEGER NOT NULL, 
	feature VARCHAR(40) NOT NULL, 
	mean DOUBLE, 
	sd DOUBLE, 
	PRIMARY KEY (model_id, position), 
	CONSTRAINT uq_model_feature UNIQUE (model_id, feature), 
	FOREIGN KEY(model_id) REFERENCES models (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE model_reports (
	model_id VARCHAR(64) NOT NULL, 
	name VARCHAR(40) NOT NULL, 
	body JSON NOT NULL, 
	PRIMARY KEY (model_id, name), 
	FOREIGN KEY(model_id) REFERENCES models (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE model_series_results (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	method VARCHAR(20), 
	reason TEXT, 
	lstm_error DOUBLE, 
	baseline_error DOUBLE, 
	error_limit DOUBLE, 
	tolerance DOUBLE, 
	error_allowance DOUBLE, 
	lstm_validation DOUBLE, 
	baseline_validation DOUBLE, 
	residual_quantile DOUBLE, 
	lstm_residual_quantile DOUBLE, 
	baseline_residual_quantile DOUBLE, 
	lstm_eligible BOOL, 
	baseline_eligible BOOL, 
	test_months INTEGER, 
	validation_months INTEGER, 
	training_targets INTEGER, 
	verified_months INTEGER, 
	horizon_months INTEGER, 
	test_origins INTEGER, 
	PRIMARY KEY (model_id, series), 
	FOREIGN KEY(model_id) REFERENCES models (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE observation_revisions (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	old_value DOUBLE NOT NULL, 
	new_value DOUBLE NOT NULL, 
	recorded_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(source) REFERENCES sources (`key`) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE observations (
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	PRIMARY KEY (source, region, month), 
	FOREIGN KEY(source) REFERENCES sources (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE recovery_codes (
	code_hash VARCHAR(64) NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	created_at DATETIME NOT NULL, 
	used_at DATETIME, 
	PRIMARY KEY (code_hash), 
	FOREIGN KEY(username) REFERENCES admins (username) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE visitor_reports (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	category VARCHAR(20) NOT NULL, 
	message TEXT NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	note TEXT, 
	updated_at DATETIME, 
	updated_by VARCHAR(64), 
	notification_id INTEGER, 
	PRIMARY KEY (id), 
	UNIQUE (notification_id), 
	FOREIGN KEY(notification_id) REFERENCES notifications (id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_coverage (
	version_id VARCHAR(32) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	last_month VARCHAR(7) NOT NULL, 
	PRIMARY KEY (version_id, series), 
	FOREIGN KEY(version_id) REFERENCES market_versions (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_estimates (
	version_id VARCHAR(32) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	method VARCHAR(80) NOT NULL, 
	PRIMARY KEY (version_id, series, month), 
	CONSTRAINT fk_market_estimates_method FOREIGN KEY(series, method) REFERENCES estimate_methods (series, method), 
	FOREIGN KEY(version_id) REFERENCES market_versions (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_forecast_series (
	version_id VARCHAR(32) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	method VARCHAR(80) NOT NULL, 
	model_id VARCHAR(64), 
	as_of VARCHAR(7) NOT NULL, 
	PRIMARY KEY (version_id, series), 
	FOREIGN KEY(version_id) REFERENCES market_versions (id) ON DELETE CASCADE, 
	FOREIGN KEY(model_id) REFERENCES models (id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_start_prices (
	version_id VARCHAR(32) NOT NULL, 
	start_year INTEGER NOT NULL, 
	price_tier VARCHAR(10) NOT NULL, 
	home_price DOUBLE NOT NULL, 
	price_type VARCHAR(12) NOT NULL, 
	closing_costs DOUBLE NOT NULL, 
	PRIMARY KEY (version_id, start_year, price_tier), 
	CONSTRAINT ck_start_price_tier CHECK (price_tier in ('lower','middle','upper')), 
	CONSTRAINT ck_start_price_positive CHECK (home_price>0), 
	CONSTRAINT ck_start_closing CHECK (closing_costs>=0), 
	FOREIGN KEY(version_id) REFERENCES market_versions (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE series_forecasts (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	method VARCHAR(20) NOT NULL, 
	value DOUBLE NOT NULL, 
	low DOUBLE NOT NULL, 
	high DOUBLE NOT NULL, 
	PRIMARY KEY (model_id, series, region, month, method), 
	CONSTRAINT fk_series_forecasts_run FOREIGN KEY(model_id, series) REFERENCES forecast_runs (model_id, series), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_forecasts (
	version_id VARCHAR(32) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	low DOUBLE, 
	high DOUBLE, 
	PRIMARY KEY (version_id, series, month), 
	CONSTRAINT fk_market_forecasts_series FOREIGN KEY(version_id, series) REFERENCES market_forecast_series (version_id, series) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_minimum_cash (
	version_id VARCHAR(32) NOT NULL, 
	start_year INTEGER NOT NULL, 
	price_tier VARCHAR(10) NOT NULL, 
	loan_type VARCHAR(12) NOT NULL, 
	down_payment DOUBLE NOT NULL, 
	total_cash DOUBLE NOT NULL, 
	PRIMARY KEY (version_id, start_year, price_tier, loan_type), 
	CONSTRAINT ck_minimum_cash_loan CHECK (loan_type in ('conventional','fha','va')), 
	CONSTRAINT ck_minimum_cash_amounts CHECK (down_payment>=0 and total_cash>=down_payment), 
	CONSTRAINT fk_minimum_cash_start_price FOREIGN KEY(version_id, start_year, price_tier) REFERENCES market_start_prices (version_id, start_year, price_tier) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

-- marketmirror_test
DROP DATABASE IF EXISTS `marketmirror_test`;
CREATE DATABASE `marketmirror_test` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE `marketmirror_test`;

CREATE TABLE admins (
	username VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	failures INTEGER NOT NULL, 
	locked_until DATETIME, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (username)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE automation_settings (
	`key` VARCHAR(40) NOT NULL, 
	payload JSON NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE estimate_methods (
	series VARCHAR(40) NOT NULL, 
	method VARCHAR(80) NOT NULL, 
	source VARCHAR(40) NOT NULL, 
	PRIMARY KEY (series, method)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE events (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	message TEXT NOT NULL, 
	source VARCHAR(40), 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE models (
	id VARCHAR(64) NOT NULL, 
	state VARCHAR(20) NOT NULL, 
	artifact VARCHAR(255) NOT NULL, 
	protocol VARCHAR(20), 
	baseline_policy VARCHAR(40), 
	diagnostic_version INTEGER, 
	output_head VARCHAR(20), 
	model_precision VARCHAR(20), 
	first_month VARCHAR(7), 
	last_month VARCHAR(7), 
	train_through VARCHAR(7), 
	validation_through VARCHAR(7), 
	started_at VARCHAR(40), 
	trained_at VARCHAR(40), 
	tested_at VARCHAR(40), 
	training_data_path VARCHAR(255), 
	best_epoch INTEGER, 
	epochs INTEGER, 
	total_epochs INTEGER, 
	continued_from VARCHAR(64), 
	seed BIGINT, 
	learning_rate DOUBLE, 
	hidden INTEGER, 
	layers INTEGER, 
	lookback INTEGER, 
	admin_tested BOOL, 
	eligible BOOL, 
	artifact_reproduced BOOL, 
	compatibility_passed BOOL, 
	reason TEXT, 
	range_note TEXT, 
	artifact_sha256 VARCHAR(64), 
	training_data_sha256 VARCHAR(64), 
	PRIMARY KEY (id), 
	FOREIGN KEY(continued_from) REFERENCES models (id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE notifications (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	message TEXT NOT NULL, 
	email_status VARCHAR(20) NOT NULL, 
	acknowledged DATETIME, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE sources (
	`key` VARCHAR(40) NOT NULL, 
	url VARCHAR(1024) NOT NULL, 
	retrieved_at DATETIME NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE surveys (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	answer VARCHAR(10) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_answer CHECK (answer IN ('yes','no','partly'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE test_runs (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	kind VARCHAR(10) NOT NULL, 
	started_at DATETIME NOT NULL, 
	finished_at DATETIME, 
	passed INTEGER, 
	summary TEXT, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_test_kind CHECK (kind IN ('startup','weekly','manual'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE admin_sessions (
	token_hash VARCHAR(64) NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	expires_at DATETIME NOT NULL, 
	csrf VARCHAR(64) NOT NULL, 
	signed_in_at DATETIME, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(username) REFERENCES admins (username) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecast_evaluations (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	method VARCHAR(20) NOT NULL, 
	actual DOUBLE NOT NULL, 
	observed_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_forecast_actual UNIQUE (model_id, series, month, method, actual), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE forecast_runs (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	generated_at DATETIME NOT NULL, 
	as_of VARCHAR(7) NOT NULL, 
	PRIMARY KEY (model_id, series), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE held_revisions (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	old_value DOUBLE NOT NULL, 
	new_value DOUBLE NOT NULL, 
	detected_at DATETIME NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	decided_at DATETIME, 
	decided_by VARCHAR(64), 
	PRIMARY KEY (id), 
	CONSTRAINT valid_held_status CHECK (status IN ('pending','accepted','rejected')), 
	FOREIGN KEY(source) REFERENCES sources (`key`), 
	FOREIGN KEY(decided_by) REFERENCES admins (username) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE maintenance_notices (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	starts_at DATETIME NOT NULL, 
	ends_at DATETIME NOT NULL, 
	message VARCHAR(500) NOT NULL, 
	created_at DATETIME NOT NULL, 
	created_by VARCHAR(64), 
	cancelled_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_notice_window CHECK (ends_at > starts_at), 
	FOREIGN KEY(created_by) REFERENCES admins (username) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_versions (
	id VARCHAR(32) NOT NULL, 
	created_at VARCHAR(40) NOT NULL, 
	data_sha256 VARCHAR(64) NOT NULL, 
	forecasts_generated_at VARCHAR(40), 
	model_id VARCHAR(64), 
	report JSON NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(model_id) REFERENCES models (id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE model_features (
	model_id VARCHAR(64) NOT NULL, 
	position INTEGER NOT NULL, 
	feature VARCHAR(40) NOT NULL, 
	mean DOUBLE, 
	sd DOUBLE, 
	PRIMARY KEY (model_id, position), 
	CONSTRAINT uq_model_feature UNIQUE (model_id, feature), 
	FOREIGN KEY(model_id) REFERENCES models (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE model_reports (
	model_id VARCHAR(64) NOT NULL, 
	name VARCHAR(40) NOT NULL, 
	body JSON NOT NULL, 
	PRIMARY KEY (model_id, name), 
	FOREIGN KEY(model_id) REFERENCES models (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE model_series_results (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	method VARCHAR(20), 
	reason TEXT, 
	lstm_error DOUBLE, 
	baseline_error DOUBLE, 
	error_limit DOUBLE, 
	tolerance DOUBLE, 
	error_allowance DOUBLE, 
	lstm_validation DOUBLE, 
	baseline_validation DOUBLE, 
	residual_quantile DOUBLE, 
	lstm_residual_quantile DOUBLE, 
	baseline_residual_quantile DOUBLE, 
	lstm_eligible BOOL, 
	baseline_eligible BOOL, 
	test_months INTEGER, 
	validation_months INTEGER, 
	training_targets INTEGER, 
	verified_months INTEGER, 
	horizon_months INTEGER, 
	test_origins INTEGER, 
	PRIMARY KEY (model_id, series), 
	FOREIGN KEY(model_id) REFERENCES models (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE observation_revisions (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	old_value DOUBLE NOT NULL, 
	new_value DOUBLE NOT NULL, 
	recorded_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(source) REFERENCES sources (`key`) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE observations (
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	PRIMARY KEY (source, region, month), 
	FOREIGN KEY(source) REFERENCES sources (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE recovery_codes (
	code_hash VARCHAR(64) NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	created_at DATETIME NOT NULL, 
	used_at DATETIME, 
	PRIMARY KEY (code_hash), 
	FOREIGN KEY(username) REFERENCES admins (username) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE visitor_reports (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	category VARCHAR(20) NOT NULL, 
	message TEXT NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	note TEXT, 
	updated_at DATETIME, 
	updated_by VARCHAR(64), 
	notification_id INTEGER, 
	PRIMARY KEY (id), 
	UNIQUE (notification_id), 
	FOREIGN KEY(notification_id) REFERENCES notifications (id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_coverage (
	version_id VARCHAR(32) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	last_month VARCHAR(7) NOT NULL, 
	PRIMARY KEY (version_id, series), 
	FOREIGN KEY(version_id) REFERENCES market_versions (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_estimates (
	version_id VARCHAR(32) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	method VARCHAR(80) NOT NULL, 
	PRIMARY KEY (version_id, series, month), 
	CONSTRAINT fk_market_estimates_method FOREIGN KEY(series, method) REFERENCES estimate_methods (series, method), 
	FOREIGN KEY(version_id) REFERENCES market_versions (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_forecast_series (
	version_id VARCHAR(32) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	method VARCHAR(80) NOT NULL, 
	model_id VARCHAR(64), 
	as_of VARCHAR(7) NOT NULL, 
	PRIMARY KEY (version_id, series), 
	FOREIGN KEY(version_id) REFERENCES market_versions (id) ON DELETE CASCADE, 
	FOREIGN KEY(model_id) REFERENCES models (id) ON DELETE SET NULL
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_start_prices (
	version_id VARCHAR(32) NOT NULL, 
	start_year INTEGER NOT NULL, 
	price_tier VARCHAR(10) NOT NULL, 
	home_price DOUBLE NOT NULL, 
	price_type VARCHAR(12) NOT NULL, 
	closing_costs DOUBLE NOT NULL, 
	PRIMARY KEY (version_id, start_year, price_tier), 
	CONSTRAINT ck_start_price_tier CHECK (price_tier in ('lower','middle','upper')), 
	CONSTRAINT ck_start_price_positive CHECK (home_price>0), 
	CONSTRAINT ck_start_closing CHECK (closing_costs>=0), 
	FOREIGN KEY(version_id) REFERENCES market_versions (id) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE series_forecasts (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	method VARCHAR(20) NOT NULL, 
	value DOUBLE NOT NULL, 
	low DOUBLE NOT NULL, 
	high DOUBLE NOT NULL, 
	PRIMARY KEY (model_id, series, region, month, method), 
	CONSTRAINT fk_series_forecasts_run FOREIGN KEY(model_id, series) REFERENCES forecast_runs (model_id, series), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_forecasts (
	version_id VARCHAR(32) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	low DOUBLE, 
	high DOUBLE, 
	PRIMARY KEY (version_id, series, month), 
	CONSTRAINT fk_market_forecasts_series FOREIGN KEY(version_id, series) REFERENCES market_forecast_series (version_id, series) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE market_minimum_cash (
	version_id VARCHAR(32) NOT NULL, 
	start_year INTEGER NOT NULL, 
	price_tier VARCHAR(10) NOT NULL, 
	loan_type VARCHAR(12) NOT NULL, 
	down_payment DOUBLE NOT NULL, 
	total_cash DOUBLE NOT NULL, 
	PRIMARY KEY (version_id, start_year, price_tier, loan_type), 
	CONSTRAINT ck_minimum_cash_loan CHECK (loan_type in ('conventional','fha','va')), 
	CONSTRAINT ck_minimum_cash_amounts CHECK (down_payment>=0 and total_cash>=down_payment), 
	CONSTRAINT fk_minimum_cash_start_price FOREIGN KEY(version_id, start_year, price_tier) REFERENCES market_start_prices (version_id, start_year, price_tier) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;
