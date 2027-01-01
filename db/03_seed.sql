-- /db/03_seed.sql
-- Rebuild 3 of 3, safe to run again: the fixed rows the app needs from the start (places, series, lookups and default settings).
-- No market data or accounts are inserted. The server also adds any missing fixed row every time it starts.
USE `marketmirror`;

INSERT IGNORE INTO `acceptance_policies` (`policy_id`, `effective_from`, `note`, `must_beat_baseline`, `baseline_margin_pct`, `tolerance_pct`, `downturn_allowance_pct`) VALUES
  (1, '2026-01-01 00:00:00', 'Market Mirror defaults', 1, 0.0, 0.0, 0.0);

INSERT IGNORE INTO `calculation_values` (`name`, `category`, `label`, `unit`, `value`, `default_value`, `min_value`, `max_value`) VALUES
  ('closing', 'closing', 'Closing costs', 'fraction', 0.03, 0.03, 0.0, 0.2),
  ('selling', 'selling', 'Selling costs', 'fraction', 0.06, 0.06, 0.0, 0.2),
  ('tax', 'ownership', 'Property tax', 'fraction', 0.012, 0.012, 0.0, 0.05),
  ('maintenance', 'ownership', 'Upkeep', 'fraction', 0.01, 0.01, 0.0, 0.05),
  ('insurance', 'ownership', 'Home insurance', 'USD/year', 1800.0, 1800.0, 0.0, 20000.0),
  ('renter_insurance', 'renting', 'Renters insurance', 'USD/year', 240.0, 240.0, 0.0, 5000.0),
  ('conventional_pmi', 'mortgage', 'Conventional mortgage insurance (PMI)', 'fraction', 0.005, 0.005, 0.0, 0.03),
  ('conventional_pmi_threshold', 'mortgage', 'PMI ends at this down payment', 'fraction', 0.2, 0.2, 0.0, 0.5),
  ('conventional_min_down', 'mortgage', 'Conventional minimum down payment', 'fraction', 0.03, 0.03, 0.0, 0.5),
  ('fha_upfront', 'mortgage', 'FHA upfront mortgage insurance', 'fraction', 0.0175, 0.0175, 0.0, 0.05),
  ('fha_min_down', 'mortgage', 'FHA minimum down payment', 'fraction', 0.035, 0.035, 0.0, 0.5),
  ('fha_high_balance', 'mortgage', 'FHA high-balance threshold', 'USD', 726200.0, 726200.0, 0.0, 5000000.0),
  ('va_fee_low', 'va_loan', 'VA funding fee, under 5% down', 'fraction', 0.0215, 0.0215, 0.0, 0.05),
  ('va_fee_mid', 'va_loan', 'VA funding fee, 5% to under 10% down', 'fraction', 0.015, 0.015, 0.0, 0.05),
  ('va_fee_high', 'va_loan', 'VA funding fee, 10% or more down', 'fraction', 0.0125, 0.0125, 0.0, 0.05),
  ('low_cash_margin', 'checks', 'Low-cash margin', 'USD', 10000.0, 10000.0, 0.0, 1000000.0);

INSERT IGNORE INTO `check_types` (`check_code`, `description`, `mandatory`) VALUES
  ('error_limit', 'The forecast error is within the allowed error for its measure.', 1),
  ('beats_baseline', 'The LSTM forecast beats the simpler baseline, or is within the allowed margin of it.', 1),
  ('verified_months', 'Enough verified months were tested.', 1),
  ('downturn', 'The error in the downturn test period is within the downturn allowance.', 1),
  ('reproduced', 'The saved model file gives the same forecasts when loaded again.', 1),
  ('compatible', 'The model reads the current input series in the same order and scale.', 1);

