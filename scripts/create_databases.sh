#!/bin/bash
# Creates testdb and webadmin. Run as your own user, without sudo:
#   bash scripts/create_databases.sh
# webadmin is only created if everything works in testdb first.
set -euo pipefail
umask 077

SELF=$(readlink -f "$0")
HERE=$(dirname "$SELF")
CRED_DIR=$HOME/.config/monetdb-webadmin
CRED_FILE=$CRED_DIR/portal
EXPECTED_TABLES=11

# Use the monetdb group even if you have not logged in again since the install
if ! id -nG | grep -qw monetdb; then exec sg monetdb -c "bash '$SELF'"; fi

for db in testdb webadmin; do
  if monetdb status "$db" 2>/dev/null | grep -qw "$db"; then
    echo "Database $db already exists. Nothing was changed."
    echo "If it is left over from a failed run, delete it with:"
    echo "  sg monetdb -c 'monetdb stop $db; monetdb destroy $db'"
    exit 1
  fi
done

echo "Choose the password for MonetDB's administrator account (user: monetdb)."
echo "At least 12 characters, without ' or \\. It is used for both databases."
while true; do
  read -rsp "Password: " ADMIN_PW; echo
  read -rsp "Again:    " AGAIN; echo
  if [ "$ADMIN_PW" != "$AGAIN" ]; then echo "They differ. Try again."; continue; fi
  if [ ${#ADMIN_PW} -lt 12 ]; then echo "Too short. Try again."; continue; fi
  case "$ADMIN_PW" in *\'*|*\\*) echo "Leave out ' and \\. Try again."; continue;; esac
  break
done
PORTAL_PW=$(openssl rand -hex 24)

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
printf 'user=monetdb\npassword=monetdb\n' > "$TMP/initial"
printf 'user=monetdb\npassword=%s\n' "$ADMIN_PW" > "$TMP/admin"
printf 'user=portal\npassword=%s\n' "$PORTAL_PW" > "$TMP/portal"

# run_sql LOGIN DATABASE STEP   (SQL on standard input)
run_sql() {
  local rc=0
  DOTMONETDBFILE="$TMP/$1" mclient -d "$2" -f csv > "$TMP/out" 2>&1 || rc=$?
  if [ $rc -ne 0 ] || grep -q '!' "$TMP/out"; then
    echo "FAILED in $2: $3"
    # hide both passwords in case an error message repeats the statement
    ADMIN_PW="$ADMIN_PW" PORTAL_PW="$PORTAL_PW" python3 -c '
import os, sys
t = open(sys.argv[1], errors="replace").read()
for k in ("ADMIN_PW", "PORTAL_PW"): t = t.replace(os.environ[k], "********")
print(t)' "$TMP/out"
    echo "Stopped. The database is left as it is, so you can look into it."
    exit 1
  fi
}

make_database() {   # name, memory limit in bytes, client limit
  local db=$1
  echo "== $db"
  monetdb create "$db"
  monetdb set memmaxsize="$2" "$db"
  monetdb set nclients="$3" "$db"
  monetdb start "$db"

  run_sql initial "$db" "set the administrator password" <<EOF
ALTER USER SET UNENCRYPTED PASSWORD '$ADMIN_PW' USING OLD PASSWORD 'monetdb';
EOF
  run_sql admin "$db" "create the portal user and schema" <<EOF
CREATE USER "portal" WITH UNENCRYPTED PASSWORD '$PORTAL_PW' NAME 'Web Admin portal' SCHEMA "sys";
CREATE SCHEMA "webadmin" AUTHORIZATION "portal";
ALTER USER "portal" SET SCHEMA "webadmin";
EOF
  # Only administrators can sign in while a database is in maintenance mode.
  # It is safe to release it now: the default password is gone.
  monetdb release "$db"

  run_sql portal "$db" "create the history tables" < "$HERE/../sql/001_schema.sql"

  # Write and read one reading, then undo it
  run_sql portal "$db" "write and read a test reading" <<'EOF'
START TRANSACTION;
INSERT INTO webadmin.servers (server_name, host_address, added_at) VALUES ('check', 'localhost', now());
INSERT INTO webadmin.monitored_databases (server_id, database_name, first_seen_at) SELECT server_id, 'check', now() FROM webadmin.servers;
INSERT INTO webadmin.host_metrics (server_id, collected_at, cpu_pct) SELECT server_id, now(), 12.5 FROM webadmin.servers;
SELECT s.server_name, avg(m.cpu_pct) FROM webadmin.servers s JOIN webadmin.host_metrics m ON m.server_id = s.server_id GROUP BY s.server_name;
ROLLBACK;
EOF
  run_sql portal "$db" "count the history tables" <<'EOF'
SELECT 'tables=' || count(*) FROM sys.tables t JOIN sys.schemas s ON t.schema_id = s.id WHERE s.name = 'webadmin' AND t.type = 0;
EOF
  if ! grep -q "tables=$EXPECTED_TABLES\b" "$TMP/out"; then
    echo "FAILED in $db: expected $EXPECTED_TABLES tables, got: $(cat "$TMP/out")"; exit 1
  fi
  echo "$db is ready with $EXPECTED_TABLES history tables."
}

mkdir -p "$CRED_DIR"
cp "$TMP/portal" "$CRED_FILE"; chmod 600 "$CRED_FILE"

# At most 8 GB and 2 GB of memory, and less on a small server. You can change this in the portal
memory=$(( $(awk '/^MemTotal/ {print $2}' /proc/meminfo) * 1024 ))
limit() { local n=$1; [ "$n" -le "$2" ] || n=$2; [ "$n" -ge 1073741824 ] || n=1073741824; echo "$n"; }
make_database testdb   "$(limit $((memory / 4)) 8589934592)" 64
make_database webadmin "$(limit $((memory / 8)) 2147483648)" 16

echo; monetdb status
echo "Done. The portal's own login is saved in $CRED_FILE, readable only by you."
