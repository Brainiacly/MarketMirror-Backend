SET FOREIGN_KEY_CHECKS = 0;

DROP TABLE IF EXISTS
  admin_sessions,
  admins,
  automation_settings,
  events,
  forecast_evaluations,
  forecasts,
  held_revisions,
  maintenance_notices,
  models,
  notifications,
  observation_revisions,
  observations,
  recovery_codes,
  series_forecasts,
  sources,
  surveys,
  test_runs;

SET FOREIGN_KEY_CHECKS = 1;

SHOW TABLES;
