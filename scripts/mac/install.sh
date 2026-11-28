#!/bin/bash
# Installs Nova's satellite on this Mac, for the user running it, under
# ~/Library/Application Support/Nova: app (the code, and its venv), config and data, with
# Nova.app in ~/Applications and two LaunchAgents in ~/Library/LaunchAgents. Run it over ssh
# by scripts/deploy_mac.sh, or by hand from the folder the code is in:
#
#   bash scripts/mac/install.sh --source <folder>
#
# It's safe to run again, which is how an update goes: the code is copied over, the packages
# are installed again only if requirements-mac.txt changed, Nova.app is built again only if
# what it's built from changed, data/lib/libspeexdsp.1.dylib (the echo canceller's library)
# is fetched again only if it isn't the pinned one, the settings file is left alone if there
# is one, and a LaunchAgent's file is written only if it differs. It never writes .env: the
# password the brain's `add-satellite mac` gave goes in config/.env by hand, as
# NOVA_BACKEND_TOKEN=<password>. It never touches the logon choice (data/no_logon_start),
# and starts and stops nothing.
#
# Plain ASCII, and nothing newer than the bash 3.2 macOS ships. The only Python it uses is
# python.org's 3.13, a framework in /Library/Frameworks; Apple's own is left alone.

set -euo pipefail

source_folder=""
while [ $# -gt 0 ]; do
    case "$1" in
        --source) source_folder="${2:-}"; shift 2 ;;
        *) echo "Unknown argument $1 (the only one is --source <folder>)" >&2; exit 2 ;;
    esac
done
if [ -z "$source_folder" ] || [ ! -f "$source_folder/satellite.py" ]; then
    echo "Give --source <folder>, the folder holding Nova's code (it has satellite.py)" >&2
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

mkdir -p "$app" "$config" "$data" "$HOME/Applications" "$agents"

# The SHA-256 of a file, as hex.
hash_of() {
    shasum -a 256 "$1" | cut -d ' ' -f 1
}

# The code. --delete drops files which are gone from the source, but not the venv, which
# isn't in it (an excluded file isn't deleted).
echo "Copying the code to $app"
rsync -a --delete --exclude venv "$source_folder/" "$app/"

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
    curl -fsSL -o "$temp/speexdsp.conda" "$speex_url" || { rm -rf "$temp"; echo "the download failed"; return 1; }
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

