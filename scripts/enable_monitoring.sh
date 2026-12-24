#!/bin/bash
# Lets the helper see queries and sessions of a database, and pause, resume or stop queries.
#   sudo bash /opt/monetdb-web-admin/scripts/enable_monitoring.sh DATABASE...
# It makes a MonetDB login called webadmin_helper. Only the helper knows its password.
set -euo pipefail
umask 077
[ "$(id -u)" -eq 0 ] || { echo "Run this with sudo."; exit 1; }
[ $# -gt 0 ] || { echo "Which database? Example: enable_monitoring.sh testdb"; exit 1; }
for db in "$@"; do
  [[ $db =~ ^[A-Za-z0-9_-]+$ ]] || { echo "Not a database name: $db"; exit 1; }
  [ "$db" != webadmin ] || { echo "The portal's own database is not monitored."; exit 1; }
done
HELPER_PW=$(cat /etc/monetdb-webadmin/helper)

read -rsp "Password of MonetDB's administrator (user: monetdb): " ADMIN_PW; echo
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
printf 'user=monetdb\npassword=%s\n' "$ADMIN_PW" > "$TMP/admin"

run_sql() {   # DATABASE, with SQL on standard input
  local rc=0
  DOTMONETDBFILE="$TMP/admin" mclient -d "$1" -f csv > "$TMP/out" 2>&1 || rc=$?
  if [ $rc -ne 0 ] || grep -q '!' "$TMP/out"; then
    echo "$1: failed. $(grep -m1 -oE '![^!]*$' "$TMP/out" | cut -c2- | sed "s/$HELPER_PW/********/g")"
    exit 1
  fi
}
for db in "$@"; do
  run_sql "$db" <<< "SELECT 'found=' || count(*) FROM sys.users WHERE name = 'webadmin_helper';"
  if grep -q 'found=0' "$TMP/out"; then
    run_sql "$db" <<EOF
CREATE USER "webadmin_helper" WITH UNENCRYPTED PASSWORD '$HELPER_PW' NAME 'Web Admin helper' SCHEMA "sys";
GRANT "sysadmin" TO "webadmin_helper";
EOF
    echo "$db: monitoring is on."
  else
    run_sql "$db" <<< "ALTER USER \"webadmin_helper\" WITH UNENCRYPTED PASSWORD '$HELPER_PW';"
    echo "$db: monitoring was on already. Its password has been renewed."
  fi
done
