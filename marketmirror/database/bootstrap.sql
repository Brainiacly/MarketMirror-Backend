-- /marketmirror/database/bootstrap.sql
-- ONE-TIME installation for a fresh local MySQL 8.4 server. Run as administrator.
-- The two CREATE USER statements return unique generated passwords. Copy them into .env.
-- Do not capture output in shared logs. Do not rerun against existing accounts.
-- No DROP, TRUNCATE, or INSERT statements. Existing tables are not migrated.
CREATE DATABASE IF NOT EXISTS marketmirror CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS marketmirror_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'marketmirror_app'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
CREATE USER 'marketmirror_test'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, REFERENCES, SHOW VIEW, TRIGGER ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
-- FR-ADM-08: the admin page restores mysqldump backups, which drop, recreate and lock tables.
GRANT DROP, ALTER, LOCK TABLES ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
-- This account must NEVER have privileges on the production database.
GRANT ALL PRIVILEGES ON marketmirror_test.* TO 'marketmirror_test'@'127.0.0.1';

USE marketmirror;
CREATE TABLE IF NOT EXISTS admins (
	username VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	failures INTEGER NOT NULL, 
	locked_until DATETIME, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (username)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS automation_settings (
	`key` VARCHAR(40) NOT NULL, 
	payload JSON NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS events (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	message TEXT NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS models (
	id VARCHAR(64) NOT NULL, 
	state VARCHAR(20) NOT NULL, 
	metadata_json JSON NOT NULL, 
	artifact VARCHAR(255) NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS notifications (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	message TEXT NOT NULL, 
	email_status VARCHAR(20) NOT NULL, 
	acknowledged DATETIME, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS observation_revisions (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	old_value DOUBLE NOT NULL, 
	new_value DOUBLE NOT NULL, 
	recorded_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS sources (
	`key` VARCHAR(40) NOT NULL, 
	url VARCHAR(1024) NOT NULL, 
	retrieved_at DATETIME NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS surveys (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	answer VARCHAR(10) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_answer CHECK (answer IN ('yes','no','partly'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS test_runs (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	kind VARCHAR(10) NOT NULL, 
	started_at DATETIME NOT NULL, 
	finished_at DATETIME, 
	passed INTEGER, 
	summary TEXT, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_test_kind CHECK (kind IN ('startup','weekly','manual'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS admin_sessions (
	token_hash VARCHAR(64) NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	expires_at DATETIME NOT NULL, 
	csrf VARCHAR(64) NOT NULL, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(username) REFERENCES admins (username) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS forecast_evaluations (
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

CREATE TABLE IF NOT EXISTS forecast_runs (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	generated_at DATETIME NOT NULL, 
	as_of VARCHAR(7) NOT NULL, 
	PRIMARY KEY (model_id, series), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS forecasts (
	model_id VARCHAR(64) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	home DOUBLE NOT NULL, 
	rent DOUBLE NOT NULL, 
	stock DOUBLE NOT NULL, 
	PRIMARY KEY (model_id, region, month), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS held_revisions (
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

CREATE TABLE IF NOT EXISTS maintenance_notices (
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

CREATE TABLE IF NOT EXISTS observations (
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	PRIMARY KEY (source, region, month), 
	FOREIGN KEY(source) REFERENCES sources (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS recovery_codes (
	code_hash VARCHAR(64) NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	created_at DATETIME NOT NULL, 
	used_at DATETIME, 
	PRIMARY KEY (code_hash), 
	FOREIGN KEY(username) REFERENCES admins (username) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS visitor_reports (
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

CREATE TABLE IF NOT EXISTS series_forecasts (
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

USE marketmirror_test;
CREATE TABLE IF NOT EXISTS admins (
	username VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	failures INTEGER NOT NULL, 
	locked_until DATETIME, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (username)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS automation_settings (
	`key` VARCHAR(40) NOT NULL, 
	payload JSON NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS events (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	message TEXT NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS models (
	id VARCHAR(64) NOT NULL, 
	state VARCHAR(20) NOT NULL, 
	metadata_json JSON NOT NULL, 
	artifact VARCHAR(255) NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS notifications (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	created_at DATETIME NOT NULL, 
	category VARCHAR(40) NOT NULL, 
	message TEXT NOT NULL, 
	email_status VARCHAR(20) NOT NULL, 
	acknowledged DATETIME, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS observation_revisions (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	old_value DOUBLE NOT NULL, 
	new_value DOUBLE NOT NULL, 
	recorded_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS sources (
	`key` VARCHAR(40) NOT NULL, 
	url VARCHAR(1024) NOT NULL, 
	retrieved_at DATETIME NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	PRIMARY KEY (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS surveys (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	answer VARCHAR(10) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_answer CHECK (answer IN ('yes','no','partly'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS test_runs (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	kind VARCHAR(10) NOT NULL, 
	started_at DATETIME NOT NULL, 
	finished_at DATETIME, 
	passed INTEGER, 
	summary TEXT, 
	PRIMARY KEY (id), 
	CONSTRAINT valid_test_kind CHECK (kind IN ('startup','weekly','manual'))
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS admin_sessions (
	token_hash VARCHAR(64) NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	expires_at DATETIME NOT NULL, 
	csrf VARCHAR(64) NOT NULL, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(username) REFERENCES admins (username) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS forecast_evaluations (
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

CREATE TABLE IF NOT EXISTS forecast_runs (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	generated_at DATETIME NOT NULL, 
	as_of VARCHAR(7) NOT NULL, 
	PRIMARY KEY (model_id, series), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS forecasts (
	model_id VARCHAR(64) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	home DOUBLE NOT NULL, 
	rent DOUBLE NOT NULL, 
	stock DOUBLE NOT NULL, 
	PRIMARY KEY (model_id, region, month), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS held_revisions (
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

CREATE TABLE IF NOT EXISTS maintenance_notices (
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

CREATE TABLE IF NOT EXISTS observations (
	source VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	value DOUBLE NOT NULL, 
	PRIMARY KEY (source, region, month), 
	FOREIGN KEY(source) REFERENCES sources (`key`)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS recovery_codes (
	code_hash VARCHAR(64) NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	created_at DATETIME NOT NULL, 
	used_at DATETIME, 
	PRIMARY KEY (code_hash), 
	FOREIGN KEY(username) REFERENCES admins (username) ON DELETE CASCADE
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS visitor_reports (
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

CREATE TABLE IF NOT EXISTS series_forecasts (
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

