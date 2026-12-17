#!/bin/bash
# Removes Nova from this Mac, for the user running it. Run it yourself, in Terminal, from the
# folder Nova's code is in, or from the copy every install keeps:
#
#   bash scripts/mac/uninstall.sh
#   bash "$HOME/Library/Application Support/Nova/app/scripts/mac/uninstall.sh"
#
# It asks first, and removes only what an install of Nova put there, each thing by its name:
#
#   - Nova is stopped. If Nova has the microphone muted (macOS has no mute for it, so that is
#     its input volume at 0), Nova is asked to quit the way macOS itself asks an app to, which
#     is the one stop at which Nova turns the microphone back on; whatever is left is stopped
#     as an update stops it.
#   - Nova's LaunchAgents are taken out of launchd and their files removed: the three named
#     after the id its Nova.app goes by, and any other whose file runs that Nova.app.
#   - macOS is told to forget the permissions and the preferences it kept under that id,
#     while Nova.app is still there to be found by it.
#   - Nova.app goes from ~/Applications, and the code, its Python environment and everything
#     Nova saved go from ~/Library/Application Support/Nova.
#   - The settings, the password for the brain, Nova's signing certificate and its logs are
#     asked about on their own, and kept unless told otherwise: a later install picks them up.
#
# python.org's Python and Apple's Command Line Tools, which Nova needed and didn't install, stay.
# The brain still knows this Mac afterwards, which the last line says how to end.
#
# Plain ASCII, and nothing newer than the bash 3.2 macOS ships. Everything is in one function,
# read whole before any of it runs, as the copy an install keeps removes itself as it goes.

set -uo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
base="$HOME/Library/Application Support/Nova"
app="$base/app"
config="$base/config"
data="$base/data"
bundle="$HOME/Applications/Nova.app"
nova="$bundle/Contents/MacOS/Nova"
agents="$HOME/Library/LaunchAgents"
uid=$(id -u)

stop_with() {
    printf '\n%s\n' "$1" >&2
    exit 1
}

# Asks a question whose answer is yes only when yes is typed.
yes_only() {
    local answer=""
    printf '%s [y/N]: ' "$1"
    IFS= read -r answer || true
    case "$answer" in
        [Yy] | [Yy][Ee][Ss]) return 0 ;;
    esac
    return 1
}

# Runs a command with a time limit in seconds (macOS has no timeout), as install.sh does.
limit() {
    perl -e 'alarm shift; exec @ARGV' "$@"
}

