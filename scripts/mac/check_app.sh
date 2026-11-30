#!/bin/bash
# Says how Nova stands on this Mac, and changes nothing: each Nova process (its pid and what
# it runs), the three LaunchAgents as launchd has them, Nova.app's bundle id and signature,
# whether "Start at login" is off (data/no_logon_start), the venv's Python and the commit
# installed.
# Run from CT 109, with what it prints shown only through the mask, as it names his folders:
#
#   ssh mac bash -s < scripts/mac/check_app.sh 2>&1 | python3 ~/work/homelab/tools/labmask.py --mask
#
# Plain ASCII, and nothing newer than the bash 3.2 macOS ships.

set -uo pipefail

base="$HOME/Library/Application Support/Nova"
app="$base/app"
bundle="$HOME/Applications/Nova.app"
nova="$bundle/Contents/MacOS/Nova"
uid=$(id -u)

echo "== Nova's processes"
pids=$(pgrep -f "^$nova( |$)| $app/(satellite\.py|scripts/mac/launcher\.py)( |$)" || true)
if [ -z "$pids" ]; then
    echo "none"
else
    for pid in $pids; do
        ps -o pid=,command= -p "$pid"
    done
fi

for label in uk.amondsen.nova uk.amondsen.nova.start uk.amondsen.nova.update; do
    echo "== LaunchAgent $label"
    if [ -f "$HOME/Library/LaunchAgents/$label.plist" ]; then echo "file: there"; else echo "file: missing"; fi
    if launchctl print "gui/$uid/$label" 2>/dev/null | grep -E '^[[:space:]]*(state|pid|last exit code|runs) = '; then
        :
    else
        echo "not loaded"
    fi
done

echo "== Nova.app"
if [ -d "$bundle" ]; then
    /usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$bundle/Contents/Info.plist" 2>&1
    codesign -dv "$bundle" 2>&1 | grep -E '^(Identifier|Signature|CodeDirectory)'
    file "$nova"
else
    echo "missing"
fi

echo "== Start at login"
if [ -f "$base/data/no_logon_start" ]; then echo "off (no_logon_start is there)"; else echo "on"; fi

echo "== Python"
if [ -x "$app/venv/bin/python3" ]; then "$app/venv/bin/python3" --version 2>&1; else echo "no venv"; fi

echo "== COMMIT"
if [ -f "$app/COMMIT" ]; then cat "$app/COMMIT"; else echo "none"; fi
