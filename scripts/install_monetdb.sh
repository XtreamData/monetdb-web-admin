#!/bin/bash
# Installs MonetDB (Dec2025) on Ubuntu 24.04. Run with: sudo bash scripts/install_monetdb.sh
# Other folders: sudo DATA_MOUNT=/srv BASE=/srv/monetdb bash scripts/install_monetdb.sh
# Safe to run again if it stops halfway.
set -euo pipefail

DATA_MOUNT=${DATA_MOUNT:-/mnt/data}      # must be a mounted disk
BASE=${BASE:-$DATA_MOUNT/monetdb}
DBFARM=$BASE/monetdb5/dbfarm
SNAPSHOTS=$BASE/snapshots
ADMIN_USER=${SUDO_USER:?Run this with sudo from your own account}

[ "$(id -u)" -eq 0 ] || { echo "Run this with sudo."; exit 1; }
mountpoint -q "$DATA_MOUNT" || { echo "$DATA_MOUNT is not mounted. Stopping."; exit 1; }
cd /

# 1. Install MonetDB from its own Ubuntu packages
wget -qO /tmp/monetdb-repo.deb https://www.monetdb.org/downloads/deb/repo/noble/monetdb-repo.deb
dpkg -i /tmp/monetdb-repo.deb
apt-get update
apt-get install -y monetdb-sql monetdb-client
usermod -aG monetdb "$ADMIN_USER"

# 2. Create the folders, open only to the monetdb user and group
install -d -o monetdb -g monetdb -m 2770 "$BASE" "$BASE/monetdb5" "$DBFARM" "$SNAPSHOTS"

# 3. Point the service at the new database farm
mkdir -p /etc/systemd/system/monetdbd.service.d
cat > /etc/systemd/system/monetdbd.service.d/override.conf <<EOF
[Unit]
RequiresMountsFor=$DATA_MOUNT

[Service]
Environment=DBFARM=$DBFARM
EOF
systemctl daemon-reload

# 4. Set up the database farm while MonetDB is stopped
systemctl stop monetdbd
as_monetdb() { sudo -u monetdb "$@"; }
[ -f "$DBFARM/.merovingian_properties" ] || as_monetdb monetdbd create "$DBFARM"
for setting in \
  pidfile=/run/monetdb/merovingian.pid \
  logfile=/var/log/monetdb/merovingian.log \
  snapshotdir="$SNAPSHOTS" \
  listenaddr=localhost \
  control=no \
  discovery=no
do
  as_monetdb monetdbd set "$setting" "$DBFARM"
done

# 5. Start now and at every boot, then show the result
systemctl enable --now monetdbd
systemctl --no-pager --lines=0 status monetdbd
as_monetdb monetdbd get all "$DBFARM"
