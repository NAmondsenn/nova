#!/bin/bash
# Says how Nova stands on this Mac, and changes nothing: each Nova process (its pid and what
# it runs), the three LaunchAgents of the id Nova.app goes by as launchd has them, any other
# LaunchAgent file which runs Nova.app (one left by an earlier id), Nova.app's bundle id and signature,
# whether "Start at login" is off (data/no_logon_start), the venv's Python and the commit
# installed.
# Run it on the Mac, or from another machine over ssh, with the Mac's name in place of the-mac:
#
#   ssh the-mac bash -s < scripts/mac/check_app.sh
#
# What it prints names the Mac's folders, so look it over before you share it.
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

# The agents are named after the id the Nova.app here carries, which is the id in use.
id=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$bundle/Contents/Info.plist" 2>/dev/null || true)
if [ -z "$id" ]; then
    echo "== LaunchAgents"
    echo "Nova.app gives no bundle id, so its agents can't be named"
else
    for label in "$id" "$id.start" "$id.update"; do
        echo "== LaunchAgent $label"
        if [ -f "$HOME/Library/LaunchAgents/$label.plist" ]; then echo "file: there"; else echo "file: missing"; fi
        if launchctl print "gui/$uid/$label" 2>/dev/null | grep -E '^[[:space:]]*(state|pid|last exit code|runs) = '; then
            :
        else
            echo "not loaded"
        fi
    done
fi

echo "== Other LaunchAgents which run Nova.app"
others=""
for file in "$HOME/Library/LaunchAgents"/*.plist; do
    [ -f "$file" ] || continue
    case "$(basename "$file" .plist)" in
        "$id" | "$id.start" | "$id.update") continue ;;
    esac
    # Nova.app's program as an agent's file names it: its path, then the end of the string.
    if grep -F "$nova<" "$file" >/dev/null; then
        echo "$file"
        others=yes
    fi
done
if [ -z "$others" ]; then echo "none"; fi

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
