#!/bin/bash
# Installs Nova's satellite on this Mac, for the user running it, under
# ~/Library/Application Support/Nova: app (the code, and its venv), config and data, with
# Nova.app in ~/Applications and three LaunchAgents in ~/Library/LaunchAgents. Run it over ssh
# by scripts/deploy_mac.sh, by update_mac.sh (with --from-update) when the brain sends an
# update, and by Nova's installer, setup.sh, which is what a person runs:
#
#   bash scripts/mac/install.sh --source <folder> [--from-update] [--move-id]
#
# It's safe to run again, which is how an update goes: the code is copied over, the packages
# are installed again only if requirements-mac.txt changed, Nova.app is built again only if
# what it's built from or how it's signed changed, data/lib/libspeexdsp.1.dylib (the echo
# canceller's library) is fetched again only if it isn't the pinned one, the settings file is
# left alone if there is one, and a LaunchAgent's file is written only if it differs. It never
# writes .env: Nova's installer, setup.sh, asks for the password the brain gave this Mac and
# writes it to config/.env, as NOVA_BACKEND_TOKEN=<password>. Nova's folder, its config and its data are closed to every
# other account on the Mac, and that file and the settings file with them. It never touches the
# logon choice (data/no_logon_start), and starts and stops nothing.
#
# Nova.app is signed with a certificate of Nova's own, kept in a keychain of its own
# (data/signing), so macOS keeps the microphone, Accessibility and Automation grants when it is
# rebuilt. Only a deploy, with him at the Mac, makes them; if they can't be made or used it
# signs ad hoc, as before, and marks it in data/signing/adhoc. With --from-update nothing is
# made, and on a Mac with the certificate a signing failure exits 3, leaving the Nova.app
# before in place, so the update is taken back rather than costing the grants unattended.
# When it builds Nova.app it says so, as "Nova.app rebuilt, signed: certificate" or "...: adhoc".
#
# Nova.app's bundle id, which the three LaunchAgents are named after, is the one the Nova.app
# already on this Mac carries, whatever this code would give a new install: see "The id this
# Mac's Nova goes by" below. Only --move-id, which setup.sh gives with the user at the Mac,
# moves a Mac from an earlier id to the one new installs get, and never in an update.
#
# Plain ASCII, and nothing newer than the bash 3.2 macOS ships. The only Python it uses is
# python.org's 3.13, a framework in /Library/Frameworks; Apple's own is left alone.

set -euo pipefail

source_folder=""
from_update=no
move_id=no
while [ $# -gt 0 ]; do
    case "$1" in
        --source) source_folder="${2:-}"; shift 2 ;;
        --from-update) from_update=yes; shift ;;
        --move-id) move_id=yes; shift ;;
        *) echo "Unknown argument $1 (the only ones are --source <folder>, --from-update and --move-id)" >&2; exit 2 ;;
    esac
done
if [ -z "$source_folder" ] || [ ! -f "$source_folder/satellite.py" ]; then
    echo "Give --source <folder>, the folder holding Nova's code (it has satellite.py)" >&2
    exit 2
fi

# nova_id, the id a new install is given, and id_of_app, which reads the id an installed
# Nova.app carries: the scripts' one place for both. Nothing is stopped or started here.
if ! . "$source_folder/scripts/mac/stop_nova.sh"; then
    echo "There's no scripts/mac/stop_nova.sh in $source_folder, so nothing was installed" >&2
    exit 2
fi

python=/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13
if [ ! -x "$python" ]; then
    echo "There's no python.org Python 3.13 at $python, so nothing was installed: install it from python.org first." >&2
    exit 1
fi

base="$HOME/Library/Application Support/Nova"
app="$base/app"
config="$base/config"
data="$base/data"
venv="$app/venv"
mac="$app/scripts/mac"
bundle="$HOME/Applications/Nova.app"
nova="$bundle/Contents/MacOS/Nova"
launcher="$mac/launcher.py"
agents="$HOME/Library/LaunchAgents"
uid=$(id -u)