INSERT IGNORE INTO `data_sources` (`source_id`, `name`, `publisher`, `url`, `frequency`) VALUES
  ('home', 'Zillow Home Value Index (middle price level)', 'Zillow', 'https://www.zillow.com/research/data/', 'monthly'),
  ('home_lower', 'Zillow Home Value Index (lower price level)', 'Zillow', 'https://www.zillow.com/research/data/', 'monthly'),
  ('home_upper', 'Zillow Home Value Index (upper price level)', 'Zillow', 'https://www.zillow.com/research/data/', 'monthly'),
  ('rent', 'Zillow Observed Rent Index', 'Zillow', 'https://www.zillow.com/research/data/', 'monthly'),
  ('rate30', '30-year fixed mortgage rate (MORTGAGE30US)', 'Freddie Mac through FRED', 'https://fred.stlouisfed.org/series/MORTGAGE30US', 'weekly'),
  ('rate15', '15-year fixed mortgage rate (MORTGAGE15US)', 'Freddie Mac through FRED', 'https://fred.stlouisfed.org/series/MORTGAGE15US', 'weekly'),
  ('cpi', 'Consumer Price Index (CPIAUCSL)', 'U.S. Bureau of Labor Statistics through FRED', 'https://www.bls.gov/cpi/', 'monthly'),
  ('stock', 'Stock market total returns', 'Robert Shiller, Yale University', 'http://www.econ.yale.edu/~shiller/data.htm', 'monthly'),
  ('fhfa', 'House Price Index', 'Federal Housing Finance Agency', 'https://www.fhfa.gov/data/hpi', 'quarterly'),
  ('yield10', '10-year Treasury yield', 'FRED', 'https://fred.stlouisfed.org/series/GS10', 'monthly'),
  ('unemployment_us', 'Unemployment rate (U.S.)', 'FRED', 'https://fred.stlouisfed.org/series/UNRATE', 'monthly'),
  ('unemployment_sd', 'Unemployment rate (San Diego)', 'FRED', 'https://fred.stlouisfed.org/series/SAND706UR', 'monthly'),
  ('recession', 'Recession months', 'FRED', 'https://fred.stlouisfed.org/series/USREC', 'monthly'),
  ('permits_sd', 'Building permits (San Diego)', 'FRED', 'https://fred.stlouisfed.org/series/SAND706BPPRIVSA', 'monthly'),
  ('supply_new', 'Months of supply of new homes', 'FRED', 'https://fred.stlouisfed.org/series/MSACSR', 'monthly'),
  ('gas_west', 'Gas price (West Coast, incl. California)', 'FRED', 'https://fred.stlouisfed.org/series/GASREGWCM', 'monthly'),
  ('treasury_long', 'Long-term Treasury rate (since 1871)', 'Robert Shiller, Yale University', 'https://shillerdata.com/', 'monthly'),
  ('cape', 'Stock valuation (CAPE)', 'Robert Shiller, Yale University', 'https://shillerdata.com/', 'monthly'),
  ('dividend_yield', 'Stock dividend yield', 'Robert Shiller, Yale University', 'https://shillerdata.com/', 'monthly'),
  ('rent_cpi_sd', 'Rent index (San Diego, BLS)', 'FRED', 'https://fred.stlouisfed.org/series/CUUSA424SEHA', 'monthly'),
  ('rent_cpi_us', 'Rent index (U.S., BLS)', 'FRED', 'https://fred.stlouisfed.org/series/CUUR0000SEHA', 'monthly');

INSERT IGNORE INTO `forecast_settings` (`settings_id`, `years_past_data`) VALUES
  (1, 10);

INSERT IGNORE INTO `horizons` (`horizon_months`) VALUES
  (1),
  (12),
  (24),
  (36),
  (60),
  (120);

INSERT IGNORE INTO `job_settings` (`settings_id`, `parallel_limit`, `memory_ceiling_pct`, `auto_test`, `next_training_seed`, `next_seed_from`, `cleanup_enabled`, `cleanup_keep`, `cleanup_older_than_days`, `cleanup_every_days`, `cleanup_last_run`) VALUES
  (1, 2, 85, 1, NULL, NULL, 0, 10, 90, 7, NULL);

