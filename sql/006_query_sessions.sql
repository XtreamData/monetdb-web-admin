-- Schema version 6: which session ran a query. MonetDB uses session numbers again, so the sign-in time tells them apart.
-- The column outcome can now also hold: failed

ALTER TABLE webadmin.query_history ADD COLUMN session_id INT;
ALTER TABLE webadmin.query_history ADD COLUMN session_login TIMESTAMP;
