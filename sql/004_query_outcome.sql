-- Schema version 4: MonetDB does not log a stopped query, so the portal adds it to the history itself

ALTER TABLE webadmin.query_history ADD COLUMN outcome VARCHAR(20);   -- empty: finished; stopped: stopped in the portal
