-- /db/02_views_procedures.sql
-- Rebuild 2 of 3, safe to run again: reporting views and procedures for checking the data by hand (owned by the app account so its backups restore).
USE `marketmirror`;

-- Each data source: where it came from, when it was last downloaded, and the months it covers.
CREATE OR REPLACE DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER VIEW mm_source_coverage AS
SELECT s.`key` AS source, s.url, s.retrieved_at, o.region,
       MIN(o.month) AS first_month, MAX(o.month) AS last_month, COUNT(o.month) AS months
FROM sources s LEFT JOIN observations o ON o.source = s.`key`
GROUP BY s.`key`, s.url, s.retrieved_at, o.region;

-- Each saved model: its state, settings, test outcome and how many inputs and tested series it has.
CREATE OR REPLACE DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER VIEW mm_model_overview AS
SELECT m.id, m.state, m.trained_at, m.tested_at, m.eligible, m.epochs, m.hidden, m.layers, m.lookback, m.learning_rate,
       m.continued_from,
       (SELECT COUNT(*) FROM model_features f WHERE f.model_id = m.id) AS inputs,
       (SELECT GROUP_CONCAT(f.feature ORDER BY f.position SEPARATOR ', ') FROM model_features f WHERE f.model_id = m.id) AS input_names,
       (SELECT COUNT(*) FROM model_series_results r WHERE r.model_id = m.id AND r.method = 'lstm') AS series_using_lstm,
       (SELECT COUNT(*) FROM series_forecasts sf WHERE sf.model_id = m.id) AS stored_forecast_rows
FROM models m;

-- The published data version the site uses now, with its counts.
CREATE OR REPLACE DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER VIEW mm_published_version AS
SELECT v.id AS version, v.created_at, v.model_id, v.data_sha256,
       (SELECT COUNT(*) FROM market_estimates e WHERE e.version_id = v.id) AS estimated_months,
       (SELECT COUNT(*) FROM market_forecasts f WHERE f.version_id = v.id) AS forecast_months
FROM market_versions v
JOIN automation_settings a ON a.`key` = 'prepared_market_active' AND JSON_UNQUOTE(JSON_EXTRACT(a.payload, '$.version')) = v.id;

-- How far each model's forecasts were from the actual values published later (percent, or points for stock returns).
CREATE OR REPLACE DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER VIEW mm_forecast_accuracy AS
SELECT fe.model_id, fe.series, fe.month, fe.method, sf.value AS forecast, fe.actual, fe.observed_at,
       CASE WHEN fe.series = 'stock' THEN ABS(sf.value - fe.actual) * 100 ELSE ABS(sf.value / fe.actual - 1) * 100 END AS error
FROM forecast_evaluations fe
JOIN series_forecasts sf ON sf.model_id = fe.model_id AND sf.series = fe.series AND sf.month = fe.month AND sf.method = fe.method;

-- Visitor problem reports that still need attention, oldest first.
CREATE OR REPLACE DEFINER = 'marketmirror_app'@'127.0.0.1' SQL SECURITY INVOKER VIEW mm_open_problem_reports AS
SELECT v.id, v.created_at, v.category, v.status, v.message, v.note, n.acknowledged AS alert_cleared
FROM visitor_reports v LEFT JOIN notifications n ON n.id = v.notification_id
WHERE v.status IN ('new', 'progress');

DROP PROCEDURE IF EXISTS mm_check_data_coverage;
DROP PROCEDURE IF EXISTS mm_model_details;
DELIMITER $$
-- Months covered by one source, or by every source when called with NULL: CALL mm_check_data_coverage('home');
CREATE DEFINER = 'marketmirror_app'@'127.0.0.1' PROCEDURE mm_check_data_coverage(IN p_source VARCHAR(40))
SQL SECURITY INVOKER READS SQL DATA
BEGIN
  SELECT source, region, first_month, last_month, months, retrieved_at
  FROM mm_source_coverage
  WHERE p_source IS NULL OR source = p_source
  ORDER BY source, region;
END$$

-- One model's facts, inputs and per-series results: CALL mm_model_details('<model id>');
CREATE DEFINER = 'marketmirror_app'@'127.0.0.1' PROCEDURE mm_model_details(IN p_model VARCHAR(64))
SQL SECURITY INVOKER READS SQL DATA
BEGIN
  SELECT * FROM mm_model_overview WHERE id = p_model;
  SELECT position, feature, mean, sd FROM model_features WHERE model_id = p_model ORDER BY position;
  SELECT series, method, lstm_error, baseline_error, error_limit, reason FROM model_series_results WHERE model_id = p_model ORDER BY series;
  SELECT name FROM model_reports WHERE model_id = p_model ORDER BY name;
END$$
DELIMITER ;