# The id this Mac's Nova goes by: Nova.app's bundle id, which the three LaunchAgents are named
# after and macOS keeps the microphone, Accessibility and Automation grants under. It is a fact
# about this Mac, not about the code being installed: whatever the Nova.app here says is kept,
# so no update ever moves a Mac from one id to another, which would cost it every grant with
# nobody there to give them again, and leave the code which is running starting agents which
# are gone. With no Nova.app to read, it is the id of a logon agent of Nova's left here, whose
# file is named after it; and only a Mac with neither is given the id new installs get. An
# update which finds neither installs nothing, rather than choose an id with nobody there.
id_of_logon_agent() {
    local file label
    for file in "$agents"/*.plist; do
        [ -f "$file" ] || continue
        if grep -F "<string>$launcher</string>" "$file" > /dev/null && grep -F "<string>--logon</string>" "$file" > /dev/null; then
            label=$(basename "$file" .plist)
            case "$label" in
                "" | *[!A-Za-z0-9.-]*) continue ;;
            esac
            printf '%s' "$label"
            return 0
        fi
    done
    return 1
}
found_id=$(id_of_app "$bundle" || true)
if [ -z "$found_id" ]; then found_id=$(id_of_logon_agent || true); fi
if [ -z "$found_id" ] && [ "$from_update" = yes ]; then
    echo "Neither Nova.app nor a LaunchAgent on this Mac says which id its Nova goes by, so nothing was installed: run Nova's installer again on that Mac." >&2
    exit 1
fi
bundle_id="${found_id:-$nova_id}"

# The move from an earlier id to the one new installs get, which only Nova's installer asks
# for, having told the user what it costs: macOS takes Nova for a new app, and asks for the
# microphone, Accessibility and Automation once more. Never in an update, whatever it is
# given. old_id is the id moved from, and empty when nothing moves. What then differs, each
# where it is done below: Nova.app is built under the new id, and unless that ends with it in
# place the install stops with the Mac whole under the old one; what macOS kept under the old
# id is cleared just before the new app takes the old one's place; and once the new id's
# LaunchAgents are written, the old id's are taken out of launchd and removed.
old_id=""
if [ "$move_id" = yes ] && [ "$from_update" != yes ] && [ -n "$found_id" ] && [ "$found_id" != "$nova_id" ]; then
    old_id="$found_id"
    bundle_id="$nova_id"
    echo "Moving Nova on this Mac from the id $old_id to $bundle_id"
fi

mkdir -p "$app" "$config" "$data" "$data/update" "$HOME/Applications" "$agents"

# This install's own folders are his alone, as Nova means them to be (voice_assistant/paths.py):
# the password the satellite proves itself to the brain with is in config/.env, and mkdir leaves
# a folder open to every account on the Mac. Set at every install, so one made before this is
# closed by its next update, and before anything is written into them. The password file too, if
# it is there: written by hand, it is readable by all. It is still never made or written here.
chmod 700 "$base" "$config" "$data"
if [ -f "$config/.env" ]; then chmod 600 "$config/.env"; fi

# The SHA-256 of a file, as hex.
hash_of() {
    shasum -a 256 "$1" | cut -d ' ' -f 1
}

# The code. --delete drops files which are gone from the source, but not the venv, which
# isn't in it (an excluded file isn't deleted). A .git in the source, as a clone has, is left
# out too: with one in its code folder Nova takes the Mac for a clone, which a Mac can't be
# updated as, and offers it no update again. Left out of the copy, a .git is left out of what
# the copy deletes as well, so one an earlier install put there is removed by its name: until
# it is gone that Mac can't be sent an update at all, so no update is ever running from it.
echo "Copying the code to $app"
rsync -a --delete --exclude venv --exclude .git "$source_folder/" "$app/"
if [ -e "$app/.git" ] || [ -L "$app/.git" ]; then
    echo "Removing the .git an earlier install copied into $app"
    rm -rf "$app/.git" || echo "Warning: couldn't remove $app/.git, so Nova can't be updated from the settings page until it is gone" >&2
fi

# The environment, made once.
if [ ! -x "$venv/bin/python3" ]; then
    echo "Making the Python environment"
    "$python" -m venv "$venv"
fi

# The packages, only when the list changed since they were last installed. The mark is kept
# in the venv, so a new venv has none. Wheels only, as nothing is to be built here.
requirements="$app/requirements-mac.txt"
packages_mark="$venv/requirements-mac.sha256"
packages_hash=$(hash_of "$requirements")
if [ "$packages_hash" != "$(cat "$packages_mark" 2>/dev/null || true)" ]; then
    echo "Installing the packages"
    "$venv/bin/python3" -m pip install --disable-pip-version-check --no-deps --only-binary=:all: -r "$requirements"
    printf '%s\n' "$packages_hash" > "$packages_mark"
else
    echo "The packages are as requirements-mac.txt says"
fi

# The echo canceller's library, which macOS has no package for: conda-forge's speexdsp 1.2.1
# (build ha89b795_1, the build series of the PC's) for osx-arm64. It needs only macOS's own
# libSystem. Nothing is taken out of the package until its SHA-256 is the one written here; a
# .conda file is a zip holding a zstd-compressed tar, which unpack_library.py reads with the
# venv's zstandard, writing only the one library, which is checked as well, into data/lib under
# the name voice_assistant/echo.py looks for. It is fetched only when the library there isn't
# the pinned one. A failure is a warning, never a failed install: without the library the
# satellite runs with no echo canceller.
speex_url="https://conda.anaconda.org/conda-forge/osx-arm64/speexdsp-1.2.1-ha89b795_1.conda"
speex_package_hash="6980cfaa9d9bcdb2b7dffb9da81fe9098cb28dd1ac2b44c3b055de6f56ca53be"
speex_member="lib/libspeexdsp.dylib"
speex_hash="be6ae351767b17fb5790d901a6bcc688fad3559964333d9cede421989b4f2191"
speex_library="$data/lib/libspeexdsp.1.dylib"

fetch_speexdsp() {
    local temp got
    temp=$(mktemp -d) || return 1
    curl -fsSL --connect-timeout 20 --max-time 300 -o "$temp/speexdsp.conda" "$speex_url" || { rm -rf "$temp"; echo "the download failed"; return 1; }
    got=$(hash_of "$temp/speexdsp.conda")
    if [ "$got" != "$speex_package_hash" ]; then
        rm -rf "$temp"; echo "the download's SHA-256 is $got, not the pinned $speex_package_hash"; return 1
    fi
    "$venv/bin/python3" -I "$app/scripts/windows/unpack_library.py" "$temp/speexdsp.conda" "$speex_member" "$temp" > /dev/null \
        || { rm -rf "$temp"; echo "unpack_library.py failed"; return 1; }
    got=$(hash_of "$temp/libspeexdsp.dylib")
    if [ "$got" != "$speex_hash" ]; then
        rm -rf "$temp"; echo "the library's SHA-256 is $got, not the pinned $speex_hash"; return 1
    fi
    # Written beside it and then moved into place, so a failure part way leaves the old one whole.
    mkdir -p "$data/lib" && cp "$temp/libspeexdsp.dylib" "$speex_library.new" && mv -f "$speex_library.new" "$speex_library" \
        || { rm -rf "$temp"; echo "it couldn't be put in $data/lib"; return 1; }
    rm -rf "$temp"
}

if [ -f "$speex_library" ] && [ "$(hash_of "$speex_library")" = "$speex_hash" ]; then
    echo "libspeexdsp.1.dylib is the one pinned"
else
    echo "Fetching libspeexdsp.1.dylib, for the echo canceller"
    if why=$(fetch_speexdsp); then
        echo "Installed $speex_library"
    else
        echo "Warning: couldn't fetch libspeexdsp.1.dylib, so the satellite has no echo canceller: $why" >&2
    fi
fi

# This install's own settings, only if there are none: what differs from config.yaml, which
# is the brain's address and name for this satellite, and a key press instead of a wake word.
settings="$config/config.yaml"
if [ ! -f "$settings" ]; then
    echo "Writing $settings"
    cat > "$settings" <<'YAML'
backend:
  address: "nova:10400"
  satellite: "mac"
satellite:
  trigger: "push_to_talk"
YAML
else
    echo "Leaving $settings as it is"
fi
# His alone too, as the Pi's is: it says where the brain is.
chmod 600 "$settings"

# Nova's signing certificate: a self-signed one, "Nova Code Signing", for code signing only,
# in a keychain of Nova's own, data/signing/nova-signing.keychain-db, whose random password is
# config/signing-password (mode 600). The keychain is in his search list only while Nova.app is
# signed, and only on a Mac which won't sign otherwise (see sign_with_certificate), and
# neither the login keychain nor the system's trust settings are touched. Only a deploy makes
# them, and only when neither file is there: an update never does, as making a keychain
# unattended could ask him something, and a Mac must never flip between two signatures. The
# password never goes on a command line, where ps would show it: security takes it on stdin
# (security -i), and openssl from a file. It is macOS's own openssl (LibreSSL), whose p12 the
# security tool imports, which a newer one's may not be.
signing="$data/signing"
keychain="$signing/nova-signing.keychain-db"
signing_password="$config/signing-password"
adhoc_mark="$signing/adhoc"
openssl=/usr/bin/openssl

# Runs a command with a time limit in seconds (macOS has no timeout), so an update can't hang
# on a dialog nobody sees.
limit() {
    perl -e 'alarm shift; exec @ARGV' "$@"
}

# The keychain's password, from its file. Letters and digits only, as it is written into the
# commands security reads, between quotes.
keychain_password() {
    local password
    password=$(cat "$signing_password" 2> /dev/null) || return 1
    case "$password" in
        "" | *[!A-Za-z0-9]*) return 1 ;;
    esac
    printf '%s' "$password"
}

unlock_keychain() {
    local password
    password=$(keychain_password) || return 1
    printf 'unlock-keychain -p "%s" "%s"\n' "$password" "$keychain" | security -i > /dev/null 2>&1
}

# Never a failure: a lock that fails leaves the keychain as it was, which is no reason to stop
# an install.
lock_keychain() {
    printf 'lock-keychain "%s"\n' "$keychain" | security -i > /dev/null 2>&1 || true
}

# Makes the keychain, its password and the certificate in it. The key and the p12 are made in
# a folder of their own, removed however this ends; if any step fails, nothing is left, so the
# next deploy starts again. In a subshell, for its umask and its trap.
make_signing() {
    (
        umask 077
        temp=$(mktemp -d) || exit 1
        trap 'rm -rf "$temp"' EXIT
        # Undoes what was made, so a half-made keychain is never left for the next run.
        failed() {
            security delete-keychain "$keychain" > /dev/null 2>&1 || true
            rm -f "$keychain" "$signing_password.new"
            echo "Warning: couldn't make Nova's signing certificate: $1" >&2
            exit 1
        }
        mkdir -p "$signing" || failed "there's no $signing"
        password=$("$openssl" rand -hex 16) || failed "no random password"
        case "$password" in
            "" | *[!A-Za-z0-9]*) failed "no random password" ;;
        esac
        printf '%s' "$password" > "$temp/password" || failed "couldn't write the password"
        printf 'create-keychain -p "%s" "%s"\n' "$password" "$keychain" | security -i > /dev/null 2>&1 \
            || failed "security couldn't make the keychain"
        cat > "$temp/cert.cnf" <<CNF || failed "couldn't write the certificate's settings"
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = Nova Code Signing
[ext]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
CNF
        "$openssl" req -x509 -newkey rsa:2048 -nodes -days 7300 -keyout "$temp/key.pem" -out "$temp/cert.pem" \
            -config "$temp/cert.cnf" > /dev/null 2>&1 || failed "openssl couldn't make the certificate"
        "$openssl" pkcs12 -export -inkey "$temp/key.pem" -in "$temp/cert.pem" -out "$temp/nova.p12" \
            -passout "file:$temp/password" -name "Nova Code Signing" > /dev/null 2>&1 \
            || failed "openssl couldn't make the p12"
        printf 'import "%s" -k "%s" -P "%s" -T /usr/bin/codesign\n' "$temp/nova.p12" "$keychain" "$password" \
            | security -i > /dev/null 2>&1 || failed "security couldn't import the certificate"
        # So codesign is given the key without a dialog.
        printf 'set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "%s" "%s"\n' "$password" "$keychain" \
            | security -i > /dev/null 2>&1 || failed "security couldn't let codesign use the key"
        lock_keychain
        # The password file last, so it is there only once the keychain is whole.
        cp "$temp/password" "$signing_password.new" && chmod 600 "$signing_password.new" \
            && mv -f "$signing_password.new" "$signing_password" || failed "couldn't write $signing_password"
    )
}

# Sets identity to how Nova.app is to be signed: "certificate" or "adhoc". An update uses the
# certificate when the keychain and its password are there, unless the Mac is marked ad hoc,
# which it stays (only a deploy, with him there, changes the signature). A deploy makes them if
# neither is there, and uses them only if the keychain unlocks; else it signs ad hoc and says
# how to start again, rather than replacing a keychain behind his back.
choose_identity() {
    identity=adhoc
    if [ -f "$keychain" ] && [ -f "$signing_password" ]; then
        if [ "$from_update" = yes ]; then
            if [ ! -f "$adhoc_mark" ]; then identity=certificate; fi
        elif unlock_keychain; then
            lock_keychain
            identity=certificate
        else
            echo "Warning: Nova's signing keychain won't unlock with $signing_password, so Nova.app is signed ad hoc: remove $keychain and $signing_password and run Nova's installer again to make new ones" >&2
        fi
    elif [ -f "$keychain" ] || [ -f "$signing_password" ]; then
        # An update on a Mac which had the certificate (no ad hoc mark) keeps to it, so a
        # rebuild fails to sign and exits 3, rather than flipping to ad hoc with nobody there.
        if [ "$from_update" = yes ] && [ ! -f "$adhoc_mark" ]; then
            identity=certificate
            echo "Warning: only one of $keychain and $signing_password is there, so Nova.app can't be signed in an update: run Nova's installer again on that Mac" >&2
            return 0
        fi
        echo "Warning: only one of $keychain and $signing_password is there, so Nova.app is signed ad hoc: remove the one there and run Nova's installer again to make both" >&2
    elif [ "$from_update" != yes ]; then
        echo "Making Nova's signing certificate"
        if make_signing; then
            identity=certificate
        else
            echo "Warning: Nova.app is signed ad hoc, so macOS asks for its permissions again whenever it is rebuilt" >&2
        fi
    fi
}

choose_identity

# Nova.app, whose executable runs Python inside a process macOS names Nova (see
# nova_launcher.swift). macOS keys the microphone, Accessibility and Automation grants to the
# app's signature: Nova's certificate's is the same in every build, but an ad hoc one isn't, so
# a rebuild signed ad hoc asks for them again. It is built only when nova_launcher.swift,
# Info.plist, the icons or the identity it is signed with (and which certificate) changed
# since it was last built, by the mark kept in the venv, as the packages' is; so moving from
# ad hoc to the certificate rebuilds it once. It is built in a folder of its own beside Nova's and moved into place, so a
# failure part way leaves the old app whole. Without the Command Line Tools (swiftc) an earlier
# Nova is kept, or else Nova is a shell script which runs the venv's python3, and macOS then
# names the process Python.
app_mark="$venv/nova-app.sha256"
iconset="$mac/icons/Nova.iconset"

# Info.plist as Nova.app carries it: the code's, with the id this Mac's Nova goes by filled in
# where the code's has a placeholder. The mark is taken over this, not over the code's file, so
# a Mac whose Nova.app was built before the placeholder, from a file which named its id, finds
# the very same bytes here and builds nothing again.
filled_plist() {
    sed "s/@NOVA_BUNDLE_ID@/$bundle_id/" "$mac/Info.plist"
}
sources_hash=$( (hash_of "$mac/nova_launcher.swift"; filled_plist | shasum -a 256 | cut -d ' ' -f 1
                 for icon in "$iconset"/*.png; do hash_of "$icon"; done) | shasum -a 256 | cut -d ' ' -f 1)

# The SHA-1 of Nova's certificate, from its keychain (reading a certificate needs no
# password), or nothing if it can't be read.
certificate_sha1() {
    limit 120 security find-certificate -c "Nova Code Signing" -Z "$keychain" < /dev/null 2> /dev/null \
        | sed -n 's/^SHA-1 hash: \([0-9A-Fa-f]*\)$/\1/p' | head -n 1
}

# Which certificate, so a deploy which made a new one rebuilds Nova.app there and then, with
# him at the Mac, rather than leaving it to an update with nobody there.
certificate_id=""
if [ "$identity" = certificate ]; then certificate_id=$(certificate_sha1 || true); fi

# The app mark for Nova.app built from these sources and signed with the identity given, with
# the certificate's SHA-1 when it is the certificate.
app_hash_for() {
    local word="$1"
    if [ "$word" = certificate ]; then word="certificate $certificate_id"; fi
    printf '%s %s\n' "$sources_hash" "$word" | shasum -a 256 | cut -d ' ' -f 1
}

app_hash=$(app_hash_for "$identity")

# Signs $build/Nova.app with Nova's certificate, from her keychain, which is unlocked. Some
# Macs (macOS 26.7) find no identity in a keychain which isn't in the user's search list, though
# codesign is told which keychain to look in. Only when that has failed is it signed again with
# the keychain added to the list, which is put back as it was however this ends - in a subshell,
# for its trap. A list which can't be read is left alone, as there would be nothing to put back.
sign_with_certificate() {
    local refused line
    local listed=()
    if refused=$(limit 120 codesign --force --keychain "$keychain" --sign "Nova Code Signing" \
            "$build/Nova.app" 2>&1 < /dev/null); then
        return 0
    fi
    while IFS= read -r line; do
        # Each is said as spaces, then its path in quotes.
        line="${line#*\"}"
        line="${line%\"*}"
        if [ -n "$line" ] && [ "$line" != "$keychain" ]; then listed+=("$line"); fi
    done < <(limit 120 security list-keychains -d user < /dev/null 2> /dev/null)
    if [ "${#listed[@]}" = 0 ]; then
        printf '%s\n' "$refused" >&2
        return 1
    fi
    (
        trap 'limit 120 security list-keychains -d user -s "${listed[@]}" < /dev/null' EXIT
        trap 'exit 1' HUP INT TERM
        limit 120 security list-keychains -d user -s "${listed[@]}" "$keychain" < /dev/null || exit 1
        limit 120 codesign --force --keychain "$keychain" --sign "Nova Code Signing" "$build/Nova.app" < /dev/null || exit 1
    )
}

# Signs $build/Nova.app with the identity chosen, setting signed to the one it used. With the
# certificate it unlocks the keychain, signs, and locks it again. If that fails, an update
# returns 3, setting sign_failed, and never signs ad hoc, which would cost the grants with
# nobody there; a deploy signs ad hoc and warns. Signing ad hoc marks it in data/signing/adhoc,
# and signing with the certificate clears the mark.
signed=""
sign_failed=no
sign_bundle() {
    if [ "$identity" = certificate ]; then
        if [ -f "$keychain" ] && unlock_keychain && sign_with_certificate; then
            lock_keychain
            rm -f "$adhoc_mark"
            signed=certificate
            return 0
        fi
        lock_keychain
        if [ "$from_update" = yes ]; then
            sign_failed=yes
            echo "Couldn't sign Nova.app with Nova's certificate, so it isn't signed ad hoc in an update" >&2
            return 3
        fi
        echo "Warning: couldn't sign Nova.app with Nova's certificate, so it is signed ad hoc, and the next run of Nova's installer tries the certificate again" >&2
    fi
    limit 120 codesign --force --sign - "$build/Nova.app" < /dev/null || return 1
    mkdir -p "$signing" && : > "$adhoc_mark" || return 1
    signed=adhoc
}

# Makes a bundle in $build/Nova.app, with the given executable step, then signs it.
make_bundle() {
    local executable="$1"
    mkdir -p "$build/Nova.app/Contents/MacOS" "$build/Nova.app/Contents/Resources" || return 1
    filled_plist > "$build/Nova.app/Contents/Info.plist" || return 1
    iconutil -c icns -o "$build/Nova.app/Contents/Resources/Nova.icns" "$iconset" || return 1
    "$executable" "$build/Nova.app/Contents/MacOS/Nova" || return 1
    sign_bundle || return $?
}

# In Swift 5's language mode, which Task 0's draft was proven in, whatever a newer swiftc's
# default is.
compile_nova() {
    swiftc -O -swift-version 5 -o "$1" "$mac/nova_launcher.swift"
}

# Task 0's fallback B: no Python in the process, but Nova runs.
script_nova() {
    cat > "$1" <<'NOVA' || return 1
#!/bin/bash
venv="$HOME/Library/Application Support/Nova/app/venv"
if [ $# -eq 0 ] || { [ $# -eq 1 ] && [ "${1#-psn_}" != "$1" ]; }; then
    set -- "$HOME/Library/Application Support/Nova/app/scripts/mac/launcher.py" --open
fi
exec "$venv/bin/python3" "$@"
NOVA
    chmod 755 "$1"
}

# In a move, has macOS forget what it kept under the id moved from: the privacy grants, which
# would otherwise stay listed as a Nova which is switched on and no longer honoured (decision
# 0043 met one), and the app's preferences; and the same for a test build's id, if this Mac
# ever ran one. Called only once the new Nova.app is built and signed, and before it takes the
# old one's place, as tccutil looks the app up by its id. Never a failure: what can't be
# cleared is said, with the command. Sets forgot, for the sentence if the move then stops.
forgot=no
forget_old_id() {
    local stale
    if [ -z "$old_id" ]; then return 0; fi
    echo "Having macOS forget the permissions and preferences it kept under $old_id"
    forgot=yes
    if ! limit 60 tccutil reset All "$old_id" < /dev/null > /dev/null 2>&1; then
        echo "Warning: macOS wouldn't forget the permissions it kept under $old_id: once Nova is running, try tccutil reset All $old_id" >&2
    fi
    limit 60 defaults delete "$old_id" < /dev/null > /dev/null 2>&1 || true
    stale="$old_id.test"
    limit 60 tccutil reset All "$stale" < /dev/null > /dev/null 2>&1 || true
    limit 60 defaults delete "$stale" < /dev/null > /dev/null 2>&1 || true
    return 0
}

# Moves the bundle built into place, the old one aside first and gone after - or put back,
# if the new one can't be moved in.
place_bundle() {
    forget_old_id
    rm -rf "$bundle.old"
    if [ -d "$bundle" ]; then mv "$bundle" "$bundle.old" || return 1; fi
    if ! mv "$build/Nova.app" "$bundle"; then
        if [ -d "$bundle.old" ]; then mv "$bundle.old" "$bundle"; fi
        return 1
    fi
    rm -rf "$bundle.old"
}

# Says, in the line update_mac.sh reads, that Nova.app was built and how it was signed.
say_rebuilt() {
    echo "Nova.app rebuilt, signed: $signed"
}

build=""
if [ "$app_hash" = "$(cat "$app_mark" 2>/dev/null || true)" ] && [ -x "$nova" ]; then
    echo "Nova.app is as nova_launcher.swift, Info.plist, its icons and its signing say"
elif xcode-select -p > /dev/null 2>&1; then
    echo "Building Nova.app"
    build=$(mktemp -d "$base/nova-app-build.XXXXXX")
    if make_bundle compile_nova && place_bundle; then
        # The mark is for the identity it was signed with, so a deploy which fell back to ad hoc
        # tries the certificate again next time.
        app_hash=$(app_hash_for "$signed")
        printf '%s\n' "$app_hash" > "$app_mark"
        say_rebuilt
    elif [ "$sign_failed" != yes ]; then
        echo "Warning: couldn't build Nova.app, so the one before is kept if there is one" >&2
        # A first install has none, so Nova.app runs Python by a script, with no mark written,
        # so the next install tries Swift again.
        if [ ! -x "$nova" ]; then
            echo "Warning: there's no Nova.app before it, so Nova.app runs Python by a script, and macOS names it Python" >&2
            rm -rf "$build"
            build=$(mktemp -d "$base/nova-app-build.XXXXXX")
            if make_bundle script_nova && place_bundle; then say_rebuilt; else echo "Warning: couldn't make Nova.app either way" >&2; fi
        fi
    fi
elif [ -x "$nova" ]; then
    echo "Warning: there's no swiftc (the Command Line Tools: xcode-select --install), so Nova.app is left as it is" >&2
else
    echo "Warning: there's no swiftc (the Command Line Tools: xcode-select --install), so Nova.app runs Python by a script, and macOS names it Python" >&2
    build=$(mktemp -d "$base/nova-app-build.XXXXXX")
    if make_bundle script_nova && place_bundle; then say_rebuilt; else echo "Warning: couldn't make Nova.app either way" >&2; fi
fi
if [ -n "$build" ]; then rm -rf "$build"; fi
# In an update, a Mac with the certificate which couldn't sign with it stops here, with the
# Nova.app before in place, and update_mac.sh takes the code back.
if [ "$sign_failed" = yes ]; then
    echo "Nova.app couldn't be signed with Nova's certificate, so the Nova.app before is left in place and the install stops here (exit 3)" >&2
    exit 3
fi
# A move stops here unless the Nova.app in place now carries the new id: without the Command
# Line Tools, or with a build or a move into place which failed, the one before was kept, and
# the new id's LaunchAgents must not be written for an app which still goes by the old.
# Nothing of the old id's has been removed, so the Mac is whole under it.
if [ -n "$old_id" ] && [ "$(id_of_app "$bundle" || true)" != "$bundle_id" ]; then
    if [ "$forgot" = yes ]; then
        echo "Nova.app couldn't be put in place under its new id, so Nova is still under $old_id with its LaunchAgents, and nothing else was moved. macOS had already been told to forget its permissions, so it asks for them again." >&2
    else
        echo "Nova.app couldn't be built under its new id, so Nova is as it was, under $old_id with its LaunchAgents and its permissions: nothing was moved." >&2
    fi
    exit 1
fi

# The three LaunchAgents, run in his own login session (Aqua), so Nova has his microphone,
# speakers and menu bar, as an interactive process, so macOS doesn't hold it back. Each is
# named after the id this Mac's Nova goes by. The first two run the launcher through Nova.app.
# <id> starts it at login, with --logon so the launcher can tell that start from the others,
# and launchd starts it again if it ends with anything but 0 (Quit, "Start at login" off and a
# stop all end it with 0). <id>.start is there for a deploy to start: it has neither RunAtLoad
# nor KeepAlive, as KeepAlive's SuccessfulExit implies RunAtLoad, which would start it at every
# login too, whatever "Start at login" says. <id>.update is there for the satellite to start
# when the brain sends an update: it runs update_mac.sh from the update folder, the copy the
# satellite put there, so replacing the app can't change it mid-run, logging beside it. It has
# neither RunAtLoad nor KeepAlive either, and AbandonProcessGroup, so the Nova it starts again
# isn't ended with it. A file is written only when it differs. The deploy's and the update's
# agents are loaded now if launchd hasn't them (loading one runs nothing), and reloaded if the
# file changed while nothing runs from it; the logon agent is left for launchd to load at the
# next login, since loading it now would start Nova, and an install starts nothing.
#
# The update agent runs through Nova.app's program too, though it only runs a shell script:
# macOS names a LaunchAgent in Login Items by its program, and beside two lines called Nova a
# third called "bash" looks like something to switch off, which stops updates reaching the Mac.
# Nova.app's program is Python, so it is given one line of it, which hands straight over to
# bash running the helper, in the same process: nothing of Nova is left running under the
# update, and its command line is bash's, which stop_nova.sh never takes for one of Nova's.
# First it puts back the two signals Python ignores (a closed pipe, a file too big), which
# everything the helper runs would otherwise inherit, and takes out of the environment what
# Nova.app's program put in for Python. The line names no file of the installed code, so an
# update taken back, which puts the old code back but not this agent, leaves it working. It is
# kept clear of the dollar signs, backticks and backslashes the heredoc below would act on, and
# of the three characters XML keeps for itself.
update_program='import os, signal, sys; signal.signal(signal.SIGPIPE, signal.SIG_DFL); signal.signal(signal.SIGXFSZ, signal.SIG_DFL); os.environ.pop("PYTHONEXECUTABLE", None); os.environ.pop("__PYVENV_LAUNCHER__", None); os.execv("/bin/bash", ["/bin/bash", sys.argv[1]])'
write_logon_plist() {
    cat > "$1" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>$bundle_id</string>
	<key>ProgramArguments</key>
	<array>
		<string>$nova</string>
		<string>$launcher</string>
		<string>--logon</string>
	</array>
	<key>RunAtLoad</key>
	<true/>
	<key>KeepAlive</key>
	<dict>
		<key>SuccessfulExit</key>
		<false/>
	</dict>
	<key>LimitLoadToSessionType</key>
	<string>Aqua</string>
	<key>ProcessType</key>
	<string>Interactive</string>
</dict>
</plist>
PLIST
}

write_start_plist() {
    cat > "$1" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>$bundle_id.start</string>
	<key>ProgramArguments</key>
	<array>
		<string>$nova</string>
		<string>$launcher</string>
	</array>
	<key>LimitLoadToSessionType</key>
	<string>Aqua</string>
	<key>ProcessType</key>
	<string>Interactive</string>
</dict>
</plist>
PLIST
}

write_update_plist() {
    cat > "$1" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>$bundle_id.update</string>
	<key>ProgramArguments</key>
	<array>
		<string>$nova</string>
		<string>-P</string>
		<string>-c</string>
		<string>$update_program</string>
		<string>$data/update/update_mac.sh</string>
	</array>
	<key>AbandonProcessGroup</key>
	<true/>
	<key>StandardOutPath</key>
	<string>$data/update/update_mac.log</string>
	<key>StandardErrorPath</key>
	<string>$data/update/update_mac.log</string>
	<key>LimitLoadToSessionType</key>
	<string>Aqua</string>
	<key>ProcessType</key>
	<string>Interactive</string>
</dict>
</plist>
PLIST
}

# Writes one agent's file, by the function given, if it differs. Says "changed" if it did.
write_agent() {
    local label="$1" writer="$2" file="$agents/$1.plist"
    "$writer" "$file.new"
    if [ -f "$file" ] && cmp -s "$file.new" "$file"; then
        rm -f "$file.new"
        echo "same"
    else
        mv -f "$file.new" "$file"
        echo "changed"
    fi
}

# Loads an agent if launchd hasn't it, or reloads it if its file changed (the second argument)
# while nothing runs from it.
load_agent() {
    local label="$1" changed="$2"
    if ! launchctl print "gui/$uid/$label" > /dev/null 2>&1; then
        echo "Loading $label"
        launchctl bootstrap "gui/$uid" "$agents/$label.plist" \
            || echo "Warning: couldn't load $label (are you logged in at the Mac?); it loads at the next login" >&2
    elif [ "$changed" = changed ]; then
        if launchctl print "gui/$uid/$label" 2>/dev/null | grep 'state = running' > /dev/null; then
            echo "Something runs from $label, so its new file is loaded at the next login"
        else
            echo "Reloading $label"
            launchctl bootout "gui/$uid/$label" || true
            launchctl bootstrap "gui/$uid" "$agents/$label.plist" \
                || echo "Warning: couldn't load $label again; it loads at the next login" >&2
        fi
    fi
}

label="$bundle_id"
if [ "$(write_agent "$label" write_logon_plist)" = changed ]; then
    echo "Wrote $agents/$label.plist, which launchd loads at the next login"
fi
label="$bundle_id.start"
load_agent "$label" "$(write_agent "$label" write_start_plist)"
label="$bundle_id.update"
load_agent "$label" "$(write_agent "$label" write_update_plist)"

# Any other LaunchAgent of Nova's: one whose file runs this Nova.app's program, or the update's
# helper, under a name which isn't one of the three above. A move leaves the old id's three,
# and anything which built Nova.app under another id for a while leaves that id's. Left
# there, a second logon agent would start a second launcher at every login (only one runs,
# by the launcher's lock). They are found by what they run, never by a name written here.
# After the three above, so the Mac is never without an agent to start Nova at login; and
# never in an update, which is itself run by an update agent and must not remove one.
retire_other_agents() {
    local file label
    for file in "$agents"/*.plist; do
        [ -f "$file" ] || continue
        label=$(basename "$file" .plist)
        case "$label" in
            "$bundle_id" | "$bundle_id.start" | "$bundle_id.update") continue ;;
        esac
        if ! grep -F "<string>$nova</string>" "$file" > /dev/null \
            && ! grep -F "<string>$data/update/update_mac.sh</string>" "$file" > /dev/null; then
            continue
        fi
        echo "Removing the LaunchAgent $label, which Nova no longer goes by"
        launchctl bootout "gui/$uid/$label" > /dev/null 2>&1 || true
        if ! rm -f "$file"; then
            echo "Warning: couldn't remove $file: delete it, or two of Nova's agents start it at login (only one Nova runs)" >&2
        fi
    done
}
if [ "$from_update" != yes ]; then retire_other_agents; fi

# The copy of the code and Nova.app the last update kept is of the old id, and no update
# takes back to it across a move.
if [ -n "$old_id" ]; then
    rm -rf "$data/update/previous"
    echo "Nova on this Mac now goes by $bundle_id"
fi

if [ ! -f "$config/.env" ]; then
    echo "No password for the brain yet: Nova's installer, scripts/mac/setup.sh, asks for it"
fi
echo "Installed"
