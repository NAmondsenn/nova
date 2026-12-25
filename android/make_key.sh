#!/bin/bash
# Makes the key the phone's app is signed with, in a new folder, which is to be outside the repository:
#
#   bash android/make_key.sh <folder>
#
# The real one is made once and kept for good. A phone takes an update only from the key its app was signed
# with, so one which is lost can't be replaced, and anybody who has it can sign an app which a phone takes for
# Nova's. phone-app.yml runs this at every push as well, for a key which signs that one build and is thrown
# away, so these lines have been tried before the real one is made with them.
#
# It leaves three files, each of them secret: nova-phone.p12, which is the key; password, which opens it; and
# PHONE_KEY.txt, the key again as the line of text GitHub is given. All it says is the SHA-256 digest of the
# key's certificate, as apksigner writes it. That is no secret, as the certificate is in every app it signs.
#
# A folder which is there already is refused, so a key is never written over.

set -euo pipefail
umask 077

mkdir "${1:?Say which new folder to make the key in}"
cd "$1"
openssl rand -hex 24 | tr -d '\n' > password
# Straight from the one to the other, so the key is never in a file which needs no password.
openssl req -x509 -newkey rsa:4096 -noenc -sha256 -days 10958 -subj "/CN=Nova" -keyout - \
    | openssl pkcs12 -export -name nova-phone -passout file:password -out nova-phone.p12
base64 -w 0 nova-phone.p12 > PHONE_KEY.txt
# Read out of the text, so that what is pasted is known to be the key and the password known to open it.
digest=$(base64 -d PHONE_KEY.txt | openssl pkcs12 -nokeys -passin file:password | openssl x509 -outform DER | sha256sum)
echo "The certificate's SHA-256 digest: ${digest%% *}"
