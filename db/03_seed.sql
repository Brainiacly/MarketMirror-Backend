-- /db/03_seed.sql
-- Rebuild 3 of 3, safe to run again: the reference rows the app needs (market data, settings and accounts are never inserted here).
USE `marketmirror`;

-- How each kind of estimated month is worked out, and from which series.
INSERT IGNORE INTO estimate_methods (series, method, source) VALUES
  ('home', 'Linear interpolation', 'home'),
  ('home', 'Compound growth interpolation', 'home'),
  ('home', 'Last value carried forward', 'home'),
  ('home_lower', 'Linear interpolation', 'home_lower'),
  ('home_lower', 'Compound growth interpolation', 'home_lower'),
  ('home_lower', 'Last value carried forward', 'home_lower'),
  ('home_upper', 'Linear interpolation', 'home_upper'),
  ('home_upper', 'Compound growth interpolation', 'home_upper'),
  ('home_upper', 'Last value carried forward', 'home_upper'),
  ('rent', 'Linear interpolation', 'rent'),
  ('rent', 'Compound growth interpolation', 'rent'),
  ('rent', 'Last value carried forward', 'rent'),
  ('stock', 'Linear interpolation', 'stock'),
  ('stock', 'Compound growth interpolation', 'stock'),
  ('stock', 'Last value carried forward', 'stock'),
  ('rate30', 'Linear interpolation', 'rate30'),
  ('rate30', 'Compound growth interpolation', 'rate30'),
  ('rate30', 'Last value carried forward', 'rate30'),
  ('rate15', 'Linear interpolation', 'rate15'),
  ('rate15', 'Compound growth interpolation', 'rate15'),
  ('rate15', 'Last value carried forward', 'rate15'),
  ('cpi', 'Linear interpolation', 'cpi'),
  ('cpi', 'Compound growth interpolation', 'cpi'),
  ('cpi', 'Last value carried forward', 'cpi'),
  ('home', 'FHFA index scaled to Zillow home value', 'fhfa'),
  ('home_lower', 'FHFA index scaled to Zillow home value', 'fhfa'),
  ('home_upper', 'FHFA index scaled to Zillow home value', 'fhfa'),
  ('rent', 'Mean rent-to-home-value ratio', 'rent');

-- Check: 28 estimate methods and no other rows yet.
SELECT 'estimate_methods' AS table_name, COUNT(*) AS row_count FROM estimate_methods
UNION ALL SELECT 'sources', COUNT(*) FROM sources
UNION ALL SELECT 'observations', COUNT(*) FROM observations
UNION ALL SELECT 'models', COUNT(*) FROM models
UNION ALL SELECT 'admins', COUNT(*) FROM admins;
