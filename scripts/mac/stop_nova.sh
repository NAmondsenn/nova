# Stops Nova on this Mac: the one stop, sourced by scripts/deploy_mac.sh's part on the Mac and
# by update_mac.sh, so the two can't drift. It defines two functions:
#
#   nova_running   true while anything of Nova's runs
#   stop_nova      sends the launchers SIGTERM, which gives the satellite its clean-up, and
#                  waits up to 15 s for every Nova process to end; anything of Nova's still
#                  there (a satellite whose launcher was gone) is sent SIGTERM too and given
#                  12 s more. Returns 1 if even that stays.
#
# The launchers end with 0 on SIGTERM, so launchd doesn't start them again. Nova lives under
# ~/Library/Application Support/Nova and ~/Applications/Nova.app; NOVA_MAC_BASE and
# NOVA_MAC_APP_BUNDLE stand in for them in tests only. Nothing here matches the update itself,
# which runs from data/update, nor install.sh run from the code being installed.
#
# Plain ASCII, and nothing newer than the bash 3.2 macOS ships.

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
