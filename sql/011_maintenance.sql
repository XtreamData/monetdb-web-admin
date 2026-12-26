-- Schema version 11: what table maintenance did, one row for each table. The schedule is in webadmin.jobs.

CREATE TABLE webadmin.maintenance_runs (
  run_id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  database_id    INT           NOT NULL,
  job_kind       VARCHAR(50)   NOT NULL,    -- analyze or vacuum
  schema_name    VARCHAR(1024),             -- empty when it is about all tables
  table_name     VARCHAR(1024),
  started_at     TIMESTAMP     NOT NULL,
  finished_at    TIMESTAMP     NOT NULL,
  outcome        VARCHAR(20)   NOT NULL,    -- succeeded, failed or skipped
  error_message  CLOB,
  freed_bytes    BIGINT,
  started_by     VARCHAR(255)  NOT NULL     -- a portal user, or Schedule
);