INSERT IGNORE INTO `loan_terms` (`term_years`) VALUES
  (10),
  (15),
  (20),
  (25),
  (30);

INSERT IGNORE INTO `measures` (`measure`, `label`, `unit`, `error_metric`, `baseline_method`) VALUES
  ('home', 'Home value', 'USD', 'MAPE', 'Last value carried forward'),
  ('rent', 'Rent', 'USD/month', 'MAPE', 'Last value carried forward'),
  ('stock', 'Stock market total return', 'percentage points', 'Absolute error', 'Long-run average return'),
  ('cpi', 'Consumer Price Index', 'index', 'MAPE', 'Ten-year published average'),
  ('rate', 'Mortgage rate', 'percent', 'Absolute error', 'Last published rate held steady'),
  ('hpi', 'House Price Index', 'index', 'MAPE', 'Seasonal naive with trend'),
  ('yield10', '10-year Treasury yield', 'percent', 'Not forecast', 'Not forecast'),
  ('unemployment_us', 'Unemployment rate (U.S.)', 'percent', 'Not forecast', 'Not forecast'),
  ('unemployment_sd', 'Unemployment rate (San Diego)', 'percent', 'Not forecast', 'Not forecast'),
  ('recession', 'Recession months', '1 = recession, 0 = e', 'Not forecast', 'Not forecast'),
  ('permits_sd', 'Building permits (San Diego)', 'housing units, seaso', 'Not forecast', 'Not forecast'),
  ('supply_new', 'Months of supply of new homes', 'months', 'Not forecast', 'Not forecast'),
  ('gas_west', 'Gas price (West Coast, incl. California)', 'dollars per gallon', 'Not forecast', 'Not forecast'),
  ('treasury_long', 'Long-term Treasury rate (since 1871)', 'percent', 'Not forecast', 'Not forecast'),
  ('cape', 'Stock valuation (CAPE)', 'ratio', 'Not forecast', 'Not forecast'),
  ('dividend_yield', 'Stock dividend yield', 'percent', 'Not forecast', 'Not forecast'),
  ('rent_cpi_sd', 'Rent index (San Diego, BLS)', 'index', 'Not forecast', 'Not forecast'),
  ('rent_cpi_us', 'Rent index (U.S., BLS)', 'index', 'Not forecast', 'Not forecast');

INSERT IGNORE INTO `regions` (`region_id`, `name`, `state`, `kind`) VALUES
  (1, 'San Diego', 'CA', 'metro'),
  (2, 'United States', NULL, 'nation');

INSERT IGNORE INTO `report_categories` (`category`, `label`) VALUES
  ('general', 'General'),
  ('calculation', 'A result looks wrong'),
  ('data', 'Data or dates'),
  ('accessibility', 'Accessibility');

INSERT IGNORE INTO `report_statuses` (`status`, `label`) VALUES
  ('new', 'New'),
  ('progress', 'In progress'),
  ('resolved', 'Resolved');

INSERT IGNORE INTO `site_fonts` (`font_group`, `family`, `size`, `weight`) VALUES
  ('title', 'site', 22, 700),
  ('header', 'site', 16, 600),
  ('sidebar', 'site', 15, 600);

INSERT IGNORE INTO `site_settings` (`settings_id`, `public_view`, `default_theme`, `beta_layout`, `title_align`, `admin_sidebar`) VALUES
  (1, 'modern', 'day', 0, 'center', 'both');

INSERT IGNORE INTO `system_settings` (`settings_id`, `refresh_day`, `weekly_test_day`, `weekly_test_time`, `gap_limit_months`, `email_enabled`, `time_zone`, `refresh_time`, `auto_download`, `train_after_new_data`, `gap_method`, `revision_share`, `revision_stock_points`, `calculation_preset`, `active_market`, `last_checked_at`, `last_trained_at`, `weekly_slot`, `weekly_completed_at`, `weekly_exit_code`, `weekly_observations`) VALUES
  (1, 20, 6, '00:00', 2, 0, 'America/Los_Angeles', '00:00', 1, 1, 'linear', 0.5, 0.1, 'report', NULL, NULL, NULL, NULL, NULL, NULL, NULL);

