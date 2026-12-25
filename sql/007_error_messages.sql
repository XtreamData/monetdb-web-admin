-- Schema version 7: why a query failed. The message comes from MonetDB's server log.

ALTER TABLE webadmin.query_history ADD COLUMN error_message VARCHAR(2000);
