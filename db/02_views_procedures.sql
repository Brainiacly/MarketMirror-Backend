-- /db/02_views_procedures.sql
-- Rebuild 2 of 3, safe to run again: reporting views and procedures for checking the data by hand. The application does not need them.
USE `marketmirror`;

-- Each download file: where it comes from, its newest loaded update, and the months stored for its series.
CREATE OR REPLACE DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER VIEW mm_source_coverage AS
SELECT s.source_id AS source, s.url, u.retrieved_at, MIN(o.month) AS first_month, MAX(o.month) AS last_month, COUNT(o.month) AS months
FROM data_sources s
JOIN market_series ms ON ms.source_id = s.source_id
LEFT JOIN data_updates u ON u.update_id = (SELECT MAX(x.update_id) FROM data_updates x WHERE x.source_id = s.source_id AND x.result = 'loaded')
LEFT JOIN observations o ON o.series_id = ms.series_id
GROUP BY s.source_id, s.url, u.retrieved_at;

-- Each saved LSTM version: its state (its newest decision), recipe and inputs.
CREATE OR REPLACE DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER VIEW mm_model_overview AS
SELECT v.version_id, m.label, m.created_at,
       COALESCE((SELECT d.decision FROM version_decisions d WHERE d.version_id = v.version_id ORDER BY d.decision_id DESC LIMIT 1), 'candidate') AS state,
       v.train_through, v.validation_through, v.lookback, v.hidden, v.layers, v.learning_rate, v.epochs_run,
       (SELECT COUNT(*) FROM model_features f WHERE f.version_id = v.version_id) AS inputs,
       (SELECT COUNT(*) FROM forecast_runs r WHERE r.made_with = v.version_id) AS forecast_runs
FROM lstm_versions v JOIN model_versions m ON m.version_id = v.version_id;

-- How far each published forecast was from the actual value published later (percent, or points for stock returns).
CREATE OR REPLACE DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER VIEW mm_forecast_accuracy AS
SELECT r.made_with AS model, ms.code AS series, f.target_month, mv.kind AS method, f.value AS forecast, k.actual, k.observed_at,
       CASE WHEN ms.code = 'stock' THEN ABS(f.value - k.actual) * 100 ELSE ABS(f.value / k.actual - 1) * 100 END AS error
FROM forecast_checks k
JOIN forecasts f ON f.run_id = k.run_id AND f.target_month = k.target_month
JOIN forecast_runs r ON r.run_id = f.run_id
JOIN market_series ms ON ms.series_id = r.series_id
JOIN model_versions mv ON mv.version_id = r.version_id;

-- Problem reports from visitors that are not resolved yet, newest first.
CREATE OR REPLACE DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER VIEW mm_open_problem_reports AS
SELECT p.report_id, p.submitted_at, c.label AS category, s.label AS status, p.message, p.team_note
FROM problem_reports p JOIN report_categories c ON c.category = p.category JOIN report_statuses s ON s.status = p.status
WHERE p.status <> 'resolved' ORDER BY p.submitted_at DESC;

DROP PROCEDURE IF EXISTS mm_check_data_coverage;
DROP PROCEDURE IF EXISTS mm_model_details;
DELIMITER //
-- CALL mm_check_data_coverage(NULL) lists every series; give a series code (for example 'home') for one.
CREATE DEFINER = 'marketmirror_app'@'127.0.0.1' PROCEDURE mm_check_data_coverage(IN p_series VARCHAR(40))
SQL SECURITY INVOKER
BEGIN
  SELECT ms.code AS series, MIN(o.month) AS first_month, MAX(o.month) AS last_month, COUNT(o.month) AS months
  FROM market_series ms LEFT JOIN observations o ON o.series_id = ms.series_id
  WHERE p_series IS NULL OR ms.code = p_series
  GROUP BY ms.code ORDER BY ms.code;
END //
-- CALL mm_model_details('<version id>'): the model's decisions, inputs and test errors.
CREATE DEFINER = 'marketmirror_app'@'127.0.0.1' PROCEDURE mm_model_details(IN p_model VARCHAR(64))
SQL SECURITY INVOKER
BEGIN
  SELECT decision, decided_at, note FROM version_decisions WHERE version_id = p_model ORDER BY decision_id;
  SELECT f.position, ms.code AS input, f.mean, f.sd FROM model_features f JOIN market_series ms ON ms.series_id = f.series_id
  WHERE f.version_id = p_model ORDER BY f.position;
  SELECT ms.code AS series, e.horizon_months, e.period_no, e.method_version_id, e.error
  FROM evaluations v JOIN evaluation_errors e ON e.evaluation_id = v.evaluation_id JOIN market_series ms ON ms.series_id = e.series_id
  WHERE v.candidate_version_id = p_model ORDER BY ms.code, e.period_no, e.method_version_id;
END //
DELIMITER ;
