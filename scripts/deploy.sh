#!/bin/bash
# Installs or updates the portal. Run as your own user, without sudo:
#   bash scripts/deploy.sh            newest version
#   bash scripts/deploy.sh VERSION    a given version, also to go back to an older one
# It asks for your sudo password only if the server needs something once.
set -euo pipefail

ROOT=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)
CONF=$HOME/.config/monetdb-webadmin
SETTINGS=$CONF/settings.env
UNIT=monetdb-webadmin
cd "$ROOT"

# 1. Get the version, then continue with that version's own copy of this script
if [ -z "${WEBADMIN_FETCHED:-}" ]; then
  if [ -n "$(git status --porcelain)" ]; then echo "There are local changes in $ROOT. Stopping."; exit 1; fi
  git fetch -q --tags origin
  if [ $# -gt 0 ]; then
    git checkout -q --detach "$1"
  else
    git checkout -q main
    git merge -q --ff-only origin/main
  fi
  WEBADMIN_FETCHED=1 exec bash "$ROOT/scripts/deploy.sh"
fi
echo "Installing version $(git describe --tags --always)"

[ -f "$CONF/portal" ] || { echo "Run scripts/create_databases.sh first."; exit 1; }
id -nG "$USER" | grep -qw monetdb || { echo "$USER is not in the monetdb group. See the README."; exit 1; }

# 2. Python packages
if [ ! -x venv/bin/pip ]; then
  python3 -c 'import ensurepip' 2>/dev/null || sudo apt-get install -y python3-venv
  rm -rf venv; python3 -m venv venv
fi
venv/bin/pip install -q --disable-pip-version-check -r app/requirements.txt

# 3. Settings and certificate
if [ ! -f "$SETTINGS" ]; then
  host=$(hostname -s)
  address=$(ip -4 route get 192.0.2.1 | grep -oP 'src \K\S+')
  farm=$(systemctl show monetdbd -p Environment --value | grep -oP '(?<=DBFARM=)\S+' || echo /var/monetdb5/dbfarm)
  ( umask 077; cat > "$SETTINGS" <<EOF
WEBADMIN_DBFARM=$farm
WEBADMIN_BIND=0.0.0.0
WEBADMIN_PORT=8443
WEBADMIN_HOSTS=$host,$host.local,$address
WEBADMIN_TLS_CERT=$CONF/tls/portal.crt
WEBADMIN_TLS_KEY=$CONF/tls/portal.key
EOF
  )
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

# 4. Database changes and the first Admin, before the portal opens
(cd app && ../venv/bin/python manage.py migrate && ../venv/bin/python manage.py first-admin)

# 5. The service
mkdir -p ~/.config/systemd/user
sed "s|@ROOT@|$ROOT|g" deploy/monetdb-webadmin.service > ~/.config/systemd/user/$UNIT.service
systemctl --user daemon-reload
systemctl --user enable -q $UNIT
[ "$(loginctl show-user "$USER" -p Linger --value)" = yes ] || sudo loginctl enable-linger "$USER"
systemctl --user restart $UNIT

# 6. Does it answer?
name=${WEBADMIN_HOSTS%%,*}
for _ in $(seq 20); do
  sleep 1
  if curl -sf --cacert "$CONF/tls/ca.crt" --resolve "$name:$WEBADMIN_PORT:127.0.0.1" "https://$name:$WEBADMIN_PORT/" > /dev/null; then
    echo; echo "The portal is running. Open one of these in a browser:"
    for h in ${WEBADMIN_HOSTS//,/ }; do echo "  https://$h:$WEBADMIN_PORT"; done
    echo "Certificate to trust in browsers: $CONF/tls/ca.crt"
    openssl x509 -in "$CONF/tls/ca.crt" -noout -fingerprint -sha256
    exit 0
  fi
done
echo "The portal does not answer. Its messages:"
journalctl --user -u $UNIT -n 20 --no-pager -o cat
exit 1