# Nova.app, whose executable runs Python inside a process macOS names Nova (see
# nova_launcher.swift). macOS keys the microphone and Accessibility grants to the app's ad-hoc
# signature, so a rebuild asks for them again: it is built only when nova_launcher.swift,
# Info.plist or the icons changed since it was last built, by the mark kept in the venv, as
# the packages' is. It is built in a folder of its own beside Nova's and moved into place, so a
# failure part way leaves the old app whole. Without the Command Line Tools (swiftc) an earlier
# Nova is kept, or else Nova is a shell script which runs the venv's python3, and macOS then
# names the process Python.
app_mark="$venv/nova-app.sha256"
iconset="$mac/icons/Nova.iconset"
app_hash=$( (hash_of "$mac/nova_launcher.swift"; hash_of "$mac/Info.plist"
             for icon in "$iconset"/*.png; do hash_of "$icon"; done) | shasum -a 256 | cut -d ' ' -f 1)

# Makes a bundle in $build/Nova.app, with the given executable step, then signs it.
make_bundle() {
    local executable="$1"
    mkdir -p "$build/Nova.app/Contents/MacOS" "$build/Nova.app/Contents/Resources" || return 1
    cp "$mac/Info.plist" "$build/Nova.app/Contents/Info.plist" || return 1
    iconutil -c icns -o "$build/Nova.app/Contents/Resources/Nova.icns" "$iconset" || return 1
    "$executable" "$build/Nova.app/Contents/MacOS/Nova" || return 1
    codesign --force --sign - "$build/Nova.app" || return 1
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

# Moves the bundle built into place, the old one aside first and gone after - or put back,
# if the new one can't be moved in.
place_bundle() {
    rm -rf "$bundle.old"
    if [ -d "$bundle" ]; then mv "$bundle" "$bundle.old" || return 1; fi
    if ! mv "$build/Nova.app" "$bundle"; then
        if [ -d "$bundle.old" ]; then mv "$bundle.old" "$bundle"; fi
        return 1
    fi
    rm -rf "$bundle.old"
}

build=""
if [ "$app_hash" = "$(cat "$app_mark" 2>/dev/null || true)" ] && [ -x "$nova" ]; then
    echo "Nova.app is as nova_launcher.swift, Info.plist and its icons say"
elif xcode-select -p > /dev/null 2>&1; then
    echo "Building Nova.app"
    build=$(mktemp -d "$base/nova-app-build.XXXXXX")
    if make_bundle compile_nova && place_bundle; then
        printf '%s\n' "$app_hash" > "$app_mark"
        echo "Built $bundle"
    else
        echo "Warning: couldn't build Nova.app, so the one before is kept if there is one" >&2
        # A first install has none, so Nova.app runs Python by a script, with no mark written,
        # so the next install tries Swift again.
        if [ ! -x "$nova" ]; then
            echo "Warning: there's no Nova.app before it, so Nova.app runs Python by a script, and macOS names it Python" >&2
            rm -rf "$build"
            build=$(mktemp -d "$base/nova-app-build.XXXXXX")
            make_bundle script_nova && place_bundle || echo "Warning: couldn't make Nova.app either way" >&2
        fi
    fi
elif [ -x "$nova" ]; then
    echo "Warning: there's no swiftc (the Command Line Tools: xcode-select --install), so Nova.app is left as it is" >&2
else
    echo "Warning: there's no swiftc (the Command Line Tools: xcode-select --install), so Nova.app runs Python by a script, and macOS names it Python" >&2
    build=$(mktemp -d "$base/nova-app-build.XXXXXX")
    make_bundle script_nova && place_bundle || echo "Warning: couldn't make Nova.app either way" >&2
fi
if [ -n "$build" ]; then rm -rf "$build"; fi

# The two LaunchAgents, run in his own login session (Aqua), so Nova has his microphone,
# speakers and menu bar, as an interactive process, so macOS doesn't hold it back. Both run the
# launcher through Nova.app. uk.amondsen.nova starts it at login, with --logon so the launcher
# can tell that start from the others, and launchd starts it again if it ends with anything but
# 0 (Quit, "Start at login" off and a stop all end it with 0). uk.amondsen.nova.start is there
# for a deploy to start: it has neither RunAtLoad nor KeepAlive, as KeepAlive's SuccessfulExit
# implies RunAtLoad, which would start it at every login too, whatever "Start at login" says.
# A file is written only when it differs. The deploy's agent is loaded now if launchd hasn't it
# (loading it runs nothing), and reloaded if its file changed while nothing runs from it; the
# logon agent is left for launchd to load at the next login, since loading it now would start
# Nova, and an install starts nothing.
write_logon_plist() {
    cat > "$1" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>uk.amondsen.nova</string>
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
	<string>uk.amondsen.nova.start</string>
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

label=uk.amondsen.nova
if [ "$(write_agent "$label" write_logon_plist)" = changed ]; then
    echo "Wrote $agents/$label.plist, which launchd loads at the next login"
fi
label=uk.amondsen.nova.start
start_changed=$(write_agent "$label" write_start_plist)
if ! launchctl print "gui/$uid/$label" > /dev/null 2>&1; then
    echo "Loading $label"
    launchctl bootstrap "gui/$uid" "$agents/$label.plist" \
        || echo "Warning: couldn't load $label (is he logged in at the Mac?); it loads at the next login" >&2
elif [ "$start_changed" = changed ]; then
    if launchctl print "gui/$uid/$label" 2>/dev/null | grep 'state = running' > /dev/null; then
        echo "Nova runs from $label, so its new file is loaded at the next login"
    else
        echo "Reloading $label"
        launchctl bootout "gui/$uid/$label" || true
        launchctl bootstrap "gui/$uid" "$agents/$label.plist" \
            || echo "Warning: couldn't load $label again; it loads at the next login" >&2
    fi
fi

if [ ! -f "$config/.env" ]; then
    echo "No password yet: put NOVA_BACKEND_TOKEN=<the password add-satellite mac gave> in $config/.env"
fi
echo "Installed"
