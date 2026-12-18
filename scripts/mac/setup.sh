#!/bin/bash
# Nova's installer for a Mac. Run it yourself, in Terminal, from the folder Nova's code is in:
#
#   bash scripts/mac/setup.sh
#
# It installs Nova's app for the user running it, starts it, and says what macOS will ask
# next. Run again on a Mac which has Nova, it is a repair: it installs the code in this folder
# over what is there, keeps the settings, and asks for no permission a second time.
#
# On a Mac whose Nova was installed under an earlier id (Nova.app's bundle id, which macOS
# keeps its permissions under), it says so first and, at a yes, moves it to the id every
# install now has: install.sh --move-id does the moving, and says how.
#
# What it does, in order: looks at what Nova needs of this Mac, before anything is written (an
# Apple silicon Mac, python.org's Python 3.13 and Apple's Command Line Tools: each is named
# with where to get it, and none is fetched); works out which commit of Nova this folder
# holds; asks where the brain is, what the brain is to call this Mac, and for the password the
# brain gave it, keeping what an earlier install has unless a new one is asked for; stops Nova
# if it is running; runs install.sh, beside it, which does the installing (and is what an
# update runs, so the two can't drift); notes the commit for the settings page and for
# updates; tries the address and the password against the brain, with the one command for it
# (voice_assistant/pairing.py), and asks again for whichever the brain turned down; and starts
# Nova. Nothing is downloaded but what install.sh already pins.
#
# The password is read without being shown, kept only in a variable of this shell, and written
# by the shell itself to config/.env, which only this user can read: it is never an argument
# to any program, where ps would show it, never in the environment, and never printed. Nothing
# here is logged, and a script's lines are in no history.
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
settings="$config/config.yaml"

# Removed however this ends: the copy of the commit a clone is installed from. Stopped part
# way (Control+C, the window closed), it says so, having put back the Terminal's showing of
# what is typed in case the password's question was the one stopped at.
work=""
trap 'if [ -n "$work" ]; then rm -rf "$work"; fi' EXIT
trap 'stty echo 2> /dev/null; printf "\nStopped part way: run this again to finish.\n" >&2; exit 1' HUP INT TERM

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
        stop_with "Nova needs Python 3.13 from python.org, and this Mac doesn't have it. Download the macOS installer for Python 3.13 (3.13 itself, not a newer one) from https://www.python.org/downloads/macos/ and run it, then run this again. Nothing was installed."
    fi
    if ! xcode-select -p > /dev/null 2>&1; then
        stop_with "Nova needs Apple's Command Line Tools, and this Mac doesn't have them. Nothing was installed. Run this line, wait for its window to finish, then run this installer again: xcode-select --install"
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

# Asks a question at the Terminal and sets answer to what was typed, without the spaces a copy
# can bring at either end. Nothing typed, or no Terminal to type at, is an empty answer.
trim_answer() {
    answer=${answer#"${answer%%[![:space:]]*}"}
    answer=${answer%"${answer##*[![:space:]]}"}
}
ask() {
    answer=""
    printf '%s' "$1"
    IFS= read -r answer || true
    trim_answer
}

# Asks a question whose answer is yes or no; true for yes, which Return alone gives too.
yes_unless_no() {
    ask "$1 [Y/n]: "
    case "$answer" in
        [Nn] | [Nn][Oo]) return 1 ;;
    esac
    return 0
}

# What may be written, between quotes, into the settings file as the brain's address and as
# this Mac's name there: nothing which could end the quotes. A name is as the settings page
# takes one. Bytes, rather than whatever letters the locale counts as a to z.
good_address() {
    local LC_ALL=C
    case "$1" in
        "" | *[!]A-Za-z0-9._:[-]*) return 1 ;;
    esac
}
good_name() {
    local LC_ALL=C
    case "$1" in
        "" | -* | *- | *[!a-z0-9-]*) return 1 ;;
    esac
}

