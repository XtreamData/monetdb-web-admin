#!/bin/bash
# Sets the password for the mail server that sends the alerts. The portal reads it from a file that only its own account can read.
#   sudo bash scripts/mail_password.sh           asks for the mail server and the password
#   sudo bash scripts/mail_password.sh remove    removes the password
set -Eeuo pipefail
trap 'echo "Stopped: line $LINENO of mail_password.sh failed. The password was not changed." >&2' ERR

CONF=/etc/monetdb-webadmin
ACCOUNT=webadmin
[ "$(id -u)" -eq 0 ] || { echo "Run this with sudo."; exit 1; }
[ -d "$CONF" ] && getent passwd "$ACCOUNT" > /dev/null || { echo "The portal is not installed yet. Run scripts/deploy.sh first."; exit 1; }

case "${1:-}" in
  "") ;;
  remove) rm -f "$CONF/mail"; echo "The mail password is removed."; exit 0 ;;
  *) echo "Do not type the password on the command line, because others can see it there. Run: sudo bash scripts/mail_password.sh"; exit 1 ;;
esac
[ -t 0 ] || { echo "Run this in a terminal, because it asks for the password."; exit 1; }

read -rp "Mail server, the same as on the page Settings (such as smtp.example.com): " server
server=$(tr -d '[:space:]' <<< "$server" | tr '[:upper:]' '[:lower:]')
[[ $server =~ ^[a-z0-9.:-]+$ ]] || { echo "This is not the name of a mail server. Nothing was changed."; exit 1; }
IFS= read -rsp "Password (it stays invisible while you type): " password; echo
IFS= read -rsp "Password again: " again; echo
[ -n "$password" ] || { echo "The password is empty. Nothing was changed."; exit 1; }
[ "$password" = "$again" ] || { echo "The two passwords differ. Nothing was changed."; exit 1; }

# Written beside the old one and then moved, so the portal never reads half a file. printf is part of bash, so no other program sees the password
new=$(umask 077; mktemp "$CONF/.mail.XXXXXX")
trap 'rm -f "$new"' EXIT
printf '%s\n%s\n' "$server" "$password" > "$new"
chown "$ACCOUNT:" "$new"
chmod 400 "$new"
mv -f "$new" "$CONF/mail"
runuser -u "$ACCOUNT" -- test -r "$CONF/mail" || { echo "The portal cannot read $CONF/mail. Look at the rights of $CONF."; exit 1; }
echo "The password for $server is set. The portal uses it at once, so no restart is needed."
echo "Now open the page Settings in the portal and choose Send Test Email."
