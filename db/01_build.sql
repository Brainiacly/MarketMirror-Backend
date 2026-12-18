-- /db/01_build.sql
-- ONE-TIME installation for a fresh local MySQL 8.4 server. Run as administrator.
-- The two CREATE USER statements return unique generated passwords. Copy them into .env.
-- Do not capture output in shared logs. Do not rerun against existing accounts.
-- No DROP, TRUNCATE, or INSERT statements. Existing tables are not migrated here; startup performs safe upgrades.
CREATE DATABASE IF NOT EXISTS marketmirror CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS marketmirror_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'marketmirror_app'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
CREATE USER 'marketmirror_test'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, REFERENCES, SHOW VIEW, CREATE VIEW, TRIGGER ON marketmirror.* TO 'marketmirror_app'@'127.0.0.1';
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
	forecast DOUBLE NOT NULL, 
	actual DOUBLE NOT NULL, 
	error DOUBLE NOT NULL, 
	observed_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_forecast_actual UNIQUE (model_id, series, month, method, actual), 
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

CREATE TABLE IF NOT EXISTS series_forecasts (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	generated_at DATETIME NOT NULL, 
	as_of VARCHAR(7) NOT NULL, 
	method VARCHAR(20) NOT NULL, 
	value DOUBLE NOT NULL, 
	low DOUBLE NOT NULL, 
	high DOUBLE NOT NULL, 
	PRIMARY KEY (model_id, series, region, month, method), 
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
	forecast DOUBLE NOT NULL, 
	actual DOUBLE NOT NULL, 
	error DOUBLE NOT NULL, 
	observed_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_forecast_actual UNIQUE (model_id, series, month, method, actual), 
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

CREATE TABLE IF NOT EXISTS series_forecasts (
	model_id VARCHAR(64) NOT NULL, 
	series VARCHAR(40) NOT NULL, 
	region VARCHAR(100) NOT NULL, 
	month VARCHAR(7) NOT NULL, 
	generated_at DATETIME NOT NULL, 
	as_of VARCHAR(7) NOT NULL, 
	method VARCHAR(20) NOT NULL, 
	value DOUBLE NOT NULL, 
	low DOUBLE NOT NULL, 
	high DOUBLE NOT NULL, 
	PRIMARY KEY (model_id, series, region, month, method), 
	FOREIGN KEY(model_id) REFERENCES models (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_0900_ai_ci;


USE marketmirror;
-- Optional development/operations reporting objects. Run in the selected schema as a MySQL administrator.
-- No data changes. The app uses SQLAlchemy; these objects are not required by its runtime.
CREATE OR REPLACE DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER VIEW mm_source_coverage AS
SELECT s.`key` AS source, o.region, MIN(o.month) AS first_month, MAX(o.month) AS last_month,
       COUNT(o.month) AS observation_count, s.retrieved_at
FROM sources s LEFT JOIN observations o ON o.source = s.`key`
GROUP BY s.`key`, o.region, s.retrieved_at;

CREATE OR REPLACE DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER VIEW mm_model_inventory AS
SELECT m.id, m.state, COUNT(sf.model_id) AS forecast_rows
FROM models m LEFT JOIN series_forecasts sf ON m.id = sf.model_id
GROUP BY m.id, m.state;

DROP PROCEDURE IF EXISTS mm_check_data_coverage;
DELIMITER $$
CREATE PROCEDURE mm_check_data_coverage(IN p_source VARCHAR(40))
SQL SECURITY INVOKER READS SQL DATA
BEGIN
  SELECT source, region, first_month, last_month, observation_count, retrieved_at
  FROM mm_source_coverage
  WHERE p_source IS NULL OR source = p_source
  ORDER BY source, region;
END$$
DELIMITER ;

-- No static seed rows are required by the full Market Mirror backend.
-- Application settings default in Python. The administrator is created interactively.
-- Actual sources/observations must be downloaded and validated, never fabricated.
-- After initialization, these counts are expected to be zero until data is imported.
SELECT COUNT(*) AS registered_sources FROM sources;
SELECT COUNT(*) AS market_observations FROM observations;
SELECT COUNT(*) AS model_versions FROM models;
