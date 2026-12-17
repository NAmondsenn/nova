# Stops and starts Nova on this Mac: the one stop and the one start, sourced by
# scripts/deploy_mac.sh's part on the Mac and by update_mac.sh, so the two can't drift, and by
# Nova's installer and uninstaller (setup.sh, uninstall.sh). It says which id Nova's app goes by
# too, for those and for install.sh: nova_id, the id a new install is given, and
#
#   id_of_app <bundle>
#                  prints the bundle id the Nova.app there carries, which is the id that Mac's
#                  Nova goes by, whatever nova_id is: its LaunchAgents are named after it. Returns
#                  1, printing nothing, if there is no Nova.app there or it gives no id made of
#                  letters, digits, dots and hyphens alone.
#
# The stop and the start are three functions:
#
#   nova_running   true while anything of Nova's runs
#   stop_nova      sends the launchers SIGTERM, which gives the satellite its clean-up, and
#                  waits up to 15 s for every Nova process to end; anything of Nova's still
#                  there (a satellite whose launcher was gone) is sent SIGTERM too and given
#                  12 s more. Returns 1 if even that stays.
#   start_nova_checked <bundle>
#                  starts Nova through the deploy's LaunchAgent, <id>.start for the id <bundle>
#                  carries (or opens <bundle> at once if it gives none), and checks it really runs, as
#                  launchd can say yes to a kickstart and then fail to spawn (seen once on a
#                  new signature: OS_REASON_CODESIGNING). Does nothing if Nova already runs. It
#                  waits up to 10 s after each kickstart, says launchd's last exit reason if
#                  it isn't running, and kicks again, three kickstarts at most; then it opens
#                  <bundle> and waits 10 s more. Returns 1 if Nova never ran.
#
# The launchers end with 0 on SIGTERM, so launchd doesn't start them again. Nova lives under
# ~/Library/Application Support/Nova and ~/Applications/Nova.app; NOVA_MAC_BASE and
# NOVA_MAC_APP_BUNDLE stand in for them in tests only. Nothing here matches the update itself,
# which runs from data/update, nor install.sh run from the code being installed.
#
# Plain ASCII, and nothing newer than the bash 3.2 macOS ships.

# The id a new install's Nova.app is given: its bundle id. The one place the scripts name it
# (voice_assistant/mac_identity.py is Python's, and a test holds the two to each other). A Mac
# already installed goes by whatever its own Nova.app says, which may be an earlier id: only
# the installer, with the user at the Mac, ever changes it.
nova_id="io.github.namondsenn.nova"

# Read by the shell alone, from the Info.plist install.sh wrote as text: the line after the
# key's.
id_of_app() {
    local plist="$1/Contents/Info.plist" line found=no
    [ -f "$plist" ] || return 1
    while IFS= read -r line || [ -n "$line" ]; do
        if [ "$found" = yes ]; then
            line="${line#*<string>}"
            line="${line%%</string>*}"
            case "$line" in
                "" | *[!A-Za-z0-9.-]*) return 1 ;;
            esac
            printf '%s' "$line"
            return 0
        fi
        case "$line" in
            *"<key>CFBundleIdentifier</key>"*) found=yes ;;
        esac
    done < "$plist"
    return 1
}

app="${NOVA_MAC_BASE:-$HOME/Library/Application Support/Nova}/app"
nova="${NOVA_MAC_APP_BUNDLE:-$HOME/Applications/Nova.app}/Contents/MacOS/Nova"
# Nova's processes: anything run from Nova.app's executable, and any Python running the
# launcher or the satellite (as when Nova.app is a script, whose python3 macOS's framework
# Python runs under another name).
pattern="^$nova( |$)| $app/(satellite\.py|scripts/mac/launcher\.py)( |$)"
# The launchers: launcher.py, and Nova.app's executable with no arguments (or an older
# macOS's -psn_ one), as when Nova.app is opened by hand, which runs the launcher itself.
launchers="^$nova( -psn_[^ ]*)?$| $app/scripts/mac/launcher\.py( |$)"

nova_running() {
    pgrep -f "$pattern" > /dev/null
}

stop_nova() {
    local tries
    echo "Stopping Nova"
    pkill -TERM -f "$launchers" || true
    tries=0
    while nova_running && [ "$tries" -lt 30 ]; do sleep 0.5; tries=$((tries + 1)); done
    if nova_running; then
        echo "Something of Nova's is still running, so it is sent SIGTERM too"
        pkill -TERM -f "$pattern" || true
        tries=0
        # Longer than the launcher's own 10 s for its satellite's clean-up, as one may be in it.
        while nova_running && [ "$tries" -lt 24 ]; do sleep 0.5; tries=$((tries + 1)); done
    fi
    if nova_running; then return 1; fi
}

# Waits up to 10 counted seconds for Nova to run.
wait_nova_running() {
    local tries=0
    while ! nova_running && [ "$tries" -lt 10 ]; do sleep 1; tries=$((tries + 1)); done
    nova_running
}

start_nova_checked() {
    local bundle="$1" label kicks=0 reason
    nova_running && return 0
    if label=$(id_of_app "$bundle"); then
        label="$label.start"
    else
        echo "Nova.app doesn't say which id it goes by, so no LaunchAgent is started and Nova.app is opened instead"
        kicks=3
    fi
    while [ "$kicks" -lt 3 ]; do
        if ! launchctl kickstart "gui/$(id -u)/$label"; then
            echo "launchd couldn't start $label, so Nova.app is opened instead"
            break
        fi
        kicks=$((kicks + 1))
        wait_nova_running && return 0
        reason=$(launchctl print "gui/$(id -u)/$label" 2>/dev/null | grep "last exit reason" | head -n 1 | sed 's/^[[:space:]]*//') || true
        echo "launchd started $label but Nova isn't running${reason:+ ($reason)}"
    done
    # One which came up just after the last wait isn't opened a second time.
    nova_running && return 0
    open "$bundle"
    wait_nova_running && return 0
    echo "Nova didn't start, even with Nova.app opened"
    return 1
}
