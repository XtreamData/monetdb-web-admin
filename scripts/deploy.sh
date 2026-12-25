#!/bin/bash
# Installs or updates the portal in /opt/monetdb-web-admin.
#   sudo bash scripts/deploy.sh            newest version
#   sudo bash scripts/deploy.sh 0.11.0     a given version, from 0.3.0 on, also to go back
#   sudo bash scripts/deploy.sh list       shows the versions, and changes nothing
set -Eeuo pipefail
trap 'echo "Stopped: line $LINENO of deploy.sh failed. Nothing after it was done." >&2' ERR

ROOT=/opt/monetdb-web-admin
CONF=/etc/monetdb-webadmin
SETTINGS=$CONF/settings.env
SOURCE=https://github.com/XtreamData/monetdb-web-admin
[ "$(id -u)" -eq 0 ] || { echo "Run this with sudo."; exit 1; }
umask 022

# Every version: its commit, number and date, newest first. A version is the commit that changed RELEASE.
versions() {
  local commit
  for commit in $(git rev-list origin/main -- RELEASE); do
    echo "$(git rev-parse --short "$commit") $(git show "$commit:RELEASE") $(git show -s --format=%cs "$commit")"
  done
}

# 1. Get the version, then continue with that version's own copy of this script.
#    Everything in ROOT belongs to root, so the portal cannot change its own code.
if [ -z "${WEBADMIN_FETCHED:-}" ]; then
  [ -d "$ROOT/.git" ] || git clone -q "$SOURCE" "$ROOT"
  cd "$ROOT"
  if [ -n "$(git status --porcelain)" ]; then echo "There are local changes in $ROOT. Stopping."; exit 1; fi
  git fetch -q origin
  if [ "${1:-}" = list ]; then
    echo "Installed: $(cat VERSION 2> /dev/null || echo none)"
    versions | awk '{print $2, "of", $3}'
    exit 0
  elif [ $# -gt 0 ]; then
    commit=$(versions | awk -v wanted="${1#v}" '$2 == wanted {print $1}')      # read them all: stopping early breaks the pipe
    if [ -z "$commit" ] && [[ $1 =~ ^[0-9a-f]{7,40}$ ]]; then commit=$1; fi       # the code of a commit works too
    if [ -z "$commit" ]; then
      echo "There is no version $1. Nothing was changed. See the versions with: sudo bash scripts/deploy.sh list"
      exit 1
    fi
    git checkout -q --detach "$commit"
  else
    git checkout -q main
    git merge -q --ff-only origin/main
  fi
  WEBADMIN_FETCHED=1 exec bash "$ROOT/scripts/deploy.sh"
fi
cd "$ROOT"
echo "$(cat RELEASE) ($(git rev-parse --short HEAD))" > VERSION
echo "Installing version $(cat VERSION)"
getent group monetdb > /dev/null || { echo "MonetDB is not installed. See the README."; exit 1; }

# 2. Two accounts nobody can sign in with: one for the portal, one for the helper
for account in webadmin webadmin-helper; do
  getent passwd "$account" > /dev/null || adduser --quiet --system --group --no-create-home --home /nonexistent "$account"
done

# 3. Python packages
if [ ! -x venv/bin/pip ]; then
  python3 -c 'import ensurepip' 2> /dev/null || apt-get install -y python3-venv
  rm -rf venv
  python3 -m venv venv
fi
venv/bin/pip install -q --disable-pip-version-check --root-user-action=ignore -r app/requirements.txt

# 4. Settings, passwords and certificate. An earlier installation in a home folder is taken over.
old_user=${SUDO_USER:-}
old_home=$([ -z "$old_user" ] || getent passwd "$old_user" | cut -d: -f6)
old=$old_home/.config/monetdb-webadmin
mkdir -p "$CONF"
if [ ! -f "$CONF/portal" ]; then
  [ -f "$old/portal" ] || { echo "Run scripts/create_databases.sh first."; exit 1; }
  install -m 400 -o webadmin -g webadmin "$old/portal" "$CONF/portal"
fi
if [ ! -f "$CONF/helper" ]; then
  ( umask 077; openssl rand -hex 24 > "$CONF/helper" )
  chown webadmin-helper: "$CONF/helper"
  chmod 400 "$CONF/helper"
fi
if [ ! -d "$CONF/tls" ] && [ -d "$old/tls" ]; then cp -r "$old/tls" "$CONF/tls"; fi
if [ ! -f "$SETTINGS" ]; then
  farm=$(systemctl show monetdbd -p Environment --value | grep -oP '(?<=DBFARM=)\S+' || echo /var/monetdb5/dbfarm)
  names=$(sed -n 's/^WEBADMIN_HOSTS=//p' "$old/settings.env" 2> /dev/null || true)
  if [ -z "$names" ]; then
    host=$(hostname -s)
    names=$host,$host.local,$(ip -4 route get 192.0.2.1 | grep -oP 'src \K\S+')
  fi
  cat > "$SETTINGS" <<EOF
WEBADMIN_DBFARM=$farm
WEBADMIN_DATA_DIR=$(findmnt -no TARGET --target "$farm")
WEBADMIN_BIND=0.0.0.0
WEBADMIN_PORT=8443
WEBADMIN_HOSTS=$names
WEBADMIN_TLS_CERT=$CONF/tls/portal.crt
WEBADMIN_TLS_KEY=$CONF/tls/portal.key
EOF
fi
set -a
# shellcheck source=/dev/null
. "$SETTINGS"
set +a
if [ ! -f "$CONF/tls/portal.crt" ] || ! openssl x509 -checkend 2592000 -noout -in "$CONF/tls/portal.crt" > /dev/null \
   || [ "$WEBADMIN_HOSTS" != "$(cat "$CONF/tls/names")" ]; then
  IFS=, read -ra names <<< "$WEBADMIN_HOSTS"
  bash scripts/make_certificate.sh "$CONF/tls" "${names[@]}"
fi
chown -R root:root "$CONF/tls"                # the signing key stays with root
chmod 755 "$CONF" "$CONF/tls"
chmod 600 "$CONF/tls/ca.key"
chown webadmin "$CONF/tls/portal.key"
chmod 400 "$CONF/tls/portal.key"

# The helper reads error messages from MonetDB's server log, so let the monetdb group read that file
logfile=$(runuser -u monetdb -- monetdbd get logfile "$WEBADMIN_DBFARM" 2> /dev/null | sed -n 's/^logfile *//p')
if [ -f "$logfile" ]; then
  chgrp monetdb "$logfile"
  chmod g+r "$logfile"
else
  echo "MonetDB's server log was not found, so error messages will be missing in Query history."
fi

# 5. Database changes and the first Admin, before the portal opens
as_portal() { ( cd app && PYTHONDONTWRITEBYTECODE=1 runuser -u webadmin -- ../venv/bin/python manage.py "$@" ); }
testdb=$(monetdb status -l testdb 2> /dev/null || true)
if ! grep -q "state: running" <<< "$testdb" || ! grep -q "locked: no" <<< "$testdb"; then
  echo "testdb is not running, or in maintenance mode, so this version is not tried there first."
else
  echo "Trying the database code in testdb first"
  runuser -u webadmin -- env WEBADMIN_DATABASE=testdb PYTHONDONTWRITEBYTECODE=1 venv/bin/python tests/live_testdb.py
  runuser -u webadmin-helper -G monetdb -- env PYTHONDONTWRITEBYTECODE=1 venv/bin/python tests/live_helper.py
fi
as_portal migrate
as_portal first-admin

# 6. The services. The earlier one, in a home folder, stops here.
if [ -n "$old_home" ] && [ -f "$old_home/.config/systemd/user/monetdb-webadmin.service" ]; then
  systemctl --user --machine="$old_user@.host" disable --now monetdb-webadmin || true
  rm -f "$old_home/.config/systemd/user/monetdb-webadmin.service"
fi
install -m 644 deploy/*.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q monetdb-webadmin-helper monetdb-webadmin
systemctl restart monetdb-webadmin-helper monetdb-webadmin

# 7. Does it answer?
name=${WEBADMIN_HOSTS%%,*}
for _ in $(seq 20); do
  sleep 1
  if curl -sf --cacert "$CONF/tls/ca.crt" --resolve "$name:$WEBADMIN_PORT:127.0.0.1" "https://$name:$WEBADMIN_PORT/" > /dev/null \
     && systemctl is-active -q monetdb-webadmin-helper; then
    if [ -f "$old/portal" ] && [ -n "$old_home" ]; then
      rm -rf "$old"                           # its contents are in CONF now
    fi
    echo
    echo "The portal is running, version $(cat VERSION):"
    for h in ${WEBADMIN_HOSTS//,/ }; do echo "  https://$h:$WEBADMIN_PORT"; done
    echo "Certificate to trust in browsers: $CONF/tls/ca.crt"
    exit 0
  fi
done
echo "The portal does not answer. Its messages:"
journalctl -u monetdb-webadmin -u monetdb-webadmin-helper -n 30 --no-pager -o cat
exit 1