# What the settings file has under backend for the setting given (address or satellite),
# without its quotes; nothing, and 1, if the file or the setting isn't there.
setting_now() {
    local key="$1" line section="" value
    [ -f "$settings" ] || return 1
    while IFS= read -r line || [ -n "$line" ]; do
        # A line which starts at the margin and isn't a comment starts a section.
        case "$line" in
            backend:*) section=backend; continue ;;
            "" | " "* | "#"*) ;;
            *) section=other; continue ;;
        esac
        if [ "$section" = backend ]; then
            value=${line#"${line%%[! ]*}"}
            case "$value" in
                "$key":*)
                    value=${value#"$key":}
                    value=${value#"${value%%[![:space:]]*}"}
                    value=${value%"${value##*[![:space:]]}"}
                    case "$value" in
                        \"*\") value=${value#\"}; value=${value%\"} ;;
                        \'*\') value=${value#\'}; value=${value%\'} ;;
                    esac
                    printf '%s' "$value"
                    [ -n "$value" ]
                    return ;;
            esac
        fi
    done < "$settings"
    return 1
}

# Writes the brain's address and this Mac's name for it into the settings file. With no file,
# the whole of it, as install.sh would: those two and a key press instead of a wake word. With
# one, only those two lines change, each where it stands, or are added under backend, laid
# out as the lines there are, so every other setting of this Mac's stays as it was. Returns 2,
# writing nothing, for a file whose backend is all on one line, which the shell can't rewrite.
write_settings() {
    local address="$1" name="$2" temporary line section="" lead rest indent="" has_address=no has_name=no has_backend=no
    if [ ! -f "$settings" ]; then
        (
            umask 077
            printf 'backend:\n  address: "%s"\n  satellite: "%s"\nsatellite:\n  trigger: "push_to_talk"\n' "$address" "$name" > "$settings"
        ) || return 1
        return 0
    fi
    if grep '^backend:[[:space:]]*[^[:space:]#]' "$settings" > /dev/null; then return 2; fi
    # How backend's lines are laid out, and which of the two it has.
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
            backend:*) section=backend; has_backend=yes; continue ;;
            "" | " "* | "#"*) ;;
            *) section=other; continue ;;
        esac
        if [ "$section" = backend ]; then
            lead=${line%%[! ]*}
            if [ -z "$indent" ] && [ -n "$lead" ] && [ "$lead" != "$line" ]; then indent="$lead"; fi
            rest=${line#"$lead"}
            case "$rest" in
                address:*) has_address=yes ;;
                satellite:*) has_name=yes ;;
            esac
        fi
    done < "$settings"
    if [ -z "$indent" ]; then indent="  "; fi
    temporary=$(mktemp "$settings.XXXXXX") || return 1
    section=""
    {
        while IFS= read -r line || [ -n "$line" ]; do
            case "$line" in
                backend:*)
                    section=backend
                    printf '%s\n' "$line"
                    if [ "$has_address" = no ]; then printf '%saddress: "%s"\n' "$indent" "$address"; fi
                    if [ "$has_name" = no ]; then printf '%ssatellite: "%s"\n' "$indent" "$name"; fi
                    continue ;;
                "" | " "* | "#"*) ;;
                *) section=other ;;
            esac
            if [ "$section" = backend ]; then
                lead=${line%%[! ]*}
                rest=${line#"$lead"}
                case "$rest" in
                    address:*) printf '%saddress: "%s"\n' "$lead" "$address"; continue ;;
                    satellite:*) printf '%ssatellite: "%s"\n' "$lead" "$name"; continue ;;
                esac
            fi
            printf '%s\n' "$line"
        done < "$settings"
        if [ "$has_backend" = no ]; then printf 'backend:\n  address: "%s"\n  satellite: "%s"\n' "$address" "$name"; fi
    } > "$temporary" || { rm -f "$temporary"; return 1; }
    chmod 600 "$temporary" && mv -f "$temporary" "$settings" || { rm -f "$temporary"; return 1; }
}

