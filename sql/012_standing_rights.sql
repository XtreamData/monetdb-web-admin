-- Schema version 12: rights that also count for tables or functions made later. MonetDB does not have this itself.
-- The names are for people. The numbers of MonetDB decide, so that a new user with an old name gets nothing.

CREATE TABLE webadmin.standing_rights (
  database_id     INT           NOT NULL,
  grantee_name    VARCHAR(1024) NOT NULL,    -- a user or a role of that database
  grantee_number  INT           NOT NULL,
  schema_name     VARCHAR(1024) NOT NULL,
  schema_number   INT           NOT NULL,
  object_kind     VARCHAR(20)   NOT NULL,    -- tables or functions
  rights          INT           NOT NULL,    -- added up as in MonetDB: 1 read, 2 update, 4 insert, 8 delete, 64 truncate. 16 execute
  seen_objects    CLOB          NOT NULL,    -- numbers of the tables or functions that are not new any more
  set_by          VARCHAR(255)  NOT NULL,
  set_at          TIMESTAMP     NOT NULL,
  PRIMARY KEY (database_id, grantee_number, schema_number, object_kind)
);
