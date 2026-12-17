#!/bin/bash
# Nova's installer for a Mac. Run it yourself, in Terminal, from the folder Nova's code is in:
#
#   bash scripts/mac/setup.sh
#
# It installs Nova's app for the user running it, starts it, and says what macOS will ask
# next. Run again on a Mac which has Nova, it is a repair: it installs the code in this folder
# over what is there, keeps the settings, and asks for no permission a second time.
#
# What it does, in order: looks at what Nova needs of this Mac, before anything is written (an
# Apple silicon Mac, python.org's Python 3.13 and Apple's Command Line Tools: each is named
# with where to get it, and none is fetched); works out which commit of Nova this folder
# holds; stops Nova if it is running; runs install.sh, beside it, which does the installing (and is what an update runs,
# so the two can't drift); notes the commit for the settings page and for updates; and starts
# Nova. Nothing is downloaded but what install.sh already pins.
#
# The code it installs is the commit itself: from a git clone, git's own copy of that commit,
# so nothing changed or left lying in the folder is installed, and the clone's .git never
# reaches the Mac's code folder, where Nova would take it for a machine it can't update. From
# GitHub's zip of a release, which is no clone, the folder as it is, and the commit is the one
# the zip's RELEASE_COMMIT file names.
#
# Every way it can stop is one sentence saying what to do. Plain ASCII, and nothing newer than
# the bash 3.2 macOS ships.

set -uo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../.." && pwd)
base="$HOME/Library/Application Support/Nova"
app="$base/app"
config="$base/config"
secrets="$config/.env"
bundle="$HOME/Applications/Nova.app"
nova="$bundle/Contents/MacOS/Nova"
uid=$(id -u)
# python.org's Python 3.13, by its own path, as install.sh has it: the one Nova is built for.
python=/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13

# Removed however this ends: the copy of the commit a clone is installed from.
work=""
trap 'if [ -n "$work" ]; then rm -rf "$work"; fi' EXIT
trap 'exit 1' HUP INT TERM

# Ends the install, with the one sentence which says why and what to do.
stop_with() {
    printf '\n%s\n' "$1" >&2
    exit 1
}

step() {
    printf '\n== %s\n' "$1"
}

# What Nova's Mac app needs of this Mac, looked at before anything is written or stopped. The
# echo canceller's library and the packages are built for Apple silicon alone, so an Intel Mac
# is refused, and so is a Terminal run as an Intel program, which would install Intel
# packages on a Mac which could have run Nova. Without the Command Line Tools install.sh
# can't build Nova.app's own program, and falls back to one macOS names Python, in the
# microphone's prompt and everywhere else: for an install with the user there, that is a
# reason to stop and say which line fetches them. An older macOS is only said to be untried.
check_mac() {
    local macos major
    if [ "$uid" = 0 ]; then
        stop_with "Run this as yourself, without sudo: Nova is installed for the user who runs it. Nothing was installed."
    fi
    if [ "$(uname -s)" != Darwin ]; then
        stop_with "This is the installer for a Mac, and this isn't one. Nothing was installed."
    fi
    if [ "$(uname -m)" != arm64 ]; then
        if [ "$(sysctl -n hw.optional.arm64 2> /dev/null)" = 1 ]; then
            stop_with "Terminal is running as an Intel program (under Rosetta), and Nova has to be installed without it. Quit Terminal, select it in Finder, choose Get Info, untick Open using Rosetta, then run this again. Nothing was installed."
        fi
        stop_with "Nova's Mac app needs a Mac with Apple silicon (an M1 or later), and this one has an Intel processor. Nothing was installed."
    fi
    if [ ! -x "$python" ]; then
        stop_with "Nova needs Python 3.13 from python.org, and this Mac hasn't got it. Download the macOS installer for Python 3.13 (3.13 itself, not a newer one) from https://www.python.org/downloads/macos/ and run it, then run this again. Nothing was installed."
    fi
    if ! xcode-select -p > /dev/null 2>&1; then
        stop_with "Nova needs Apple's Command Line Tools, and this Mac hasn't got them. Nothing was installed. Run this line, wait for its window to finish, then run this installer again: xcode-select --install"
    fi
    macos=$(sw_vers -productVersion 2> /dev/null) || macos=""
    major="${macos%%.*}"
    case "$major" in
        "" | *[!0-9]*) major=0 ;;
    esac
    if [ "$major" -lt 26 ]; then
        echo "Nova's Mac app has only been tried on macOS 26. This Mac has macOS ${macos:-(version unknown)}, so some of it may not work here."
    fi
}