# Writes the password, which is in the variable password and nowhere else, into the password
# file as the satellite reads it: in place of the one there, if there is one, every other line
# kept (Feishin's remote control keeps its own password in the same file). By the shell
# itself, with printf, which is no program, so the password is on no command line; to a file
# beside it which only this user can read, moved into place, and removed however this ends.
write_password() {
    (
        umask 077
        temporary=""
        trap 'rm -f "$temporary"' EXIT
        trap 'exit 1' HUP INT TERM
        temporary=$(mktemp "$secrets.XXXXXX") || exit 1
        written=no
        if [ -f "$secrets" ]; then
            while IFS= read -r line || [ -n "$line" ]; do
                case "$line" in
                    NOVA_BACKEND_TOKEN=*)
                        # Only the first, so there is just the one.
                        if [ "$written" = yes ]; then continue; fi
                        line="NOVA_BACKEND_TOKEN=$password"
                        written=yes ;;
                esac
                printf '%s\n' "$line"
            done < "$secrets" > "$temporary" || exit 1
        fi
        if [ "$written" = no ]; then
            printf 'NOVA_BACKEND_TOKEN=%s\n' "$password" >> "$temporary" || exit 1
        fi
        mv -f "$temporary" "$secrets"
    )
}

# Asks for the password, without showing it, until what is typed could be one or nothing is
# typed, and writes it. The page makes them of letters, digits, - and _, at least 16, so a
# quote can't break the file and a copy which lost most of it is caught here rather than by
# the brain. Sets has_password. The words asked with are the argument.
ask_password() {
    local LC_ALL=C
    while :; do
        password=""
        printf '%s' "$1"
        IFS= read -rs password || true
        echo ""
        password=${password#"${password%%[![:space:]]*}"}
        password=${password%"${password##*[![:space:]]}"}
        if [ -z "$password" ]; then return 1; fi
        case "$password" in
            *[!A-Za-z0-9_-]*) ;;
            *)
                if [ ${#password} -ge 16 ]; then
                    if ! write_password; then
                        password=""
                        stop_with "Couldn't write the password to $secrets. Nothing else was changed: run this again."
                    fi
                    password=""
                    has_password=yes
                    return 0
                fi ;;
        esac
        echo "  That isn't the whole password: it's at least 16 letters, digits, '-' and '_', as the settings page shows it."
    done
}

# Asks for the brain's address, and for this Mac's name for the brain, until each could be
# one; Return alone takes the one given, which is what is there now or what most have. Sets
# address and name.
ask_address() {
    while :; do
        ask "  The brain's address, as name:port on your tailnet [$1]: "
        address="${answer:-$1}"
        if good_address "$address"; then return 0; fi
        echo "  An address is the brain's name and port, like nova:10400."
    done
}
ask_name() {
    while :; do
        ask "  This Mac's name for the brain, which no other computer of yours has [$1]: "
        name="${answer:-$1}"
        if good_name "$name"; then return 0; fi
        echo "  A name is lower-case letters, digits and hyphens, like mac or study-mac."
    done
}

# Writes address and name, or ends the install saying why they weren't.
save_settings() {
    local status=0
    write_settings "$address" "$name" || status=$?
    if [ "$status" = 2 ]; then
        stop_with "$settings isn't laid out as Nova writes it, so the brain's address and this Mac's name weren't written. Put them there by hand, under backend, as address and satellite, then run this again. $1"
    elif [ "$status" != 0 ]; then
        stop_with "Couldn't write the brain's address and this Mac's name to $settings. $1"
    fi
}

# The questions: where the brain is, what it is to call this Mac, and the password it gave.
# What an earlier install has is kept at Return, and a new one taken only if asked for.
ask_about_the_brain() {
    echo "Nova on this Mac works through your brain. Two things first:"
    echo "  - The brain must be running Nova at least as new as this code. If it may be older, press Update Nova on the settings page first."
    echo "  - Tailscale must be on and signed in on this Mac."
    echo ""
    address=$(setting_now address || true)
    name=$(setting_now satellite || true)
    if [ -n "$address" ] && [ -n "$name" ] && yes_unless_no "This Mac is set to reach the brain at $address, as $name. Keep that?"; then
        :
    else
        ask_address "${address:-nova:10400}"
        ask_name "${name:-mac}"
        if ! mkdir -p "$config" || ! chmod 700 "$base" "$config"; then
            stop_with "Couldn't make Nova's settings folder, $config. Nothing was installed."
        fi
        save_settings "Nothing was installed."
    fi
    has_password=no
    if grep '^NOVA_BACKEND_TOKEN=.' "$secrets" > /dev/null 2>&1; then has_password=yes; fi
    if [ "$has_password" = yes ] && yes_unless_no "This Mac already has a password for the brain. Keep it?"; then
        return 0
    fi
    has_password=no
    echo "This Mac's password comes from the brain. On the settings page, under Satellites, add a satellite called $name: the page shows its password once. For one the brain already knows, press New password beside it."
    if ! mkdir -p "$config" || ! chmod 700 "$base" "$config"; then
        stop_with "Couldn't make Nova's settings folder, $config. Nothing was installed."
    fi
    ask_password "  The password (not shown as it's typed; Return alone leaves it for later): " || true
}

# Tries the brain's address and this Mac's password against the brain, with the one command
# for it, run as its own report says: by the install's own Python, from the code folder, with
# the settings folder named as the launcher names it, and no arguments. It prints one sentence,
# shown as it is, and its exit status says which of the three the brain turned down: that one
# is asked for again and tried again, until the brain takes it or Return alone leaves it.
# A status it doesn't name (code from before the command was written has none, and ends 1)
# never stops an install.
try_the_brain() {
    local said status
    while :; do
        status=0
        said=$(cd "$app" && NOVA_CONFIG="$config" "$app/venv/bin/python3" -m voice_assistant.pairing 2> /dev/null) || status=$?
        case "$status" in
            0)
                echo "$said"
                return 0 ;;
            3)
                echo "$said"
                stop_with "Nova is installed, but it isn't started, as its settings or its password couldn't be read back: the line above says which."
                ;;
            4 | 5)
                echo "$said"
                while :; do
                    ask "  The brain's address (Return alone leaves it as it is): "
                    if [ -z "$answer" ]; then break 2; fi
                    if good_address "$answer"; then break; fi
                    echo "  An address is the brain's name and port, like nova:10400."
                done
                address="$answer"
                save_settings "Nova is installed, and looks for the brain where it did." ;;
            6)
                echo "$said"
                while :; do
                    ask "  This Mac's name for the brain (Return alone leaves it as it is): "
                    if [ -z "$answer" ]; then break 2; fi
                    if good_name "$answer"; then break; fi
                    echo "  A name is lower-case letters, digits and hyphens, like mac or study-mac."
                done
                name="$answer"
                save_settings "Nova is installed, under the name it had." ;;
            7)
                echo "$said"
                ask_password "  The password (not shown as it's typed; Return alone leaves it as it is): " || break
                ;;
            *)
                echo "Couldn't try the brain's address and the password, so they are left as they were given."
                return 0 ;;
        esac
    done
    echo "Left as it is. Nova keeps trying the brain, and its icon says so while it can't reach it."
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

