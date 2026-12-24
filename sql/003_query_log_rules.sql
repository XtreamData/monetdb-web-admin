-- Schema version 3: for which databases query history is collected

CREATE TABLE webadmin.query_log_rules (
  database_name  VARCHAR(255) NOT NULL PRIMARY KEY,
  is_enabled     BOOLEAN      NOT NULL,
  minimum_ms     INT          NOT NULL,     -- shorter queries are not kept
  changed_at     TIMESTAMP    NOT NULL,
  changed_by     VARCHAR(100) NOT NULL
);
