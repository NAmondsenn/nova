#!/bin/bash
# Makes the key the phone's app is signed with, in a new folder outside the repository:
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
# A folder which is there already is refused, so a key is never written over. So is one inside a git checkout,
# this one or another: the repository is public, and nothing in it keeps git from taking the three files. If
# the key can't be made its folder goes again, so that what there is of one is never taken for a key.

set -euo pipefail
umask 077

new=${1:?Say which new folder to make the key in}
# Where it really is, whatever links lead there, and then each folder above that.
above=$(realpath -- "$(dirname -- "$new")")
while true; do
    if [ -e "$above/.git" ]; then
        echo "$above is a git checkout, and a key must never be in one. Name a folder outside it." >&2
        exit 1
    fi
    [ "$above" != / ] || break
    above=$(dirname -- "$above")
done

mkdir -- "$new"
folder=$(realpath -- "$new")
trap 'cd / && rm -rf -- "$folder" && echo "The key could not be made, so its folder was taken away again: $folder" >&2' EXIT
cd "$folder"
openssl rand -hex 24 | tr -d '\n' > password
# Straight from the one to the other, so the key is never in a file which needs no password.
openssl req -x509 -newkey rsa:4096 -noenc -sha256 -days 10958 -subj "/CN=Nova" -keyout - \
    | openssl pkcs12 -export -name nova-phone -passout file:password -out nova-phone.p12
base64 -w 0 nova-phone.p12 > PHONE_KEY.txt
# Read out of the text, so that what is pasted is known to be the key and the password known to open it.
digest=$(base64 -d PHONE_KEY.txt | openssl pkcs12 -nokeys -passin file:password | openssl x509 -outform DER | sha256sum)
trap - EXIT
echo "The certificate's SHA-256 digest: ${digest%% *}"