INSERT IGNORE INTO `training_settings` (`settings_id`, `epochs`, `learning_rate`, `hidden`, `layers`, `lookback`, `bias`, `bias_init`, `patience`, `max_epochs`, `min_epochs`, `checkpoint_recent`, `checkpoint_best`, `recovery_attempts`, `recovery_factor`, `automatic`, `output_head`, `weight_min`, `weight_max`, `bias_min`, `bias_max`, `optimizer`, `start_from`, `train_for`, `weight_mode`, `weight_scope`, `weight_value`, `weight_nodes`, `weight_each`, `bias_mode`, `bias_scope`, `bias_value`, `bias_nodes`, `bias_each`, `adam_beta1`, `adam_beta2`, `adam_epsilon`, `weight_decay`) VALUES
  (1, 1000, 0.0001, 32, 1, 24, 1, 0.0, 20, 0, 100, 5, 5, 3, 0.5, 1, 'linear', -0.18, 0.18, -0.18, 0.18, 'adam', 'zero', 'month', 'random', 'all', 0.0, '', '', 'random', 'all', 0.0, '', '', 0.9, 0.999, 1e-08, 0.0);

INSERT IGNORE INTO `market_series` (`series_id`, `measure`, `region_id`, `source_id`, `code`, `price_level`) VALUES
  (1, 'home', 1, 'home', 'home', 'middle'),
  (2, 'home', 1, 'home_lower', 'home_lower', 'lower'),
  (3, 'home', 1, 'home_upper', 'home_upper', 'upper'),
  (4, 'rent', 1, 'rent', 'rent', NULL),
  (5, 'rate', 2, 'rate30', 'rate30', NULL),
  (6, 'rate', 2, 'rate15', 'rate15', NULL),
  (7, 'cpi', 2, 'cpi', 'cpi', NULL),
  (8, 'stock', 2, 'stock', 'stock', NULL),
  (9, 'hpi', 1, 'fhfa', 'fhfa', NULL),
  (10, 'yield10', 2, 'yield10', 'yield10', NULL),
  (11, 'unemployment_us', 2, 'unemployment_us', 'unemployment_us', NULL),
  (12, 'unemployment_sd', 1, 'unemployment_sd', 'unemployment_sd', NULL),
  (13, 'recession', 2, 'recession', 'recession', NULL),
  (14, 'permits_sd', 1, 'permits_sd', 'permits_sd', NULL),
  (15, 'supply_new', 2, 'supply_new', 'supply_new', NULL),
  (16, 'gas_west', 2, 'gas_west', 'gas_west', NULL),
  (17, 'treasury_long', 2, 'treasury_long', 'treasury_long', NULL),
  (18, 'cape', 2, 'cape', 'cape', NULL),
  (19, 'dividend_yield', 2, 'dividend_yield', 'dividend_yield', NULL),
  (20, 'rent_cpi_sd', 1, 'rent_cpi_sd', 'rent_cpi_sd', NULL),
  (21, 'rent_cpi_us', 2, 'rent_cpi_us', 'rent_cpi_us', NULL);

INSERT IGNORE INTO `policy_horizons` (`policy_id`, `horizon_months`) VALUES
  (1, 12),
  (1, 24),
  (1, 36),
  (1, 60),
  (1, 120);

INSERT IGNORE INTO `layout_items` (`page`, `item`, `shown`, `position`, `image_id`) VALUES
  ('header', 'brand', 1, 0, NULL),
  ('header', 'title', 1, 1, NULL),
  ('header', 'theme', 1, 2, NULL),
  ('sidebar', 'home', 1, 0, NULL),
  ('sidebar', 'compare', 1, 1, NULL),
  ('sidebar', 'results', 1, 2, NULL),
  ('sidebar', 'runs', 1, 3, NULL),
  ('sidebar', 'divider-1', 1, 4, NULL),
  ('sidebar', 'help', 1, 5, NULL),
  ('sidebar', 'status', 1, 6, NULL),
  ('sidebar', 'divider-2', 1, 7, NULL),
  ('sidebar', 'problem', 1, 8, NULL);