# No arguments, and above all no password as one: whatever is typed after a command stays in
# the shell's history and shows in ps while it runs.
if [ $# -gt 0 ]; then
    stop_with "This takes no arguments: run it as bash scripts/mac/setup.sh, and it asks for what it needs. Nothing was changed."
fi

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

# A Mac whose Nova.app goes by an earlier id is moved to the one every install now has, which
# only this installer does, as it costs Nova its permissions once and the user must be here
# to give them again. Said first, and done only at a yes typed out: at anything else nothing
# is changed, and Nova goes on working and updating under the id it has.
moved=no
installed_id=$(id_of_app "$bundle" || true)
if [ -n "$installed_id" ] && [ "$installed_id" != "$nova_id" ]; then
    step "Nova's id on this Mac"
    echo "Nova on this Mac was installed under an earlier id, $installed_id. This installer moves it to the id every install now has, $nova_id."
    echo "macOS keeps Nova's permissions under its id, so Nova will be asked for its three permissions once more: the microphone as it starts, Accessibility when you next ask it to close a window, and Automation when you next ask it to shut down or restart the Mac. Your settings, the password and Nova's signing certificate are kept."
    ask "Move it now? [y/N]: "
    case "$answer" in
        [Yy] | [Yy][Ee][Ss]) moved=yes ;;
        *) stop_with "Nothing was changed. Nova goes on working and updating as it is; run this again when you want to move it." ;;
    esac
