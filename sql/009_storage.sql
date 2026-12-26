-- Schema version 9: when the sizes of tables were measured. The sizes themselves are in table_sizes.
-- A day with a row here and none in table_sizes is a database without tables, and not a day that was missed.

CREATE TABLE webadmin.size_measurements (
  database_id  INT        NOT NULL,
  measured_on  DATE       NOT NULL,
  measured_at  TIMESTAMP  NOT NULL
);