INSERT IGNORE INTO `policy_limits` (`policy_id`, `measure`, `horizon_months`, `max_error`, `min_verified_months`) VALUES
  (1, 'home', 12, 5.0, NULL),
  (1, 'home', 24, 8.0, NULL),
  (1, 'home', 36, 10.0, NULL),
  (1, 'home', 60, 15.0, NULL),
  (1, 'home', 120, 25.0, NULL),
  (1, 'rent', 12, 6.0, NULL),
  (1, 'rent', 24, 9.0, NULL),
  (1, 'rent', 36, 12.0, NULL),
  (1, 'rent', 60, 16.0, NULL),
  (1, 'rent', 120, 25.0, NULL),
  (1, 'stock', 12, 4.0, NULL),
  (1, 'stock', 24, 4.0, NULL),
  (1, 'stock', 36, 4.0, NULL),
  (1, 'stock', 60, 4.0, NULL),
  (1, 'stock', 120, 4.0, NULL);

-- Check: each count matches its expected value.
SELECT 'acceptance_policies' AS table_name, COUNT(*) AS row_count, 1 AS expected FROM `acceptance_policies`
UNION ALL SELECT 'calculation_values' AS table_name, COUNT(*) AS row_count, 16 AS expected FROM `calculation_values`
UNION ALL SELECT 'check_types' AS table_name, COUNT(*) AS row_count, 6 AS expected FROM `check_types`
UNION ALL SELECT 'data_sources' AS table_name, COUNT(*) AS row_count, 21 AS expected FROM `data_sources`
UNION ALL SELECT 'forecast_settings' AS table_name, COUNT(*) AS row_count, 1 AS expected FROM `forecast_settings`
UNION ALL SELECT 'horizons' AS table_name, COUNT(*) AS row_count, 6 AS expected FROM `horizons`
UNION ALL SELECT 'job_settings' AS table_name, COUNT(*) AS row_count, 1 AS expected FROM `job_settings`
UNION ALL SELECT 'loan_terms' AS table_name, COUNT(*) AS row_count, 5 AS expected FROM `loan_terms`
UNION ALL SELECT 'measures' AS table_name, COUNT(*) AS row_count, 18 AS expected FROM `measures`
UNION ALL SELECT 'regions' AS table_name, COUNT(*) AS row_count, 2 AS expected FROM `regions`
UNION ALL SELECT 'report_categories' AS table_name, COUNT(*) AS row_count, 4 AS expected FROM `report_categories`
UNION ALL SELECT 'report_statuses' AS table_name, COUNT(*) AS row_count, 3 AS expected FROM `report_statuses`
UNION ALL SELECT 'site_fonts' AS table_name, COUNT(*) AS row_count, 3 AS expected FROM `site_fonts`
UNION ALL SELECT 'site_settings' AS table_name, COUNT(*) AS row_count, 1 AS expected FROM `site_settings`
UNION ALL SELECT 'system_settings' AS table_name, COUNT(*) AS row_count, 1 AS expected FROM `system_settings`
UNION ALL SELECT 'training_settings' AS table_name, COUNT(*) AS row_count, 1 AS expected FROM `training_settings`
UNION ALL SELECT 'market_series' AS table_name, COUNT(*) AS row_count, 21 AS expected FROM `market_series`
UNION ALL SELECT 'policy_horizons' AS table_name, COUNT(*) AS row_count, 5 AS expected FROM `policy_horizons`
UNION ALL SELECT 'layout_items' AS table_name, COUNT(*) AS row_count, 12 AS expected FROM `layout_items`
UNION ALL SELECT 'policy_limits' AS table_name, COUNT(*) AS row_count, 15 AS expected FROM `policy_limits`;
