-- Schema version 13: when MonetDB's detailed logging was on. A row without ended_at is on now.

CREATE TABLE webadmin.detailed_logging (
  token          VARCHAR(64)   NOT NULL PRIMARY KEY,    -- the helper knows it by this
  database_name  VARCHAR(255)  NOT NULL,
  what_kind      VARCHAR(20)   NOT NULL,    -- queries, saving, files or loading
  minutes        INT           NOT NULL,
  started_at     TIMESTAMP     NOT NULL,
  started_by     VARCHAR(255)  NOT NULL,
  ended_at       TIMESTAMP,
  end_reason     VARCHAR(300)               -- time, disk, database, helper, or user: and a name
);
