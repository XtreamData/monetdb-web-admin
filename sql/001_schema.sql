-- MonetDB Web Admin: history database, schema version 1
-- Database: webadmin   Schema: webadmin   Owner: user "portal"
-- All times are UTC. No passwords or passphrases are stored here.
--
-- The backend collects readings in memory and writes them once a minute
-- in one transaction, because MonetDB prefers few large writes.
-- Reading tables have no primary key on purpose, to keep writes cheap.

-- 1. What we monitor -------------------------------------------------

CREATE TABLE webadmin.servers (
  server_id     INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  server_name   VARCHAR(100) NOT NULL UNIQUE,
  host_address  VARCHAR(255) NOT NULL,
  daemon_port   INT          NOT NULL DEFAULT 50000,
  dbfarm_dir    VARCHAR(1000),
  added_at      TIMESTAMP    NOT NULL,
  removed_at    TIMESTAMP
);

CREATE TABLE webadmin.monitored_databases (
  database_id    INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  server_id      INT          NOT NULL REFERENCES webadmin.servers (server_id),
  database_name  VARCHAR(255) NOT NULL,
  first_seen_at  TIMESTAMP    NOT NULL,
  removed_at     TIMESTAMP
);

-- 2. Readings over time ----------------------------------------------

CREATE TABLE webadmin.host_metrics (
  server_id          INT       NOT NULL,
  collected_at       TIMESTAMP NOT NULL,
  cpu_pct            REAL,
  io_wait_pct        REAL,
  memory_total_bytes BIGINT,
  memory_used_bytes  BIGINT,
  disk_total_bytes   BIGINT,
  disk_used_bytes    BIGINT
);

CREATE TABLE webadmin.database_metrics (
  database_id       INT         NOT NULL,
  collected_at      TIMESTAMP   NOT NULL,
  run_state         VARCHAR(20) NOT NULL,   -- running, stopped, crashed, starting
  in_maintenance    BOOLEAN     NOT NULL,
  process_id        BIGINT,
  cpu_pct           REAL,
  resident_bytes    BIGINT,
  mapped_bytes      BIGINT,
  files_bytes       BIGINT,
  open_sessions     INT,
  queries_running   INT,
  queries_paused    INT
);

CREATE TABLE webadmin.query_history (
  database_id     INT       NOT NULL,
  query_id        BIGINT    NOT NULL,       -- id in sys.querylog_catalog
  query_owner     VARCHAR(255),
  started_at      TIMESTAMP NOT NULL,
  stopped_at      TIMESTAMP,
  query_text      CLOB      NOT NULL,
  optimizer_pipe  VARCHAR(100),
  optimize_usec   BIGINT,
  run_usec        BIGINT,
  ship_usec       BIGINT,
  result_tuples   BIGINT,
  cpu_pct         INT,
  io_wait_pct     INT
);

CREATE TABLE webadmin.table_sizes (         -- once a day
  database_id    INT           NOT NULL,
  measured_on    DATE          NOT NULL,
  schema_name    VARCHAR(1024) NOT NULL,
  table_name     VARCHAR(1024) NOT NULL,
  tuple_count    BIGINT,
  columns_bytes  BIGINT,
  strings_bytes  BIGINT,
  indexes_bytes  BIGINT
);

-- 3. Alerts ----------------------------------------------------------

CREATE TABLE webadmin.alert_rules (
  rule_id        INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rule_name      VARCHAR(200) NOT NULL,
  metric_name    VARCHAR(100) NOT NULL,     -- such as memory_used_pct
  comparison     VARCHAR(2)   NOT NULL,     -- > or <
  threshold      DOUBLE       NOT NULL,
  severity       VARCHAR(20)  NOT NULL,     -- warning or critical
  is_enabled     BOOLEAN      NOT NULL DEFAULT TRUE
);

CREATE TABLE webadmin.alerts (
  alert_id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rule_id          INT REFERENCES webadmin.alert_rules (rule_id),
  server_id        INT NOT NULL REFERENCES webadmin.servers (server_id),
  database_id      INT REFERENCES webadmin.monitored_databases (database_id),
  raised_at        TIMESTAMP     NOT NULL,
  cleared_at       TIMESTAMP,
  alert_message    VARCHAR(2000) NOT NULL,
  acknowledged_by  VARCHAR(255)
);

-- 4. Scheduled work --------------------------------------------------

CREATE TABLE webadmin.jobs (
  job_id          INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  database_id     INT          NOT NULL REFERENCES webadmin.monitored_databases (database_id),
  job_kind        VARCHAR(50)  NOT NULL,    -- snapshot, analyze or vacuum
  cron_schedule   VARCHAR(100) NOT NULL,
  keep_latest     INT,                      -- snapshots to keep
  is_enabled      BOOLEAN      NOT NULL DEFAULT TRUE
);

CREATE TABLE webadmin.job_runs (
  run_id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id          INT         NOT NULL REFERENCES webadmin.jobs (job_id),
  started_at      TIMESTAMP   NOT NULL,
  finished_at     TIMESTAMP,
  outcome         VARCHAR(20) NOT NULL,     -- running, succeeded or failed
  output_message  CLOB
);

-- 5. Who did what ----------------------------------------------------

CREATE TABLE webadmin.audit_log (
  audit_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  happened_at    TIMESTAMP    NOT NULL,
  portal_user    VARCHAR(255) NOT NULL,
  server_id      INT,
  database_id    INT,
  action_name    VARCHAR(100) NOT NULL,     -- such as stop_database
  command_text   CLOB,                      -- secrets are masked first
  outcome        VARCHAR(20)  NOT NULL,
  error_message  CLOB
);
