-- Schema version 8: where a query came from. MonetDB sees the address itself. Host and application are what the client says.
-- The column outcome can now also hold: ended. That is a query MonetDB does not log, so its result is unknown.

ALTER TABLE webadmin.query_history ADD COLUMN client_address VARCHAR(255);
ALTER TABLE webadmin.query_history ADD COLUMN client_host VARCHAR(255);
ALTER TABLE webadmin.query_history ADD COLUMN client_application VARCHAR(255);
