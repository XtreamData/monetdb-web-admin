-- Schema version 5: the alert rules, and a key to recognise an alert that is still open

ALTER TABLE webadmin.alerts ADD COLUMN alert_key VARCHAR(600);
ALTER TABLE webadmin.alerts ADD COLUMN severity VARCHAR(20);

INSERT INTO webadmin.alert_rules (rule_name, metric_name, comparison, threshold, severity) VALUES
  ('A query runs for too long', 'long_query_minutes', '>', 10, 'warning'),
  ('Little free space on the data disk', 'disk_free_pct', '<', 15, 'critical'),
  ('The data disk fills up quickly', 'disk_growth_gb', '>', 20, 'warning'),
  ('Memory is almost full', 'memory_used_pct', '>', 85, 'warning'),
  ('A database has crashed', 'database_crashed', '>', 0, 'critical');