fi

step "The brain"
ask_about_the_brain

step "Installing"
was_running=no
if nova_running; then
    was_running=yes
    if ! stop_nova; then
        stop_with "Nova is still running and wouldn't stop. Choose Quit Nova from its menu-bar icon, then run this again. Nothing was installed."
    fi
fi
# Which Nova.app is in place, by the number macOS's files go by: install.sh puts a new one in
# place only when it built one, so a number which changed says it did.
app_before=$(ls -di "$bundle" 2> /dev/null || true)
# --move-id, always: this installer leaves a Mac under the id new installs get. It changes
# nothing on a Mac which has that id or no Nova yet.
if ! bash "$source/scripts/mac/install.sh" --source "$source" --move-id; then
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

if [ "$has_password" != yes ]; then
    echo ""
    echo "Nova is installed, but it isn't started: this Mac has no password for the brain yet."
    echo "Run this again when you have it."
    exit 0
fi

step "Trying the brain"
try_the_brain

step "Starting Nova"
if ! start_nova_checked "$bundle"; then
    stop_with "Nova is installed, but it didn't start. Open Nova in your Applications folder; if nothing happens, $base/data/logs/launcher.log says why."
fi

echo ""
if [ "$first_install" = yes ] || [ "$moved" = yes ]; then
    if [ "$moved" = yes ]; then
        echo "Nova is running under its new id, which macOS takes for an app it hasn't met."
    else
        echo "Nova is installed and running: its icon is in the menu bar. Press Control+Option+N and speak."
    fi
    echo ""
    echo "What macOS does next:"
    echo "  - It asks whether Nova may use the microphone. Allow it: Nova hears nothing until you do."
    echo "  - It says \"Background Items Added\" for Nova. Leave Nova's lines switched on under System Settings, General, Login Items, Allow in the Background: they start Nova when you log in and install its updates."
    echo "  - The first time you ask Nova to close a window it asks for Accessibility, and the first time you ask it to shut down or restart the Mac, for Automation. Both are allowed under System Settings, Privacy and Security."
elif [ "$(ls -di "$bundle" 2> /dev/null || true)" = "$app_before" ]; then
    echo "Nova is installed and running again. Its settings and its permissions are as they were."
elif [ ! -f "$base/data/signing/adhoc" ]; then
    # macOS keeps its grants for an app signed with the same certificate under the same id.
    echo "Nova is installed and running again. Nova.app was rebuilt and signed with this Mac's own certificate, so its settings and its permissions are as they were."
else
    # Signed ad hoc, as install.sh marks it: a stranger to macOS, whose Accessibility entry
    # from before stays switched on and is no longer honoured until it is removed and added again.
    echo "Nova is installed and running again, but Nova.app was rebuilt and couldn't be signed with this Mac's own certificate, so macOS takes it for an app it hasn't met. Allow the microphone when it asks. Under System Settings, Privacy and Security, Accessibility, remove Nova with the minus button and add it again with +, or run this: tccutil reset Accessibility $(id_of_app "$bundle" || echo "$nova_id")"
fi