# Whether this is a commit's id: 40 of 0 to 9 and a to f.
is_commit() {
    case "$1" in
        *[!0-9a-f]*) return 1 ;;
    esac
    [ ${#1} -eq 40 ]
}

# Sets commit to the commit this folder holds, and source to the folder install.sh is to
# install from. A release's zip says its commit in RELEASE_COMMIT, which git fills in as it
# makes the zip; a clone has that file unfilled, and git is asked instead.
find_code() {
    commit=""
    source="$repo"
    if [ -f "$repo/RELEASE_COMMIT" ]; then
        commit=$(head -n 1 "$repo/RELEASE_COMMIT" | tr -d '\r\n') || commit=""
    fi
    if is_commit "$commit"; then return 0; fi
    commit=""
    if [ -e "$repo/.git" ]; then
        commit=$(git -C "$repo" rev-parse HEAD 2> /dev/null) || commit=""
    fi
    if ! is_commit "$commit"; then
        stop_with "This folder doesn't say which version of Nova it holds: it is neither a git clone nor a release's download. Get Nova again from its page on GitHub and run this from there. Nothing was installed."
    fi
    work=$(mktemp -d) || stop_with "Couldn't make a temporary folder to copy Nova's code into. Nothing was installed."
    source="$work/nova"
    if ! mkdir "$source" || ! git -C "$repo" archive --format=tar "$commit" | tar -x -f - -C "$source"; then
        stop_with "Couldn't copy Nova's code out of this folder with git. Nothing was installed."
    fi
    if [ -n "$(git -C "$repo" status --porcelain --untracked-files=no 2> /dev/null)" ]; then
        echo "This folder has changes of its own. What is installed is the commit as git has it, without them."
    fi
}

# Whether an update the brain sent is being installed right now, by the update agent of the
# id the Nova.app here goes by.
update_running() {
    local id
    id=$(id_of_app "$bundle") || return 1
    launchctl print "gui/$uid/$id.update" 2> /dev/null | grep 'state = running' > /dev/null
}

# Starts Nova again after an install which failed, if it was stopped for it, and says which.
back_as_it_was() {
    if [ "$was_running" = yes ]; then
        if start_nova_checked "$bundle" > /dev/null 2>&1; then
            echo "Nova was started again, as it was."
        else
            echo "Nova was stopped for the install and couldn't be started again: open Nova in your Applications folder."
        fi
    fi
}

check_mac

step "Nova's code"
find_code
echo "This folder holds Nova at commit ${commit:0:10}."

# nova_id and id_of_app; nova_running, stop_nova and start_nova_checked.
if ! . "$here/stop_nova.sh"; then
    stop_with "There's no stop_nova.sh beside this installer, so this folder isn't the whole of Nova's code. Get Nova again from its page on GitHub. Nothing was installed."
fi

first_install=yes
if [ -x "$nova" ] && [ -f "$app/satellite.py" ]; then first_install=no; fi

if update_running; then
    stop_with "Nova is installing an update on this Mac right now. Give it a few minutes, then run this again. Nothing was changed."
fi

step "Installing"
was_running=no
if nova_running; then
    was_running=yes
    if ! stop_nova; then
        stop_with "Nova is still running and wouldn't stop. Choose Quit Nova from its menu-bar icon, then run this again. Nothing was installed."
    fi
fi
if ! bash "$source/scripts/mac/install.sh" --source "$source"; then
    back_as_it_was
    stop_with "Nova couldn't be installed: the last lines above say why. Put that right and run this again."
fi
if [ ! -x "$nova" ]; then
    back_as_it_was
    stop_with "Nova.app couldn't be made: the warnings above say why. Put that right and run this again."
fi
# Which commit is installed: what the settings page shows for this Mac, and what an update is
# told from. Only once the install has ended well, as an update does.
if ! printf '%s\n' "$commit" > "$app/COMMIT"; then
    back_as_it_was
    stop_with "Couldn't note which version was installed, in $app/COMMIT, so Nova can't be updated from the settings page. Run this again."
fi

step "Starting Nova"
# Read as the satellite reads it: a line which gives the password, and isn't empty.
if ! grep '^NOVA_BACKEND_TOKEN=.' "$secrets" > /dev/null 2>&1; then
    echo "Nova is installed, but it isn't started: this Mac has no password for the brain yet."
    echo "Run this again when you have it."
    exit 0
fi
if ! start_nova_checked "$bundle"; then
    stop_with "Nova is installed, but it didn't start. Open Nova in your Applications folder; if nothing happens, $base/data/logs/launcher.log says why."
fi

echo ""
if [ "$first_install" = yes ]; then
    echo "Nova is installed and running: its icon is in the menu bar. Press Control+Option+N and speak."
    echo ""
    echo "What macOS does next:"
    echo "  - It asks whether Nova may use the microphone. Allow it: Nova hears nothing until you do."
    echo "  - It says \"Background Items Added\" for Nova. Leave Nova's lines switched on under System Settings, General, Login Items, Allow in the Background: they start Nova when you log in and install its updates."
    echo "  - The first time you ask Nova to close a window it asks for Accessibility, and the first time you ask it to shut down or restart the Mac, for Automation. Both are allowed under System Settings, Privacy and Security."
else
    echo "Nova is installed and running again. Its settings and its permissions are as they were."
fi
