#!/bin/bash
# Makes the portal's HTTPS certificate, signed by a small authority of its own.
# Usage: make_certificate.sh FOLDER NAME-OR-ADDRESS...
# The authority can only vouch for the names given here, so it is safe to trust in a browser.
set -euo pipefail
umask 077
DIR=$1; shift
mkdir -p "$DIR"; cd "$DIR"

alt=() permitted=()
for n in "$@"; do
  if [[ $n =~ ^[0-9]+(\.[0-9]+){3}$ ]]; then
    alt+=("IP:$n"); permitted+=("permitted;IP:$n/255.255.255.255")
  else
    alt+=("DNS:$n"); permitted+=("permitted;DNS:$n")
  fi
done
join() { local IFS=,; echo "$*"; }

if [ ! -f ca.key ] || [ "$(join "$@")" != "$(cat names 2>/dev/null)" ]; then
  openssl ecparam -genkey -name prime256v1 -noout -out ca.key
  openssl req -x509 -new -key ca.key -sha256 -days 3650 -out ca.crt \
    -subj "/CN=MonetDB Web Admin on $1" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -addext "nameConstraints=critical,$(join "${permitted[@]}")"
  join "$@" > names
fi
openssl ecparam -genkey -name prime256v1 -noout -out portal.key
openssl req -new -key portal.key -subj "/CN=$1" -out portal.csr
openssl x509 -req -in portal.csr -CA ca.crt -CAkey ca.key -CAcreateserial -sha256 -days 397 -out portal.pem \
  -extfile <(printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=%s\n' "$(join "${alt[@]}")") 2>/dev/null
cat portal.pem ca.crt > portal.crt
rm -f portal.csr portal.pem
openssl verify -CAfile ca.crt portal.crt > /dev/null
chmod 644 ca.crt portal.crt
