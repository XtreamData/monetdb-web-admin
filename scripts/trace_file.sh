#!/bin/bash
# Shows or empties the file with the detailed logging of a database. The portal turns that logging on and off, but cannot read the file.
#   sudo bash scripts/trace_file.sh DATABASE show [LINES]    shows the last lines (200)
#   sudo bash scripts/trace_file.sh DATABASE empty           empties the file
set -euo pipefail
usage() { sed -n '3,4s/^# *//p' "$0"; exit 1; }
[ "$(id -u)" -eq 0 ] || { echo "Run this with sudo."; exit 1; }
name=${1:-} what=${2:-show} lines=${3:-200}
[[ $name =~ ^[A-Za-z0-9_][A-Za-z0-9_-]*$ && $lines =~ ^[1-9][0-9]{0,6}$ ]] || usage
settings=/etc/monetdb-webadmin/settings.env
[ -r "$settings" ] || { echo "The portal is not installed yet. Run scripts/deploy.sh first."; exit 1; }
farm=$(sed -n 's/^WEBADMIN_DBFARM=//p' "$settings")
file=$farm/$name/mdbtrace.log
as() { runuser -u monetdb -- "$@"; }          # MonetDB's own account, and not root
as test -d "$farm/$name" || { echo "There is no database $name."; exit 1; }
as test -f "$file" || { echo "There is no detailed logging of $name."; exit 0; }
size=$(as stat -c %s "$file" | numfmt --to=iec)
case $what in
  show) as tail -n "$lines" "$file"; echo "--- The last $lines lines at most. The file has $size." >&2 ;;
  empty) as truncate -s 0 "$file"; echo "The file is empty. It had $size." ;;
  *) usage ;;
esac