# The files in ~/Library/LaunchAgents which are Nova's, one a line: any which runs this
# Nova.app's program, or the update's helper. Found by what they run, so the ones an earlier
# id left are found with the rest, and nobody else's is ever taken for one.
novas_agents() {
    local file
    for file in "$agents"/*.plist; do
        [ -f "$file" ] || continue
        if grep -F "<string>$nova</string>" "$file" > /dev/null \
            || grep -F "<string>$data/update/update_mac.sh</string>" "$file" > /dev/null; then
            printf '%s\n' "$file"
        fi
    done
}

# This Mac's name for the brain, from its settings, for the last line; nothing if it has none.
name_for_brain() {
    local line section="" value
    [ -f "$config/config.yaml" ] || return 1
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
            backend:*) section=backend; continue ;;
            "" | " "* | "#"*) ;;
            *) section=other; continue ;;
        esac
        if [ "$section" = backend ]; then
            value=${line#"${line%%[! ]*}"}
            case "$value" in
                satellite:*)
                    value=$(printf '%s' "${value#satellite:}" | tr -d "\"' ")
                    case "$value" in
                        "" | *[!a-z0-9-]*) return 1 ;;
                    esac
                    printf '%s' "$value"
                    return 0 ;;
            esac
        fi
    done < "$config/config.yaml"
    return 1
}

# Whether Nova has the microphone muted: it keeps the hour, and the level from before, in
# these two files, and removes both as it turns the microphone back on.
mic_muted() {
    [ -f "$data/mic_muted_until.json" ] || [ -f "$data/mic_level_before_mute.json" ]
}

# Removes one thing, saying so, or notes that it couldn't be.
remove() {
    local what="$1" path="$2"
    if [ ! -e "$path" ] && [ ! -L "$path" ]; then return 0; fi
    if rm -rf "$path"; then
        echo "Removed $what"
    else
        left="$left
  $path"
    fi
}

main() {
    local id ids="" found file label one name beside everything=no muted_left=no waited entry
    left=""
    if [ $# -gt 0 ]; then
        stop_with "This takes no arguments: run it as bash scripts/mac/uninstall.sh, and it asks for what it needs. Nothing was changed."
    fi
    if [ "$uid" = 0 ]; then
        stop_with "Run this as yourself, without sudo: it removes Nova for the user who runs it. Nothing was removed."
    fi
    # nova_id and id_of_app; nova_running and stop_nova.
    if ! . "$here/stop_nova.sh"; then
        stop_with "There's no stop_nova.sh beside this, so Nova can't be stopped safely. Nothing was removed."
    fi
    found=$(novas_agents)
    if [ ! -e "$base" ] && [ ! -e "$bundle" ] && [ -z "$found" ]; then
        echo "Nova isn't installed for this user, so there is nothing to remove."
        exit 0
    fi
    # The id, or ids, macOS knows this Nova by: Nova.app's own, and whatever its agents are named after.
    id=$(id_of_app "$bundle" || true)
    ids="$id"
    while IFS= read -r file; do
        [ -n "$file" ] || continue
        label=$(basename "$file" .plist)
        if launchctl print "gui/$uid/$label" 2> /dev/null | grep 'state = running' > /dev/null; then
            case "$label" in
                *.update) stop_with "Nova is installing an update on this Mac right now. Give it a few minutes, then run this again. Nothing was removed." ;;
            esac
        fi
        one="${label%.start}"
        one="${one%.update}"
        case "$one" in
            "" | *[!A-Za-z0-9.-]*) continue ;;
        esac
        case " $ids " in
            *" $one "*) ;;
            *) ids="$ids $one" ;;
        esac
    done <<AGENTS
$found
AGENTS

    if ! yes_only "Remove Nova from this Mac?"; then
        echo "Nothing was removed."
        exit 0
    fi
    if yes_only "Remove its settings, the password for the brain, its signing certificate and its logs too? Kept, a later install picks them up."; then
        everything=yes
    fi
    name=$(name_for_brain || true)

    if nova_running; then
        if mic_muted && [ -n "$id" ]; then
            echo "Nova has this Mac's microphone muted, so it is asked to quit as its own Quit does, which turns the microphone back on. If macOS asks whether Terminal may control Nova, allow it."
            limit 60 osascript -e "tell application id \"$id\" to quit" < /dev/null > /dev/null 2>&1 || true
            waited=0
            while nova_running && [ "$waited" -lt 40 ]; do sleep 0.5; waited=$((waited + 1)); done
        fi
        if nova_running && ! stop_nova; then
            stop_with "Nova is still running and wouldn't stop. Choose Quit Nova from its menu-bar icon, then run this again. Nothing was removed."
        fi
    fi
    if mic_muted; then muted_left=yes; fi

    while IFS= read -r file; do
        [ -n "$file" ] || continue
        label=$(basename "$file" .plist)
        launchctl bootout "gui/$uid/$label" > /dev/null 2>&1 || true
        remove "the LaunchAgent $label" "$file"
    done <<AGENTS
$found
AGENTS

    # While Nova.app is still there, as tccutil looks the app up by its id.
    for one in $ids; do
        if limit 60 tccutil reset All "$one" < /dev/null > /dev/null 2>&1; then
            echo "macOS has forgotten the permissions it kept for Nova ($one)"
        fi
        limit 60 defaults delete "$one" < /dev/null > /dev/null 2>&1 || true
    done

    remove "Nova.app" "$bundle"
    remove "an older Nova.app set aside" "$bundle.old"
    remove "Nova's code and its Python environment" "$app"
    for entry in "$base"/nova-app-build.*; do
        remove "a build of Nova.app which was cut short" "$entry"
    done
    if [ "$everything" = yes ]; then
        # Nova's own keychain was never on the list macOS searches; this only has macOS let go of the file.
        if [ -f "$data/signing/nova-signing.keychain-db" ]; then
            limit 60 security delete-keychain "$data/signing/nova-signing.keychain-db" < /dev/null > /dev/null 2>&1 || true
        fi
        remove "Nova's settings, its password, its signing certificate, its logs and everything it saved" "$base"
    else
        # Everything Nova saved but its signing certificate and its logs, each thing in its data folder by itself.
        for entry in "$data"/* "$data"/.[!.]*; do
            case "$entry" in
                "$data/signing" | "$data/logs") continue ;;
            esac
            if [ -e "$entry" ] || [ -L "$entry" ]; then
                if ! rm -rf "$entry"; then
                    left="$left
  $entry"
                fi
            fi
        done
        echo "Removed what Nova saved; kept its settings and password ($config), its signing certificate ($data/signing) and its logs ($data/logs)"
    fi
    # What a deploy from another machine leaves if it is cut short: only this user's own, as
    # /tmp is every account's.
    if [ -O /tmp/nova-deploy ]; then
        remove "a deploy's leftover" /tmp/nova-deploy
    fi
    if [ -O /tmp/nova-deploy.tar ]; then
        remove "a deploy's leftover" /tmp/nova-deploy.tar
    fi

    echo ""
    if [ -n "$left" ]; then
        echo "These couldn't be removed, and are still there:$left"
    else
        echo "Nova is removed from this Mac."
    fi
    echo "Python 3.13 and Apple's Command Line Tools, which Nova needed and didn't install, are left as they are."
    if [ "$muted_left" = yes ]; then
        echo "Nova had this Mac's microphone muted and couldn't turn it back on as it went: open System Settings, Sound, Input, and move Input volume up."
    fi
    beside="$name"
    if [ -z "$beside" ]; then beside="this Mac's name"; fi
    echo "The brain still lets this Mac in: press Remove beside $beside on the settings page, under Satellites."
    if [ -n "$left" ]; then exit 1; fi
    exit 0
}

main "$@"; exit $?
