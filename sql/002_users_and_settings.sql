-- Schema version 2: people who may sign in, portal settings, and where an action came from

CREATE TABLE webadmin.portal_users (
  user_id               INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_name             VARCHAR(100) NOT NULL UNIQUE,   -- always lower case
  display_name          VARCHAR(200) NOT NULL,
  user_role             VARCHAR(20)  NOT NULL,          -- admin or viewer
  password_hash         VARCHAR(500) NOT NULL,          -- scrypt, never the password
  must_change_password  BOOLEAN      NOT NULL,
  is_enabled            BOOLEAN      NOT NULL,
  created_at            TIMESTAMP    NOT NULL,
  last_sign_in_at       TIMESTAMP
);

CREATE TABLE webadmin.portal_settings (
  setting_name   VARCHAR(100)  NOT NULL PRIMARY KEY,
  setting_value  VARCHAR(2000) NOT NULL,
  changed_at     TIMESTAMP     NOT NULL,
  changed_by     VARCHAR(100)  NOT NULL
);

ALTER TABLE webadmin.audit_log ADD COLUMN client_address VARCHAR(100);
